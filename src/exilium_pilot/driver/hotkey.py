"""Global emergency stop monitor using GetAsyncKeyState polling (no global hooks)."""

from __future__ import annotations

import ctypes
import sys
import threading
from collections.abc import Callable

from exilium_pilot.models.common import EmergencyStopError

_KEY_DOWN_HIGH_BIT = 0x8000


def _default_key_state(vk_code: int) -> int:
    if sys.platform != "win32":
        return 0
    windll = getattr(ctypes, "windll", None)
    if windll is None:
        return 0
    return int(windll.user32.GetAsyncKeyState(vk_code))


class GlobalEmergencyStop:
    """Polls a virtual key on a daemon thread and latches an emergency stop signal."""

    def __init__(
        self,
        vk_code: int = 0x79,
        poll_interval_sec: float = 0.025,
        key_state_fn: Callable[[int], int] | None = None,
    ) -> None:
        self.vk_code = vk_code
        self.poll_interval_sec = poll_interval_sec
        self._key_state_fn = key_state_fn or _default_key_state
        self._triggered = threading.Event()
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()

    @property
    def is_triggered(self) -> bool:
        """Return True once the emergency stop has been triggered until reset."""
        return self._triggered.is_set()

    def start(self) -> None:
        """Start the background daemon polling thread (idempotent)."""
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._stop_event.clear()
            thread = threading.Thread(
                target=self._poll_loop,
                name="exilium-emergency-stop",
                daemon=True,
            )
            self._thread = thread
            thread.start()

    def stop(self) -> None:
        """Stop the background polling thread cleanly without clearing triggered state."""
        with self._lock:
            thread = self._thread
            self._stop_event.set()
            self._thread = None
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=1.0)

    def trigger(self) -> None:
        """Manually latch the emergency stop signal."""
        self._triggered.set()

    def reset(self) -> None:
        """Clear the latched emergency stop signal."""
        self._triggered.clear()

    def check_or_raise(self) -> None:
        """Raise EmergencyStopError immediately if the emergency stop is latched."""
        if self._triggered.is_set():
            raise EmergencyStopError(f"Emergency stop triggered (hotkey vk=0x{self.vk_code:02X}).")

    def _poll_loop(self) -> None:
        while not self._stop_event.is_set():
            if self._key_state_fn(self.vk_code) & _KEY_DOWN_HIGH_BIT:
                self._triggered.set()
            self._stop_event.wait(self.poll_interval_sec)
