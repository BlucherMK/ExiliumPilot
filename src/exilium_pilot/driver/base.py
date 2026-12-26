"""Abstract interfaces and protocols for window capture and input driving."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Protocol

import numpy as np
from pydantic import BaseModel

from exilium_pilot.models.common import Point


class WindowInfo(BaseModel):
    """Metadata describing the target client window or mock surface."""

    hwnd: int
    title: str
    client_width: int
    client_height: int
    dpi_aware: bool = True
    elevated_mismatch: bool = False
    backend: str = "win32"
    effective_viewport: tuple[int, int, int, int] | None = None
    scale_factor: float = 1.0
    resolution_mode: str = "native_16_9"


class CaptureBackend(Protocol):
    """Protocol for capturing raw client-area BGR frames."""

    def grab(self) -> np.ndarray:
        """Capture and return a raw client-area BGR frame."""
        ...

    def get_window_info(self) -> WindowInfo:
        """Return metadata for the target window."""
        ...


class InputDriver(Protocol):
    """Protocol for dispatching mouse and keyboard actions."""

    dry_run: bool

    def click(self, pt: Point, *, jitter_px: int = 4) -> None:
        """Click at a canonical 1920x1080 point with optional truncated jitter."""
        ...

    def long_press(self, pt: Point, duration_ms: int) -> None:
        """Press and hold the primary button at ``pt`` for ``duration_ms``."""
        ...

    def drag(self, start: Point, end: Point, duration_ms: int = 450) -> None:
        """Drag from ``start`` to ``end`` over approximately ``duration_ms``."""
        ...

    def scroll(self, pt: Point, delta: int) -> None:
        """Scroll the mouse wheel at ``pt`` by ``delta`` wheel units."""
        ...

    def press_key(self, vk_code: int) -> None:
        """Press and release a Windows virtual key code."""
        ...


class Controller(ABC):
    """Unified normalized capture + input abstraction over real and mock devices."""

    @abstractmethod
    def capture(self) -> np.ndarray:
        """Return a canonical (1080, 1920, 3) BGR uint8 frame."""

    @abstractmethod
    def click(self, pt: Point, *, jitter_px: int = 4) -> None:
        """Perform a click at a canonical 1920x1080 point."""

    @abstractmethod
    def long_press(self, pt: Point, duration_ms: int) -> None:
        """Perform a long press at a canonical 1920x1080 point."""

    @abstractmethod
    def drag(self, start: Point, end: Point, duration_ms: int = 450) -> None:
        """Perform a drag gesture between two canonical 1920x1080 points."""

    @abstractmethod
    def scroll(self, pt: Point, delta: int) -> None:
        """Perform a scroll wheel event at a canonical 1920x1080 point."""

    @abstractmethod
    def press_key(self, vk_code: int) -> None:
        """Send a virtual key tap."""

    @abstractmethod
    def get_window_info(self) -> WindowInfo:
        """Return metadata for the active window or mock backend."""

    @property
    @abstractmethod
    def is_dry_run(self) -> bool:
        """Return True when real input dispatch is suppressed."""

    def set_dry_run(self, dry_run: bool) -> None:
        """Update whether real input dispatch is suppressed at runtime."""
        raise NotImplementedError(f"{type(self).__name__} does not support set_dry_run().")

    def close(self) -> None:
        """Release any background threads or OS handles owned by the controller."""
