"""Visual debug overlay renderer for template, OCR, ROI, and click annotations."""

from __future__ import annotations

from collections.abc import Sequence

import cv2
import numpy as np

from exilium_pilot.models.common import Rect
from exilium_pilot.models.vision import DebugAnnotation

_COLOR_ROI = (220, 200, 50)
_COLOR_MATCH = (60, 220, 90)
_COLOR_FAIL = (60, 60, 230)
_COLOR_CLICK = (40, 180, 255)
_COLOR_SHADOW = (15, 15, 15)


def _safe_ascii(text: str) -> str:
    return text.encode("ascii", errors="replace").decode("ascii")


def _draw_dashed_rect(
    image: np.ndarray,
    rect: Rect,
    color: tuple[int, int, int],
    thickness: int = 1,
    dash: int = 8,
    gap: int = 6,
) -> None:
    x1, y1 = rect.x, rect.y
    x2, y2 = rect.x2 - 1, rect.y2 - 1
    step = dash + gap

    for x in range(x1, x2 + 1, step):
        seg_end = min(x + dash, x2)
        cv2.line(image, (x, y1), (seg_end, y1), color, thickness)
        cv2.line(image, (x, y2), (seg_end, y2), color, thickness)

    for y in range(y1, y2 + 1, step):
        seg_end = min(y + dash, y2)
        cv2.line(image, (x1, y), (x1, seg_end), color, thickness)
        cv2.line(image, (x2, y), (x2, seg_end), color, thickness)


def _draw_crosshair(image: np.ndarray, rect: Rect, color: tuple[int, int, int]) -> None:
    cx, cy = rect.center.x, rect.center.y
    arm = 12
    cv2.line(image, (cx - arm, cy), (cx + arm, cy), color, thickness=2)
    cv2.line(image, (cx, cy - arm), (cx, cy + arm), color, thickness=2)
    cv2.circle(image, (cx, cy), 5, color, thickness=1, lineType=cv2.LINE_AA)


def render_annotations(
    frame: np.ndarray,
    annotations: Sequence[DebugAnnotation],
) -> np.ndarray:
    """Return a copy of ``frame`` with debug overlays drawn for each annotation."""
    canvas = frame.copy()

    for ann in annotations:
        if ann.roi is not None:
            _draw_dashed_rect(canvas, ann.roi, _COLOR_ROI, thickness=1)

        label_color = _COLOR_ROI
        if ann.kind == "click" and ann.box is not None:
            _draw_crosshair(canvas, ann.box, _COLOR_CLICK)
            label_color = _COLOR_CLICK
        elif ann.box is not None:
            label_color = _COLOR_MATCH if ann.matched else _COLOR_FAIL
            cv2.rectangle(
                canvas,
                (ann.box.x, ann.box.y),
                (ann.box.x2 - 1, ann.box.y2 - 1),
                label_color,
                thickness=2,
            )

        parts = [ann.label]
        if ann.score is not None:
            parts.append(f"{ann.score:.2f}")
        if ann.kind == "ocr" and ann.text:
            parts.append(ann.text[:24])
        text = _safe_ascii(" ".join(parts))

        anchor = ann.box if ann.box is not None else ann.roi
        if anchor is not None and text:
            tx = max(0, anchor.x)
            ty = max(14, anchor.y - 6)
            cv2.putText(
                canvas,
                text,
                (tx + 1, ty + 1),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.48,
                _COLOR_SHADOW,
                2,
                cv2.LINE_AA,
            )
            cv2.putText(
                canvas,
                text,
                (tx, ty),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.48,
                label_color,
                1,
                cv2.LINE_AA,
            )

    return canvas
