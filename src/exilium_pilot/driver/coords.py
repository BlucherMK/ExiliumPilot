"""Canonical 1920x1080 adaptive coordinate mapping and frame normalization."""

from __future__ import annotations

from typing import Literal

import cv2
import numpy as np

from exilium_pilot.models.common import AspectRatioError, CaptureBlackFrameError, Point
from exilium_pilot.models.config import AspectMode

CANONICAL_WIDTH = 1920
CANONICAL_HEIGHT = 1080
TARGET_ASPECT_RATIO = 16.0 / 9.0
MAX_ASPECT_RATIO_DEVIATION = 0.02
_BLACK_BAR_LUMA_THRESHOLD = 14.0

ResolutionMode = Literal["native_16_9", "letterbox_16_9", "pillarbox_16_9", "stretch"]


def compute_centered_16_9_viewport(width: int, height: int) -> tuple[int, int, int, int]:
    """Return the largest centered 16:9 ``(x, y, w, h)`` viewport fitting inside ``width x height``."""
    ratio = width / height
    if abs(ratio - TARGET_ASPECT_RATIO) <= MAX_ASPECT_RATIO_DEVIATION:
        return (0, 0, width, height)
    if ratio < TARGET_ASPECT_RATIO:
        # Taller / squarer screen (e.g. 2560x1600 16:10, 3000x2000 3:2) -> top/bottom letterbox
        vp_w = width
        vp_h = max(1, min(height, round(width / TARGET_ASPECT_RATIO)))
        vp_x = 0
        vp_y = (height - vp_h) // 2
        return (vp_x, vp_y, vp_w, vp_h)
    # Wider screen (e.g. 3440x1440 21:9, 5120x1440 32:9) -> left/right pillarbox
    vp_h = height
    vp_w = max(1, min(width, round(height * TARGET_ASPECT_RATIO)))
    vp_x = (width - vp_w) // 2
    vp_y = 0
    return (vp_x, vp_y, vp_w, vp_h)


def _has_symmetric_black_bars(
    frame: np.ndarray,
    viewport: tuple[int, int, int, int],
) -> bool:
    """Return True when the excluded letterbox/pillarbox margins are dark uniform bars."""
    height, width = frame.shape[:2]
    vp_x, vp_y, vp_w, vp_h = viewport
    if vp_y >= 4 and (height - (vp_y + vp_h)) >= 4:
        top_strip = frame[:vp_y, :, :]
        bot_strip = frame[vp_y + vp_h :, :, :]
        return bool(
            float(top_strip.mean()) < _BLACK_BAR_LUMA_THRESHOLD
            and float(bot_strip.mean()) < _BLACK_BAR_LUMA_THRESHOLD
        )
    if vp_x >= 4 and (width - (vp_x + vp_w)) >= 4:
        left_strip = frame[:, :vp_x, :]
        right_strip = frame[:, vp_x + vp_w :, :]
        return bool(
            float(left_strip.mean()) < _BLACK_BAR_LUMA_THRESHOLD
            and float(right_strip.mean()) < _BLACK_BAR_LUMA_THRESHOLD
        )
    return False


class CoordinateMapper:
    """Adaptive mapper between canonical 1920x1080 space and arbitrary client resolutions.

    Supports any 16:9 resolution (720p, 1080p, 1440p, 4K) as well as non-16:9 screens
    (1600p 16:10, 2000p 3:2, 21:9 ultrawide) by automatically detecting centered 16:9
    letterbox/pillarbox bars or falling back to smooth full-client scaling.
    """

    def __init__(
        self,
        client_width: int,
        client_height: int,
        *,
        aspect_mode: AspectMode = "auto",
    ) -> None:
        if client_width <= 0 or client_height <= 0:
            raise AspectRatioError(
                f"Client dimensions must be positive, got {client_width}x{client_height}."
            )
        self.client_width = client_width
        self.client_height = client_height
        self.aspect_mode: AspectMode = aspect_mode
        self._effective_viewport: tuple[int, int, int, int] = (0, 0, client_width, client_height)
        self._resolution_mode: ResolutionMode = "native_16_9"
        self._configure_default_viewport()

    def _configure_default_viewport(self) -> None:
        ratio = self.client_width / self.client_height
        is_16_9 = abs(ratio - TARGET_ASPECT_RATIO) <= MAX_ASPECT_RATIO_DEVIATION
        if is_16_9:
            self._effective_viewport = (0, 0, self.client_width, self.client_height)
            self._resolution_mode = "native_16_9"
            return
        if self.aspect_mode in ("auto", "letterbox"):
            vp = compute_centered_16_9_viewport(self.client_width, self.client_height)
            self._effective_viewport = vp
            self._resolution_mode = "letterbox_16_9" if vp[1] > 0 else "pillarbox_16_9"
            return
        # stretch or strict_16_9 (strict_16_9 enforces via validate_aspect_ratio)
        self._effective_viewport = (0, 0, self.client_width, self.client_height)
        self._resolution_mode = "stretch"

    @property
    def effective_viewport(self) -> tuple[int, int, int, int]:
        """Active ``(x, y, w, h)`` client region mapped to canonical 1920x1080 space."""
        return self._effective_viewport

    @property
    def resolution_mode(self) -> ResolutionMode:
        """Current resolved scaling mode for telemetry and diagnostics."""
        return self._resolution_mode

    @property
    def scale_factor(self) -> float:
        """Active viewport width ratio relative to canonical 1920px."""
        return round(self._effective_viewport[2] / CANONICAL_WIDTH, 3)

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
        """Validate a BGR frame and adaptively normalize it to canonical (1080, 1920, 3) uint8."""
        if raw_bgr.size == 0:
            raise CaptureBlackFrameError("Captured frame is empty.")
        if raw_bgr.ndim != 3 or raw_bgr.shape[2] != 3:
            raise ValueError(f"Expected 3-channel BGR frame, got shape {raw_bgr.shape}.")
        if not np.any(raw_bgr):
            raise CaptureBlackFrameError("Captured frame is completely black.")

        frame = raw_bgr if raw_bgr.dtype == np.uint8 else np.asarray(raw_bgr, dtype=np.uint8)
        height, width = frame.shape[:2]

        if self.aspect_mode == "strict_16_9":
            ratio = width / height
            if abs(ratio - TARGET_ASPECT_RATIO) > MAX_ASPECT_RATIO_DEVIATION:
                raise AspectRatioError(
                    f"Frame aspect ratio {ratio:.4f} ({width}x{height}) deviates from 16:9 "
                    f"under strict_16_9 mode."
                )

        if width == CANONICAL_WIDTH and height == CANONICAL_HEIGHT:
            if self.client_width == CANONICAL_WIDTH and self.client_height == CANONICAL_HEIGHT:
                self._effective_viewport = (0, 0, CANONICAL_WIDTH, CANONICAL_HEIGHT)
                self._resolution_mode = "native_16_9"
            return frame.copy()

        # Sync client dimensions when raw capture matches a resized client area
        if width != self.client_width or height != self.client_height:
            self.client_width = width
            self.client_height = height

        ratio = width / height
        is_16_9 = abs(ratio - TARGET_ASPECT_RATIO) <= MAX_ASPECT_RATIO_DEVIATION

        if is_16_9 or self.aspect_mode == "stretch":
            self._effective_viewport = (0, 0, width, height)
            self._resolution_mode = "native_16_9" if is_16_9 else "stretch"
            region = frame
        else:
            centered = compute_centered_16_9_viewport(width, height)
            use_crop = self.aspect_mode == "letterbox" or _has_symmetric_black_bars(frame, centered)
            if use_crop:
                vp_x, vp_y, vp_w, vp_h = centered
                self._effective_viewport = centered
                self._resolution_mode = "letterbox_16_9" if vp_y > 0 else "pillarbox_16_9"
                region = frame[vp_y : vp_y + vp_h, vp_x : vp_x + vp_w]
            else:
                self._effective_viewport = (0, 0, width, height)
                self._resolution_mode = "stretch"
                region = frame

        reg_h, reg_w = region.shape[:2]
        if reg_h == CANONICAL_HEIGHT and reg_w == CANONICAL_WIDTH:
            return region.copy()

        shrinking = (reg_w * reg_h) > (CANONICAL_WIDTH * CANONICAL_HEIGHT)
        interpolation = cv2.INTER_AREA if shrinking else cv2.INTER_LINEAR
        resized = cv2.resize(
            region, (CANONICAL_WIDTH, CANONICAL_HEIGHT), interpolation=interpolation
        )
        return np.asarray(resized, dtype=np.uint8)

    def to_client(self, pt: Point) -> Point:
        """Map a canonical 1920x1080 point into clamped client-area pixel coordinates."""
        vp_x, vp_y, vp_w, vp_h = self._effective_viewport
        cx = vp_x + round(pt.x * vp_w / CANONICAL_WIDTH)
        cy = vp_y + round(pt.y * vp_h / CANONICAL_HEIGHT)
        clamped_x = max(vp_x, min(vp_x + vp_w - 1, cx))
        clamped_y = max(vp_y, min(vp_y + vp_h - 1, cy))
        return Point(
            x=max(0, min(self.client_width - 1, clamped_x)),
            y=max(0, min(self.client_height - 1, clamped_y)),
        )

    def to_canonical(self, client_pt: Point) -> Point:
        """Map a client-area pixel coordinate back into clamped canonical 1920x1080 space."""
        vp_x, vp_y, vp_w, vp_h = self._effective_viewport
        lx = round((client_pt.x - vp_x) * CANONICAL_WIDTH / vp_w)
        ly = round((client_pt.y - vp_y) * CANONICAL_HEIGHT / vp_h)
        clamped_x = max(0, min(CANONICAL_WIDTH - 1, lx))
        clamped_y = max(0, min(CANONICAL_HEIGHT - 1, ly))
        return Point(x=clamped_x, y=clamped_y)
