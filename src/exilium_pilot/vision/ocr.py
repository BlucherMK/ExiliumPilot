"""Local RapidOCR engine wrapper and deterministic OCR text parsers."""

from __future__ import annotations

import re
import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

import numpy as np

from exilium_pilot.core.events import EngineEvent, EventBus
from exilium_pilot.models.common import Rect
from exilium_pilot.models.vision import DebugAnnotation, OcrBox, OcrResult
from exilium_pilot.vision.matcher import clamp_roi

_CONFUSION_TABLE = str.maketrans({"O": "0", "o": "0", "l": "1", "I": "1", "|": "1"})
_NUMERIC_TOKEN_RE = re.compile(
    r"(?<![A-Za-z])"
    r"([0-9OolI|]+(?:[,，.][0-9OolI|]+)*(?:/[0-9OolI|]+(?:[,，.][0-9OolI|]+)*)*)"
    r"(?![A-Za-z])"
)
_SLASH_SPACE_RE = re.compile(r"\s*/\s*")
_COMMA_RE = re.compile(r"[,，]+")
_RATIO_RE = re.compile(r"(\d+)/(\d+)")
_INT_RE = re.compile(r"(\d+(?:\.\d+)?)([万亿])?")
_CN_UNIT_MULTIPLIERS = {"万": 10_000, "亿": 100_000_000}

_RAPID_OCR_INSTANCE: Any | None = None
_RAPID_OCR_LOCK = threading.Lock()
_RAPID_OCR_INFER_LOCK = threading.Lock()


def _get_rapid_ocr() -> Any:
    global _RAPID_OCR_INSTANCE
    if _RAPID_OCR_INSTANCE is None:
        with _RAPID_OCR_LOCK:
            if _RAPID_OCR_INSTANCE is None:
                from rapidocr_onnxruntime import RapidOCR

                _RAPID_OCR_INSTANCE = RapidOCR()
    return _RAPID_OCR_INSTANCE


def _default_rapid_ocr_backend(image: np.ndarray) -> list[OcrBox]:
    engine = _get_rapid_ocr()
    with _RAPID_OCR_INFER_LOCK:
        result, _ = engine(image)
    if not result:
        return []

    h, w = image.shape[:2]
    boxes: list[OcrBox] = []
    for item in result:
        poly, text, conf = item
        xs = [round(float(pt[0])) for pt in poly]
        ys = [round(float(pt[1])) for pt in poly]
        x1 = max(0, min(min(xs), max(0, w - 1)))
        y1 = max(0, min(min(ys), max(0, h - 1)))
        x2 = min(w, max(x1 + 1, max(xs)))
        y2 = min(h, max(y1 + 1, max(ys)))
        boxes.append(
            OcrBox(
                text=str(text),
                box=Rect(x=x1, y=y1, w=x2 - x1, h=y2 - y1),
                confidence=float(conf),
            )
        )
    return boxes


def normalize_numeric_ocr(raw: str) -> str:
    """Clean numeric separators and fix digit confusions inside standalone numeric tokens."""
    normalized = _SLASH_SPACE_RE.sub("/", raw.replace("／", "/"))

    def _replace_token(match: re.Match[str]) -> str:
        token = match.group(1)
        if any(ch.isdigit() for ch in token):
            return _COMMA_RE.sub("", token).translate(_CONFUSION_TABLE)
        return token

    return _NUMERIC_TOKEN_RE.sub(_replace_token, normalized)


def parse_ratio_text(raw: str) -> tuple[int, int] | None:
    """Parse an ``a/b`` ratio from noisy OCR text, returning ``None`` if absent."""
    cleaned = normalize_numeric_ocr(raw)
    match = _RATIO_RE.search(cleaned)
    if match is None:
        return None
    return (int(match.group(1)), int(match.group(2)))


def parse_int_text(raw: str) -> int | None:
    """Parse an integer (supporting commas, ``万``, ``亿``, and OCR digit noise)."""
    cleaned = normalize_numeric_ocr(raw)
    for match in _INT_RE.finditer(cleaned):
        num_str, unit = match.group(1), match.group(2)
        if unit is not None:
            return int(Decimal(num_str) * _CN_UNIT_MULTIPLIERS[unit])
        if "." not in num_str:
            return int(num_str)
    return None


def fuzzy_similarity(a: str, b: str) -> float:
    """Compute normalized Levenshtein similarity in ``[0.0, 1.0]``."""
    na = "".join(a.split()).casefold()
    nb = "".join(b.split()).casefold()
    if not na and not nb:
        return 1.0
    if not na or not nb:
        return 0.0

    # Keep the shorter sequence along the inner DP axis for minimal memory use.
    if len(na) < len(nb):
        na, nb = nb, na

    prev = list(range(len(nb) + 1))
    for i, ch_a in enumerate(na, start=1):
        curr = [i]
        for j, ch_b in enumerate(nb, start=1):
            cost = 0 if ch_a == ch_b else 1
            curr.append(min(curr[j - 1] + 1, prev[j] + 1, prev[j - 1] + cost))
        prev = curr

    return 1.0 - prev[-1] / len(na)


class LocalOcrEngine:
    """Offline OCR wrapper with lazy RapidOCR initialization and injectable test backend."""

    def __init__(
        self,
        backend: Callable[[np.ndarray], list[OcrBox]] | None = None,
        event_bus: EventBus | None = None,
    ) -> None:
        self._backend = backend if backend is not None else _default_rapid_ocr_backend
        self._event_bus = event_bus

    def _emit_annotation(
        self,
        roi: Rect | None,
        boxes: list[OcrBox],
        elapsed_ms: float,
    ) -> None:
        if self._event_bus is None:
            return
        ann = DebugAnnotation(
            kind="ocr",
            label="ocr",
            roi=roi,
            box=boxes[0].box if len(boxes) == 1 else None,
            score=boxes[0].confidence if len(boxes) == 1 else None,
            text=" | ".join(b.text for b in boxes) if boxes else None,
            matched=bool(boxes),
            elapsed_ms=elapsed_ms,
        )
        self._event_bus.publish(
            EngineEvent(
                timestamp=datetime.now(UTC),
                level="DEBUG",
                category="vision.annotation",
                message=f"ocr boxes={len(boxes)} elapsed_ms={elapsed_ms:.1f}",
                payload={"annotation": ann.model_dump(mode="json")},
            )
        )

    def read_boxes(self, frame: np.ndarray, roi: Rect | None = None) -> OcrResult:
        """Run OCR over ``frame`` (or clamped ``roi``) and return canonical 1080p boxes."""
        t0 = time.perf_counter()
        frame_h, frame_w = frame.shape[:2]

        if roi is not None:
            clamped = clamp_roi(roi, frame_h, frame_w)
            if clamped is None:
                elapsed_ms = (time.perf_counter() - t0) * 1000.0
                self._emit_annotation(roi, [], elapsed_ms)
                return OcrResult(boxes=[], elapsed_ms=elapsed_ms)
            roi_x, roi_y = clamped.x, clamped.y
            crop = frame[clamped.y : clamped.y2, clamped.x : clamped.x2]
        else:
            roi_x, roi_y = 0, 0
            crop = frame

        raw_boxes = self._backend(crop)
        offset_boxes = [
            OcrBox(
                text=b.text,
                box=Rect(x=b.box.x + roi_x, y=b.box.y + roi_y, w=b.box.w, h=b.box.h),
                confidence=b.confidence,
            )
            for b in raw_boxes
        ]
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        self._emit_annotation(roi, offset_boxes, elapsed_ms)
        return OcrResult(boxes=offset_boxes, elapsed_ms=elapsed_ms)

    def read_ratio(self, frame: np.ndarray, roi: Rect) -> tuple[int, int] | None:
        """Read an ``a/b`` ratio from ``roi``, checking boxes individually then joined."""
        result = self.read_boxes(frame, roi=roi)
        for box in result.boxes:
            parsed = parse_ratio_text(box.text)
            if parsed is not None:
                return parsed
        if not result.boxes:
            return None
        return parse_ratio_text(" ".join(b.text for b in result.boxes))

    def read_int(self, frame: np.ndarray, roi: Rect) -> int | None:
        """Read an integer from ``roi``, checking boxes individually then joined."""
        result = self.read_boxes(frame, roi=roi)
        for box in result.boxes:
            parsed = parse_int_text(box.text)
            if parsed is not None:
                return parsed
        if not result.boxes:
            return None
        return parse_int_text(" ".join(b.text for b in result.boxes))

    def find_text(
        self,
        frame: np.ndarray,
        roi: Rect | None,
        target: str,
        fuzzy_threshold: float = 0.75,
    ) -> OcrBox | None:
        """Find best OCR box matching ``target`` by exact substring or fuzzy similarity."""
        if not target:
            return None

        result = self.read_boxes(frame, roi=roi)
        best_exact: tuple[float, float, OcrBox] | None = None
        best_fuzzy: tuple[float, float, OcrBox] | None = None

        for box in result.boxes:
            sim = fuzzy_similarity(box.text, target)
            if target in box.text:
                cand = (sim, box.confidence, box)
                if best_exact is None or (cand[0], cand[1]) > (best_exact[0], best_exact[1]):
                    best_exact = cand
            elif sim >= fuzzy_threshold:
                cand = (sim, box.confidence, box)
                if best_fuzzy is None or (cand[0], cand[1]) > (best_fuzzy[0], best_fuzzy[1]):
                    best_fuzzy = cand

        if best_exact is not None:
            return best_exact[2]
        if best_fuzzy is not None:
            return best_fuzzy[2]
        return None
