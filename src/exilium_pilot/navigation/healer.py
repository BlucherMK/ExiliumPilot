"""Deterministic popup healer, Collapse-Piece hard guardrail, and forensic snapshots."""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from exilium_pilot.core.events import EngineEvent, EventBus, EventLevel
from exilium_pilot.driver.base import Controller
from exilium_pilot.models.common import Rect, TaskOutcome
from exilium_pilot.models.vision import DebugAnnotation
from exilium_pilot.navigation.schema import (
    AnchorGroup,
    HardGuardrailError,
    PopupSpec,
    RecoveryAction,
    TransitionAction,
)
from exilium_pilot.vision.annotator import render_annotations
from exilium_pilot.vision.matcher import TemplateMatcher
from exilium_pilot.vision.ocr import LocalOcrEngine

__all__ = [
    "DeterministicHealer",
    "HardGuardrailError",
    "evaluate_anchor_group",
    "execute_transition_action",
]

_DEFAULT_DANGER_KEYWORDS = ("坍塌晶条", "购买晶条", "基原信息核")
_SENSITIVE_KEY_RE = re.compile(r"token|password|secret|cookie|auth|credential", re.IGNORECASE)
_UNSAFE_DIR_CHARS_RE = re.compile(r"[^A-Za-z0-9_-]+")


def _clamp_unit(value: float) -> float:
    return max(0.0, min(1.0, value))


def _sanitize_value(value: Any) -> Any:
    if isinstance(value, dict):
        return {
            str(k): ("[REDACTED]" if _SENSITIVE_KEY_RE.search(str(k)) else _sanitize_value(v))
            for k, v in value.items()
        }
    if isinstance(value, list | tuple):
        return [_sanitize_value(item) for item in value]
    return value


def _sanitize_dir_segment(name: str) -> str:
    cleaned = _UNSAFE_DIR_CHARS_RE.sub("_", name).strip("_")
    return cleaned or "task"


def _write_png_unicode_safe(path: Path, image: np.ndarray) -> None:
    ok, encoded = cv2.imencode(".png", image)
    if not ok:
        raise OSError(f"Failed to encode PNG image for {path}")
    encoded.tofile(str(path))


def evaluate_anchor_group(
    frame: np.ndarray,
    group: AnchorGroup,
    matcher: TemplateMatcher,
    ocr: LocalOcrEngine,
) -> tuple[bool, float, list[DebugAnnotation]]:
    """Evaluate all/any anchors in ``group`` and return ``(matched, confidence, annotations)``."""
    annotations: list[DebugAnnotation] = []
    matched_flags: list[bool] = []
    scores: list[float] = []
    weights: list[float] = []

    for anchor in group.items:
        weights.append(anchor.weight)
        if anchor.kind == "template":
            assert anchor.template is not None
            try:
                res = matcher.match(frame, anchor.template)
            except FileNotFoundError:
                ann = DebugAnnotation(
                    kind="template",
                    label=anchor.template.name,
                    roi=anchor.template.roi,
                    box=None,
                    score=0.0,
                    text="missing_template",
                    matched=False,
                )
                annotations.append(ann)
                matched_flags.append(False)
                scores.append(0.0)
                if group.mode == "all_of":
                    return (False, 0.0, annotations)
                continue
            ann = DebugAnnotation(
                kind="template",
                label=anchor.template.name,
                roi=anchor.template.roi,
                box=res.box,
                score=res.score,
                matched=res.matched,
                elapsed_ms=res.elapsed_ms,
            )
            annotations.append(ann)
            matched_flags.append(res.matched)
            scores.append(_clamp_unit(res.score) if res.matched else 0.0)
            if group.mode == "all_of" and not res.matched:
                return (False, 0.0, annotations)
        else:
            assert anchor.ocr_text is not None
            box = ocr.find_text(
                frame,
                anchor.ocr_roi,
                anchor.ocr_text,
                fuzzy_threshold=anchor.fuzzy_threshold,
            )
            hit = box is not None
            conf = _clamp_unit(box.confidence) if box is not None else 0.0
            ann = DebugAnnotation(
                kind="ocr",
                label=anchor.ocr_text,
                roi=anchor.ocr_roi,
                box=box.box if box is not None else None,
                score=conf if hit else 0.0,
                text=box.text if box is not None else None,
                matched=hit,
            )
            annotations.append(ann)
            matched_flags.append(hit)
            scores.append(conf)
            if group.mode == "all_of" and not hit:
                return (False, 0.0, annotations)

    if group.mode == "all_of":
        total_w = sum(weights)
        weighted = sum(w * s for w, s in zip(weights, scores, strict=True))
        return (True, weighted / total_w if total_w > 0.0 else 0.0, annotations)

    if not any(matched_flags):
        return (False, 0.0, annotations)
    matched_w = sum(w for w, hit in zip(weights, matched_flags, strict=True) if hit)
    matched_weighted = sum(
        w * s for w, s, hit in zip(weights, scores, matched_flags, strict=True) if hit
    )
    return (True, matched_weighted / matched_w if matched_w > 0.0 else 0.0, annotations)


def execute_transition_action(
    frame: np.ndarray,
    action: TransitionAction,
    matcher: TemplateMatcher,
    ocr: LocalOcrEngine,
    controller: Controller,
) -> tuple[bool, DebugAnnotation | None]:
    """Execute a ``TransitionAction`` via ``controller`` and return ``(ok, annotation)``."""
    if action.kind == "click_point":
        assert action.point is not None
        controller.click(action.point)
        box = Rect(x=action.point.x, y=action.point.y, w=1, h=1)
        return (True, DebugAnnotation(kind="click", label="click_point", box=box, matched=True))

    if action.kind == "press_key":
        assert action.vk_code is not None
        controller.press_key(action.vk_code)
        return (True, None)

    if action.kind == "click_template":
        assert action.template is not None
        try:
            res = matcher.match(frame, action.template)
        except FileNotFoundError:
            return (
                False,
                DebugAnnotation(
                    kind="template",
                    label=action.template.name,
                    roi=action.template.roi,
                    box=None,
                    score=0.0,
                    text="missing_template",
                    matched=False,
                ),
            )
        if not res.matched or res.box is None:
            return (
                False,
                DebugAnnotation(
                    kind="template",
                    label=action.template.name,
                    roi=action.template.roi,
                    box=res.box,
                    score=res.score,
                    matched=False,
                    elapsed_ms=res.elapsed_ms,
                ),
            )
        controller.click(res.box.center)
        return (
            True,
            DebugAnnotation(
                kind="click",
                label=action.template.name,
                roi=action.template.roi,
                box=res.box,
                score=res.score,
                matched=True,
                elapsed_ms=res.elapsed_ms,
            ),
        )

    assert action.ocr_text is not None
    hit = ocr.find_text(frame, action.ocr_roi, action.ocr_text)
    if hit is None:
        return (
            False,
            DebugAnnotation(
                kind="ocr",
                label=action.ocr_text,
                roi=action.ocr_roi,
                matched=False,
            ),
        )
    controller.click(hit.box.center)
    return (
        True,
        DebugAnnotation(
            kind="click",
            label=action.ocr_text,
            roi=action.ocr_roi,
            box=hit.box,
            score=hit.confidence,
            text=hit.text,
            matched=True,
        ),
    )


class DeterministicHealer:
    """Offline popup dismisser, hard-guardrail blocker, and forensic snapshot writer."""

    def __init__(
        self,
        popups: Sequence[PopupSpec],
        matcher: TemplateMatcher,
        ocr: LocalOcrEngine,
        controller: Controller,
        snapshot_dir: Path,
        event_bus: EventBus | None = None,
        danger_keywords: Sequence[str] = _DEFAULT_DANGER_KEYWORDS,
        max_failures_before_pause: int = 5,
    ) -> None:
        self._popups = sorted(popups, key=lambda p: p.priority, reverse=True)
        self._matcher = matcher
        self._ocr = ocr
        self._controller = controller
        self._snapshot_dir = Path(snapshot_dir)
        self._event_bus = event_bus
        self._danger_keywords = tuple(danger_keywords)
        self._max_failures_before_pause = max(1, max_failures_before_pause)
        self._consecutive_failures = 0

    def reset_failure_count(self) -> None:
        """Reset consecutive recovery failure counter after observed forward progress."""
        self._consecutive_failures = 0

    def _publish(
        self,
        level: EventLevel,
        category: str,
        message: str,
        payload: dict[str, Any] | None = None,
    ) -> None:
        if self._event_bus is None:
            return
        self._event_bus.publish(
            EngineEvent(
                timestamp=datetime.now(UTC),
                level=level,
                category=category,
                message=message,
                payload=payload or {},
            )
        )

    def has_danger_keyword(self, frame: np.ndarray) -> str | None:
        """Return the first danger keyword found anywhere on ``frame``, or ``None``."""
        result = self._ocr.read_boxes(frame)
        for box in result.boxes:
            compact = "".join(box.text.split())
            for keyword in self._danger_keywords:
                if keyword in box.text or keyword in compact:
                    return keyword
        return None

    def guard_no_danger_keyword(self, frame: np.ndarray, *, task_name: str = "unknown") -> None:
        """Raise ``HardGuardrailError`` and emit an ERROR event if a danger keyword is visible."""
        danger_kw = self.has_danger_keyword(frame)
        if danger_kw is not None:
            self._publish(
                "ERROR",
                "healer.guardrail",
                f"{TaskOutcome.HARD_GUARDRAIL_COLLAPSE_PIECES.value}: detected {danger_kw!r}",
                {
                    "task_name": task_name,
                    "keyword": danger_kw,
                    "outcome": TaskOutcome.HARD_GUARDRAIL_COLLAPSE_PIECES.value,
                },
            )
            raise HardGuardrailError(
                f"{TaskOutcome.HARD_GUARDRAIL_COLLAPSE_PIECES.value}: detected {danger_kw!r}"
            )

    def try_recover(
        self,
        frame: np.ndarray,
        *,
        task_name: str = "unknown",
        annotations: Sequence[DebugAnnotation] = (),
    ) -> RecoveryAction:
        """Check hard guardrails, dismiss safe popups, press ESC, or pause with snapshot."""
        try:
            self.guard_no_danger_keyword(frame, task_name=task_name)
        except HardGuardrailError:
            return RecoveryAction.HARD_GUARDRAIL_ABORT

        all_annotations = list(annotations)
        ordered_popups = [
            *(p for p in self._popups if not p.safe),
            *(p for p in self._popups if p.safe),
        ]
        for popup in ordered_popups:
            matched, _, popup_anns = evaluate_anchor_group(
                frame, popup.detect, self._matcher, self._ocr
            )
            all_annotations.extend(popup_anns)
            if not matched:
                continue

            if not popup.safe:
                self._publish(
                    "ERROR",
                    "healer.guardrail",
                    f"{TaskOutcome.HARD_GUARDRAIL_COLLAPSE_PIECES.value}: unsafe popup {popup.id!r}",
                    {
                        "task_name": task_name,
                        "popup_id": popup.id,
                        "outcome": TaskOutcome.HARD_GUARDRAIL_COLLAPSE_PIECES.value,
                    },
                )
                return RecoveryAction.HARD_GUARDRAIL_ABORT

            if self._consecutive_failures + 1 >= self._max_failures_before_pause:
                self._consecutive_failures += 1
                self.save_forensic_snapshot(
                    frame,
                    all_annotations,
                    task_name=task_name,
                    reason=f"popup_loop_{popup.id}_{self._consecutive_failures}",
                )
                self._publish(
                    "ERROR",
                    "healer.paused",
                    f"Paused with forensic snapshot after repeated popup {popup.id!r}",
                    {"task_name": task_name, "failures": self._consecutive_failures},
                )
                return RecoveryAction.PAUSED_WITH_SNAPSHOT

            ok, action_ann = execute_transition_action(
                frame, popup.dismiss_action, self._matcher, self._ocr, self._controller
            )
            if action_ann is not None:
                all_annotations.append(action_ann)
            if ok:
                self._consecutive_failures += 1
                self._publish(
                    "INFO",
                    "healer.recovery",
                    f"Dismissed safe popup {popup.id!r}",
                    {"task_name": task_name, "popup_id": popup.id},
                )
                return RecoveryAction.DISMISSED_POPUP

        self._consecutive_failures += 1
        if self._consecutive_failures >= self._max_failures_before_pause:
            self.save_forensic_snapshot(
                frame,
                all_annotations,
                task_name=task_name,
                reason=f"unrecovered_after_{self._consecutive_failures}_attempts",
            )
            self._publish(
                "ERROR",
                "healer.paused",
                f"Paused with forensic snapshot after {self._consecutive_failures} failures",
                {"task_name": task_name, "failures": self._consecutive_failures},
            )
            return RecoveryAction.PAUSED_WITH_SNAPSHOT

        self._controller.press_key(0x1B)
        self._publish(
            "WARNING",
            "healer.recovery",
            f"Pressed ESC fallback ({self._consecutive_failures}/{self._max_failures_before_pause})",
            {"task_name": task_name, "failures": self._consecutive_failures},
        )
        return RecoveryAction.FALLBACK_NAV

    def save_forensic_snapshot(
        self,
        frame: np.ndarray,
        annotations: Sequence[DebugAnnotation],
        *,
        task_name: str,
        reason: str,
        extra_state: dict[str, Any] | None = None,
    ) -> Path:
        """Persist raw frame, annotated overlay, and sanitized ``state.json`` for diagnostics."""
        now = datetime.now(UTC)
        stamp = now.strftime("%Y%m%dT%H%M%S_%fZ")
        safe_name = _sanitize_dir_segment(task_name)
        snap_dir = self._snapshot_dir / f"{stamp}_{safe_name}"
        snap_dir.mkdir(parents=True, exist_ok=True)

        _write_png_unicode_safe(snap_dir / "raw.png", frame)
        annotated = render_annotations(frame, annotations)
        _write_png_unicode_safe(snap_dir / "annotated.png", annotated)

        recent_events = (
            [_sanitize_value(ev.model_dump(mode="json")) for ev in self._event_bus.recent(limit=50)]
            if self._event_bus is not None
            else []
        )
        state = {
            "task_name": task_name,
            "reason": reason,
            "timestamp": now.isoformat(),
            "consecutive_failures": self._consecutive_failures,
            "recent_events": recent_events,
            "extra_state": _sanitize_value(extra_state) if extra_state is not None else {},
        }
        (snap_dir / "state.json").write_text(
            json.dumps(state, ensure_ascii=False, indent=2, default=str),
            encoding="utf-8",
        )
        return snap_dir
