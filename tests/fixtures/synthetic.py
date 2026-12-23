"""Programmatic 1920x1080 BGR fixture builders for automated tests."""

from __future__ import annotations

import cv2
import numpy as np

from exilium_pilot.driver.coords import CANONICAL_HEIGHT, CANONICAL_WIDTH
from exilium_pilot.models.common import Rect


def make_canvas(
    bg_bgr: tuple[int, int, int] = (20, 24, 30),
    width: int = CANONICAL_WIDTH,
    height: int = CANONICAL_HEIGHT,
) -> np.ndarray:
    """Create a solid non-black BGR uint8 canvas."""
    canvas = np.empty((height, width, 3), dtype=np.uint8)
    canvas[:, :] = bg_bgr
    return canvas


def draw_button(
    frame: np.ndarray,
    rect: Rect,
    bgr: tuple[int, int, int],
    label: str | None = None,
    label_color: tuple[int, int, int] = (240, 240, 240),
) -> np.ndarray:
    """Draw a crisp bordered button rectangle (and optional centered label) onto ``frame``."""
    cv2.rectangle(frame, (rect.x, rect.y), (rect.x2 - 1, rect.y2 - 1), bgr, thickness=-1)
    border = tuple(min(255, c + 45) for c in bgr)
    cv2.rectangle(frame, (rect.x, rect.y), (rect.x2 - 1, rect.y2 - 1), border, thickness=2)
    if label:
        font = cv2.FONT_HERSHEY_SIMPLEX
        scale = 0.8
        thickness = 2
        (text_w, text_h), _ = cv2.getTextSize(label, font, scale, thickness)
        tx = rect.x + max(0, (rect.w - text_w) // 2)
        ty = rect.y + max(text_h, (rect.h + text_h) // 2)
        cv2.putText(frame, label, (tx, ty), font, scale, label_color, thickness, cv2.LINE_AA)
    return frame


def crop_template(frame: np.ndarray, rect: Rect) -> np.ndarray:
    """Return a contiguous copy of ``frame`` cropped to ``rect``."""
    return frame[rect.y : rect.y2, rect.x : rect.x2].copy()
