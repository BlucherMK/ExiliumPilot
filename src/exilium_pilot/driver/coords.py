"""Canonical 1920x1080 coordinate mapping and frame normalization."""

from __future__ import annotations

import cv2
import numpy as np

from exilium_pilot.models.common import AspectRatioError, CaptureBlackFrameError, Point

CANONICAL_WIDTH = 1920
CANONICAL_HEIGHT = 1080
TARGET_ASPECT_RATIO = 16.0 / 9.0
MAX_ASPECT_RATIO_DEVIATION = 0.02


class CoordinateMapper:
    """Maps between canonical 1920x1080 coordinates and client pixel coordinates."""

    def __init__(self, client_width: int, client_height: int) -> None:
        if client_width <= 0 or client_height <= 0:
            raise AspectRatioError(
                f"Client dimensions must be positive, got {client_width}x{client_height}."
            )
        self.client_width = client_width
        self.client_height = client_height

    def validate_aspect_ratio(self) -> None:
        """Raise AspectRatioError when client aspect ratio deviates beyond 16:9 tolerance."""
        ratio = self.client_width / self.client_height
        deviation = abs(ratio - TARGET_ASPECT_RATIO)
        if deviation > MAX_ASPECT_RATIO_DEVIATION:
            raise AspectRatioError(
                f"Client aspect ratio {ratio:.4f} ({self.client_width}x{self.client_height}) "
                f"deviates from 16:9 ({TARGET_ASPECT_RATIO:.4f}) by {deviation:.4f} "
                f"(max {MAX_ASPECT_RATIO_DEVIATION:.4f})."
            )

    def normalize_frame(self, raw_bgr: np.ndarray) -> np.ndarray:
        """Validate a BGR frame and normalize it to canonical (1080, 1920, 3) uint8 shape."""
        if raw_bgr.size == 0:
            raise CaptureBlackFrameError("Captured frame is empty.")
        if raw_bgr.ndim != 3 or raw_bgr.shape[2] != 3:
            raise ValueError(f"Expected 3-channel BGR frame, got shape {raw_bgr.shape}.")
        if not np.any(raw_bgr):
            raise CaptureBlackFrameError("Captured frame is completely black.")

        frame = raw_bgr if raw_bgr.dtype == np.uint8 else np.asarray(raw_bgr, dtype=np.uint8)
        height, width = frame.shape[:2]
        if height == CANONICAL_HEIGHT and width == CANONICAL_WIDTH:
            return frame.copy()

        shrinking = (width * height) > (CANONICAL_WIDTH * CANONICAL_HEIGHT)
        interpolation = cv2.INTER_AREA if shrinking else cv2.INTER_LINEAR
        resized = cv2.resize(
            frame, (CANONICAL_WIDTH, CANONICAL_HEIGHT), interpolation=interpolation
        )
        return np.asarray(resized, dtype=np.uint8)

    def to_client(self, pt: Point) -> Point:
        """Map a canonical 1920x1080 point into clamped client-area pixel coordinates."""
        cx = round(pt.x * self.client_width / CANONICAL_WIDTH)
        cy = round(pt.y * self.client_height / CANONICAL_HEIGHT)
        clamped_x = max(0, min(self.client_width - 1, cx))
        clamped_y = max(0, min(self.client_height - 1, cy))
        return Point(x=clamped_x, y=clamped_y)

    def to_canonical(self, client_pt: Point) -> Point:
        """Map a client-area pixel coordinate back into clamped canonical 1920x1080 space."""
        lx = round(client_pt.x * CANONICAL_WIDTH / self.client_width)
        ly = round(client_pt.y * CANONICAL_HEIGHT / self.client_height)
        clamped_x = max(0, min(CANONICAL_WIDTH - 1, lx))
        clamped_y = max(0, min(CANONICAL_HEIGHT - 1, ly))
        return Point(x=clamped_x, y=clamped_y)
