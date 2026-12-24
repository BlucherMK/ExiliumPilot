"""Pure-local OpenCV template matching with optional HSV color gating."""

from __future__ import annotations

import math
import threading
import time
from collections import deque
from datetime import UTC, datetime
from pathlib import Path

import cv2
import numpy as np

from exilium_pilot.core.events import EngineEvent, EventBus
from exilium_pilot.models.common import Rect
from exilium_pilot.models.vision import DebugAnnotation, MatchResult, TemplateSpec


def clamp_roi(roi: Rect, frame_h: int, frame_w: int) -> Rect | None:
    """Clamp ``roi`` to ``[0, frame_w) x [0, frame_h)``; return ``None`` if empty."""
    x1 = max(0, min(roi.x, frame_w))
    y1 = max(0, min(roi.y, frame_h))
    x2 = max(0, min(roi.x2, frame_w))
    y2 = max(0, min(roi.y2, frame_h))
    if x2 <= x1 or y2 <= y1:
        return None
    return Rect(x=x1, y=y1, w=x2 - x1, h=y2 - y1)


class TemplateMatcher:
    """OpenCV ``TM_CCOEFF_NORMED`` template matcher with lazy Unicode-safe loading and HSV gate."""

    def __init__(self, templates_dir: Path, event_bus: EventBus | None = None) -> None:
        self._templates_dir = Path(templates_dir)
        self._event_bus = event_bus
        self._lock = threading.Lock()
        self._cache: dict[str, np.ndarray] = {}
        self._last_annotations: deque[DebugAnnotation] = deque(maxlen=100)

    @property
    def last_annotations(self) -> list[DebugAnnotation]:
        """Return recent debug annotations emitted by this matcher."""
        with self._lock:
            return list(self._last_annotations)

    def clear_cache(self) -> None:
        """Drop all cached template images from memory."""
        with self._lock:
            self._cache.clear()

    def _load_template(self, relative_path: str) -> np.ndarray:
        tpl_path = self._templates_dir / relative_path
        cache_key = str(tpl_path)
        with self._lock:
            cached = self._cache.get(cache_key)
        if cached is not None:
            return cached

        if not tpl_path.is_file():
            raise FileNotFoundError(f"Template image not found: {tpl_path}")

        raw = np.fromfile(str(tpl_path), dtype=np.uint8)
        template = cv2.imdecode(raw, cv2.IMREAD_COLOR)
        if template is None:
            raise ValueError(f"Failed to decode template image: {tpl_path}")

        with self._lock:
            self._cache[cache_key] = template
        return template

    def _record_annotation(self, annotation: DebugAnnotation, spec_name: str) -> None:
        with self._lock:
            self._last_annotations.append(annotation)
        if self._event_bus is not None:
            score_val = annotation.score if annotation.score is not None else 0.0
            self._event_bus.publish(
                EngineEvent(
                    timestamp=datetime.now(UTC),
                    level="DEBUG",
                    category="vision.annotation",
                    message=(
                        f"template:{spec_name} matched={annotation.matched} score={score_val:.3f}"
                    ),
                    payload={"annotation": annotation.model_dump(mode="json")},
                )
            )

    def match(self, frame: np.ndarray, spec: TemplateSpec) -> MatchResult:
        """Match ``spec`` against ``frame`` in canonical 1920x1080 BGR coordinates."""
        t0 = time.perf_counter()
        template = self._load_template(spec.path)
        frame_h, frame_w = frame.shape[:2]

        if spec.roi is not None:
            clamped = clamp_roi(spec.roi, frame_h, frame_w)
            if clamped is None:
                elapsed_ms = (time.perf_counter() - t0) * 1000.0
                ann = DebugAnnotation(
                    kind="template",
                    label=spec.name,
                    roi=spec.roi,
                    box=None,
                    score=0.0,
                    matched=False,
                    elapsed_ms=elapsed_ms,
                )
                self._record_annotation(ann, spec.name)
                return MatchResult(
                    matched=False,
                    score=0.0,
                    template_name=spec.name,
                    elapsed_ms=elapsed_ms,
                )
            roi_x, roi_y = clamped.x, clamped.y
            region = frame[clamped.y : clamped.y2, clamped.x : clamped.x2]
        else:
            roi_x, roi_y = 0, 0
            region = frame

        tpl_h, tpl_w = template.shape[:2]
        reg_h, reg_w = region.shape[:2]
        if reg_h < tpl_h or reg_w < tpl_w:
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            ann = DebugAnnotation(
                kind="template",
                label=spec.name,
                roi=spec.roi,
                box=None,
                score=0.0,
                matched=False,
                elapsed_ms=elapsed_ms,
            )
            self._record_annotation(ann, spec.name)
            return MatchResult(
                matched=False,
                score=0.0,
                template_name=spec.name,
                elapsed_ms=elapsed_ms,
            )

        res = cv2.matchTemplate(region, template, cv2.TM_CCOEFF_NORMED)
        _, max_val, _, max_loc = cv2.minMaxLoc(res)
        score = float(max_val)
        if not math.isfinite(score):
            score = 0.0

        max_x, max_y = max_loc
        box = Rect(x=roi_x + max_x, y=roi_y + max_y, w=tpl_w, h=tpl_h)
        score_ok = score >= spec.threshold
        hsv_passed = True

        if spec.hsv_range is not None and score_ok:
            patch = frame[box.y : box.y2, box.x : box.x2]
            hsv = cv2.cvtColor(patch, cv2.COLOR_BGR2HSV)
            mean_h, mean_s, mean_v, _ = cv2.mean(hsv)
            r = spec.hsv_range
            hsv_passed = (
                r.h_min <= mean_h <= r.h_max
                and r.s_min <= mean_s <= r.s_max
                and r.v_min <= mean_v <= r.v_max
            )

        matched = score_ok and hsv_passed
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        ann = DebugAnnotation(
            kind="template",
            label=spec.name,
            roi=spec.roi,
            box=box if score_ok else None,
            score=score,
            matched=matched,
            elapsed_ms=elapsed_ms,
        )
        self._record_annotation(ann, spec.name)
        return MatchResult(
            matched=matched,
            score=score,
            box=box if score_ok else None,
            hsv_passed=hsv_passed,
            elapsed_ms=elapsed_ms,
            template_name=spec.name,
        )
