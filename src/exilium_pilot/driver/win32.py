"""Win32 capture backends, humanized SendInput driver, DPI awareness, and elevation guards."""

from __future__ import annotations

import ctypes
import math
import random
import re
import sys
import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

import numpy as np

from exilium_pilot.core.events import EngineEvent, EventBus
from exilium_pilot.driver.base import CaptureBackend, Controller, InputDriver, WindowInfo
from exilium_pilot.driver.coords import CANONICAL_HEIGHT, CANONICAL_WIDTH, CoordinateMapper
from exilium_pilot.driver.hotkey import GlobalEmergencyStop
from exilium_pilot.models.common import (
    CaptureBlackFrameError,
    ElevationMismatchError,
    ExiliumError,
    Point,
)

# Win32 constants
_DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = -4
_PW_RENDERFULLCONTENT = 2
_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_TOKEN_QUERY = 0x0008
_TOKEN_ELEVATION = 20
_ERROR_ACCESS_DENIED = 5

_INPUT_MOUSE = 0
_INPUT_KEYBOARD = 1
_MOUSEEVENTF_MOVE = 0x0001
_MOUSEEVENTF_LEFTDOWN = 0x0002
_MOUSEEVENTF_LEFTUP = 0x0004
_MOUSEEVENTF_WHEEL = 0x0800
_MOUSEEVENTF_VIRTUALDESK = 0x4000
_MOUSEEVENTF_ABSOLUTE = 0x8000
_KEYEVENTF_KEYUP = 0x0002

_SM_XVIRTUALSCREEN = 76
_SM_YVIRTUALSCREEN = 77
_SM_CXVIRTUALSCREEN = 78
_SM_CYVIRTUALSCREEN = 79

_WM_KEYDOWN = 0x0100
_WM_KEYUP = 0x0101
_WM_MOUSEMOVE = 0x0200
_WM_LBUTTONDOWN = 0x0201
_WM_LBUTTONUP = 0x0202
_WM_MOUSEWHEEL = 0x020A
_MK_LBUTTON = 0x0001

_ULONG_PTR = ctypes.c_uint64 if ctypes.sizeof(ctypes.c_void_p) == 8 else ctypes.c_uint32


class _MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", ctypes.c_long),
        ("dy", ctypes.c_long),
        ("mouseData", ctypes.c_ulong),
        ("dwFlags", ctypes.c_ulong),
        ("time", ctypes.c_ulong),
        ("dwExtraInfo", _ULONG_PTR),
    ]


class _KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", ctypes.c_ushort),
        ("wScan", ctypes.c_ushort),
        ("dwFlags", ctypes.c_ulong),
        ("time", ctypes.c_ulong),
        ("dwExtraInfo", _ULONG_PTR),
    ]


class _INPUT_UNION(ctypes.Union):
    _fields_ = [
        ("mi", _MOUSEINPUT),
        ("ki", _KEYBDINPUT),
    ]


class _INPUT(ctypes.Structure):
    _anonymous_ = ("u",)
    _fields_ = [
        ("type", ctypes.c_ulong),
        ("u", _INPUT_UNION),
    ]


_DLL_LOCK = threading.Lock()
_KERNEL32: Any | None = None
_ADVAPI32: Any | None = None
_USER32: Any | None = None
_DPI_LOCK = threading.Lock()
_DPI_AWARE_ENABLED: bool | None = None


def _get_kernel32() -> Any:
    global _KERNEL32
    if _KERNEL32 is None:
        with _DLL_LOCK:
            if _KERNEL32 is None:
                dll = ctypes.WinDLL("kernel32", use_last_error=True)
                dll.OpenProcess.argtypes = [ctypes.c_ulong, ctypes.c_int, ctypes.c_ulong]
                dll.OpenProcess.restype = ctypes.c_void_p
                dll.CloseHandle.argtypes = [ctypes.c_void_p]
                dll.CloseHandle.restype = ctypes.c_int
                _KERNEL32 = dll
    return _KERNEL32


def _get_advapi32() -> Any:
    global _ADVAPI32
    if _ADVAPI32 is None:
        with _DLL_LOCK:
            if _ADVAPI32 is None:
                dll = ctypes.WinDLL("advapi32", use_last_error=True)
                dll.OpenProcessToken.argtypes = [
                    ctypes.c_void_p,
                    ctypes.c_ulong,
                    ctypes.POINTER(ctypes.c_void_p),
                ]
                dll.OpenProcessToken.restype = ctypes.c_int
                dll.GetTokenInformation.argtypes = [
                    ctypes.c_void_p,
                    ctypes.c_int,
                    ctypes.c_void_p,
                    ctypes.c_ulong,
                    ctypes.POINTER(ctypes.c_ulong),
                ]
                dll.GetTokenInformation.restype = ctypes.c_int
                _ADVAPI32 = dll
    return _ADVAPI32


def _get_user32() -> Any:
    global _USER32
    if _USER32 is None:
        with _DLL_LOCK:
            if _USER32 is None:
                dll = ctypes.WinDLL("user32", use_last_error=True)
                dll.SetProcessDpiAwarenessContext.argtypes = [ctypes.c_void_p]
                dll.SetProcessDpiAwarenessContext.restype = ctypes.c_bool
                dll.PrintWindow.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint]
                dll.PrintWindow.restype = ctypes.c_int
                dll.SendInput.argtypes = [ctypes.c_uint, ctypes.POINTER(_INPUT), ctypes.c_int]
                dll.SendInput.restype = ctypes.c_uint
                dll.GetSystemMetrics.argtypes = [ctypes.c_int]
                dll.GetSystemMetrics.restype = ctypes.c_int
                _USER32 = dll
    return _USER32


def get_dpi_aware_state() -> bool:
    """Return the cached DPI awareness state without re-invoking Win32 initialization."""
    return bool(_DPI_AWARE_ENABLED)


def enable_per_monitor_dpi_awareness() -> bool:
    """Declare Per-Monitor DPI Aware v2 once and cache the real Win32 result."""
    global _DPI_AWARE_ENABLED
    if _DPI_AWARE_ENABLED is not None:
        return _DPI_AWARE_ENABLED
    with _DPI_LOCK:
        if _DPI_AWARE_ENABLED is not None:
            return _DPI_AWARE_ENABLED
        if sys.platform != "win32":
            _DPI_AWARE_ENABLED = False
            return False
        try:
            user32 = _get_user32()
            _DPI_AWARE_ENABLED = bool(
                user32.SetProcessDpiAwarenessContext(
                    ctypes.c_void_p(_DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2)
                )
            )
        except (AttributeError, OSError):
            _DPI_AWARE_ENABLED = False
        return _DPI_AWARE_ENABLED


def _is_current_process_elevated() -> bool:
    if sys.platform != "win32":
        return False
    try:
        shell32 = ctypes.windll.shell32
        return bool(shell32.IsUserAnAdmin())
    except (AttributeError, OSError):
        return False


def _is_window_process_elevated(hwnd: int) -> bool:
    if sys.platform != "win32" or hwnd == 0:
        return False
    import win32process

    kernel32 = _get_kernel32()
    advapi32 = _get_advapi32()
    _, pid = win32process.GetWindowThreadProcessId(hwnd)
    if pid <= 0:
        return False

    ctypes.set_last_error(0)
    hproc = kernel32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not hproc:
        return ctypes.get_last_error() == _ERROR_ACCESS_DENIED

    htoken = ctypes.c_void_p()
    try:
        ctypes.set_last_error(0)
        if not advapi32.OpenProcessToken(hproc, _TOKEN_QUERY, ctypes.byref(htoken)):
            return ctypes.get_last_error() == _ERROR_ACCESS_DENIED
        elevation = ctypes.c_ulong(0)
        returned = ctypes.c_ulong(0)
        ok = advapi32.GetTokenInformation(
            htoken,
            _TOKEN_ELEVATION,
            ctypes.byref(elevation),
            ctypes.sizeof(elevation),
            ctypes.byref(returned),
        )
        if not ok:
            return False
        return bool(elevation.value)
    finally:
        if htoken.value:
            kernel32.CloseHandle(htoken)
        kernel32.CloseHandle(hproc)


def check_process_elevation(
    hwnd: int,
    *,
    current_elevated_fn: Callable[[], bool] | None = None,
    target_elevated_fn: Callable[[int], bool] | None = None,
) -> bool:
    """Return True if target window's process is elevated while this process is not."""
    is_current_elevated = (current_elevated_fn or _is_current_process_elevated)()
    is_target_elevated = (target_elevated_fn or _is_window_process_elevated)(hwnd)
    return bool(is_target_elevated and not is_current_elevated)


def generate_bezier_path(
    start: Point,
    end: Point,
    steps: int = 12,
    rng: random.Random | None = None,
) -> list[Point]:
    """Generate integer points along a quadratic Bezier curve with ease-in-out sampling."""
    count = max(1, steps)
    if count == 1:
        return [start, end]

    gen = rng or random.Random()
    dx = end.x - start.x
    dy = end.y - start.y
    dist = math.hypot(dx, dy)
    mid_x = (start.x + end.x) / 2.0
    mid_y = (start.y + end.y) / 2.0

    if dist > 0.0:
        nx = -dy / dist
        ny = dx / dist
        offset = gen.uniform(-0.18, 0.18) * dist
        ctrl_x = mid_x + nx * offset
        ctrl_y = mid_y + ny * offset
    else:
        ctrl_x = mid_x
        ctrl_y = mid_y

    points: list[Point] = []
    for i in range(count + 1):
        if i == 0:
            points.append(start)
            continue
        if i == count:
            points.append(end)
            continue
        t = i / count
        u = t * t * (3.0 - 2.0 * t)
        inv = 1.0 - u
        x = inv * inv * start.x + 2.0 * inv * u * ctrl_x + u * u * end.x
        y = inv * inv * start.y + 2.0 * inv * u * ctrl_y + u * u * end.y
        points.append(Point(x=round(x), y=round(y)))
    return points


def apply_truncated_jitter(
    pt: Point,
    jitter_px: int,
    bounds: tuple[int, int] = (CANONICAL_WIDTH, CANONICAL_HEIGHT),
    rng: random.Random | None = None,
) -> Point:
    """Apply bounded Gaussian jitter clamped to ``[-jitter_px, jitter_px]`` and ``bounds``."""
    width, height = bounds
    max_x = max(0, width - 1)
    max_y = max(0, height - 1)
    if jitter_px <= 0:
        return Point(x=max(0, min(max_x, pt.x)), y=max(0, min(max_y, pt.y)))

    gen = rng or random.Random()
    sigma = jitter_px / 2.0
    dx = round(max(-jitter_px, min(jitter_px, gen.gauss(0.0, sigma))))
    dy = round(max(-jitter_px, min(jitter_px, gen.gauss(0.0, sigma))))
    return Point(
        x=max(0, min(max_x, pt.x + dx)),
        y=max(0, min(max_y, pt.y + dy)),
    )


def _find_window_by_title(title_pattern: str) -> tuple[int, str]:
    import win32gui

    matches: list[tuple[int, str]] = []
    try:
        pattern = re.compile(title_pattern, re.IGNORECASE)
    except re.error:
        pattern = re.compile(re.escape(title_pattern), re.IGNORECASE)

    def _enum_cb(hwnd: int, _ctx: Any) -> bool:
        if not win32gui.IsWindowVisible(hwnd):
            return True
        title = str(win32gui.GetWindowText(hwnd))
        if title and pattern.search(title):
            matches.append((hwnd, title))
        return True

    win32gui.EnumWindows(_enum_cb, None)
    if not matches:
        raise RuntimeError(f"No visible window matching title pattern {title_pattern!r}.")
    return matches[0]


def _get_client_geometry(hwnd: int) -> tuple[int, int, int, int, int, int]:
    import win32gui

    wx1, wy1, wx2, wy2 = win32gui.GetWindowRect(hwnd)
    _, _, cw, ch = win32gui.GetClientRect(hwnd)
    sx, sy = win32gui.ClientToScreen(hwnd, (0, 0))
    return sx - wx1, sy - wy1, cw, ch, wx2 - wx1, wy2 - wy1


class PrintWindowCapture:
    """Captures client-area frames using PrintWindow(PW_RENDERFULLCONTENT)."""

    def __init__(
        self,
        title_pattern: str = "少女前线2",
        hwnd: int | None = None,
        *,
        dpi_aware: bool | None = None,
    ) -> None:
        self.title_pattern = title_pattern
        self._hwnd = hwnd
        self._dpi_aware = dpi_aware

    def _resolve_hwnd(self) -> tuple[int, str]:
        import win32gui

        if self._hwnd is not None:
            if win32gui.IsWindow(self._hwnd):
                return self._hwnd, str(win32gui.GetWindowText(self._hwnd))
            self._hwnd = None
        hwnd, title = _find_window_by_title(self.title_pattern)
        self._hwnd = hwnd
        return hwnd, title

    def grab(self) -> np.ndarray:
        """Capture the window via PrintWindow and crop strictly to client-area bounds."""
        import pywintypes
        import win32gui
        import win32ui

        hwnd, _ = self._resolve_hwnd()
        ox, oy, cw, ch, win_w, win_h = _get_client_geometry(hwnd)
        if cw <= 0 or ch <= 0 or win_w <= 0 or win_h <= 0:
            raise CaptureBlackFrameError(
                f"Window client area is empty ({cw}x{ch}, window {win_w}x{win_h})."
            )
        if ox < 0 or oy < 0 or ox + cw > win_w or oy + ch > win_h:
            raise CaptureBlackFrameError(
                f"Client rect offset ({ox},{oy} {cw}x{ch}) exceeds window bounds ({win_w}x{win_h})."
            )

        hwnd_dc: int | None = None
        mfc_dc: Any = None
        save_dc: Any = None
        bitmap: Any = None
        old_bmp: Any = None
        try:
            hwnd_dc = win32gui.GetWindowDC(hwnd)
            mfc_dc = win32ui.CreateDCFromHandle(hwnd_dc)
            save_dc = mfc_dc.CreateCompatibleDC()
            bitmap = win32ui.CreateBitmap()
            bitmap.CreateCompatibleBitmap(mfc_dc, win_w, win_h)
            old_bmp = save_dc.SelectObject(bitmap)
            user32 = _get_user32()
            ok = int(user32.PrintWindow(hwnd, save_dc.GetSafeHdc(), _PW_RENDERFULLCONTENT))
            if ok == 0:
                raise CaptureBlackFrameError(f"PrintWindow failed for hwnd={hwnd}.")
            raw_bits = bitmap.GetBitmapBits(True)
            bgra = np.frombuffer(raw_bits, dtype=np.uint8).reshape((win_h, win_w, 4))
            crop = bgra[oy : oy + ch, ox : ox + cw, :3].copy()
            return crop
        finally:
            if old_bmp is not None and save_dc is not None:
                try:
                    save_dc.SelectObject(old_bmp)
                except (pywintypes.error, win32ui.error, OSError):
                    pass
            if save_dc is not None:
                try:
                    save_dc.DeleteDC()
                except (pywintypes.error, win32ui.error, OSError):
                    pass
            if bitmap is not None:
                try:
                    handle = bitmap.GetHandle()
                    if handle:
                        win32gui.DeleteObject(handle)
                except (pywintypes.error, win32ui.error, OSError):
                    pass
            if hwnd_dc is not None:
                try:
                    win32gui.ReleaseDC(hwnd, hwnd_dc)
                except (pywintypes.error, OSError):
                    pass

    def get_window_info(self) -> WindowInfo:
        """Return metadata including client dimensions and elevation mismatch state."""
        hwnd, title = self._resolve_hwnd()
        _, _, cw, ch, _, _ = _get_client_geometry(hwnd)
        return WindowInfo(
            hwnd=hwnd,
            title=title,
            client_width=cw,
            client_height=ch,
            dpi_aware=get_dpi_aware_state() if self._dpi_aware is None else self._dpi_aware,
            elevated_mismatch=check_process_elevation(hwnd),
            backend="print_window",
        )


class BitBltCapture:
    """Foreground client-area capture fallback using GDI BitBlt."""

    def __init__(
        self,
        title_pattern: str = "少女前线2",
        hwnd: int | None = None,
        *,
        dpi_aware: bool | None = None,
    ) -> None:
        self.title_pattern = title_pattern
        self._hwnd = hwnd
        self._dpi_aware = dpi_aware

    def _resolve_hwnd(self) -> tuple[int, str]:
        import win32gui

        if self._hwnd is not None:
            if win32gui.IsWindow(self._hwnd):
                return self._hwnd, str(win32gui.GetWindowText(self._hwnd))
            self._hwnd = None
        hwnd, title = _find_window_by_title(self.title_pattern)
        self._hwnd = hwnd
        return hwnd, title

    def grab(self) -> np.ndarray:
        """Capture the foreground client area directly via BitBlt."""
        import pywintypes
        import win32con
        import win32gui
        import win32ui

        hwnd, _ = self._resolve_hwnd()
        _, _, cw, ch, _, _ = _get_client_geometry(hwnd)
        if cw <= 0 or ch <= 0:
            raise CaptureBlackFrameError(f"Window client area is empty ({cw}x{ch}).")

        hwnd_dc: int | None = None
        mfc_dc: Any = None
        save_dc: Any = None
        bitmap: Any = None
        old_bmp: Any = None
        try:
            hwnd_dc = win32gui.GetDC(hwnd)
            mfc_dc = win32ui.CreateDCFromHandle(hwnd_dc)
            save_dc = mfc_dc.CreateCompatibleDC()
            bitmap = win32ui.CreateBitmap()
            bitmap.CreateCompatibleBitmap(mfc_dc, cw, ch)
            old_bmp = save_dc.SelectObject(bitmap)
            save_dc.BitBlt((0, 0), (cw, ch), mfc_dc, (0, 0), win32con.SRCCOPY)
            raw_bits = bitmap.GetBitmapBits(True)
            bgra = np.frombuffer(raw_bits, dtype=np.uint8).reshape((ch, cw, 4))
            return bgra[:, :, :3].copy()
        finally:
            if old_bmp is not None and save_dc is not None:
                try:
                    save_dc.SelectObject(old_bmp)
                except (pywintypes.error, win32ui.error, OSError):
                    pass
            if save_dc is not None:
                try:
                    save_dc.DeleteDC()
                except (pywintypes.error, win32ui.error, OSError):
                    pass
            if bitmap is not None:
                try:
                    handle = bitmap.GetHandle()
                    if handle:
                        win32gui.DeleteObject(handle)
                except (pywintypes.error, win32ui.error, OSError):
                    pass
            if hwnd_dc is not None:
                try:
                    win32gui.ReleaseDC(hwnd, hwnd_dc)
                except (pywintypes.error, OSError):
                    pass

    def get_window_info(self) -> WindowInfo:
        """Return metadata including client dimensions and elevation mismatch state."""
        hwnd, title = self._resolve_hwnd()
        _, _, cw, ch, _, _ = _get_client_geometry(hwnd)
        return WindowInfo(
            hwnd=hwnd,
            title=title,
            client_width=cw,
            client_height=ch,
            dpi_aware=get_dpi_aware_state() if self._dpi_aware is None else self._dpi_aware,
            elevated_mismatch=check_process_elevation(hwnd),
            backend="bitblt",
        )


def _client_to_virtual_desktop(hwnd: int, x: int, y: int) -> tuple[int, int]:
    import win32gui

    user32 = _get_user32()
    sx, sy = win32gui.ClientToScreen(hwnd, (x, y)) if hwnd else (x, y)
    vx = int(user32.GetSystemMetrics(_SM_XVIRTUALSCREEN))
    vy = int(user32.GetSystemMetrics(_SM_YVIRTUALSCREEN))
    vw = max(1, int(user32.GetSystemMetrics(_SM_CXVIRTUALSCREEN)) - 1)
    vh = max(1, int(user32.GetSystemMetrics(_SM_CYVIRTUALSCREEN)) - 1)
    norm_x = round((sx - vx) * 65535 / vw)
    norm_y = round((sy - vy) * 65535 / vh)
    return max(0, min(65535, norm_x)), max(0, min(65535, norm_y))


def _default_send_input(event: dict[str, Any]) -> None:
    if sys.platform != "win32":
        raise RuntimeError("SendInput is only supported on Windows.")
    user32 = _get_user32()
    kind = str(event["kind"])
    hwnd = int(event.get("hwnd", 0))

    inp = _INPUT()
    if kind in ("move", "mouse_down", "mouse_up", "scroll"):
        inp.type = _INPUT_MOUSE
        nx, ny = _client_to_virtual_desktop(hwnd, int(event["x"]), int(event["y"]))
        flags = _MOUSEEVENTF_ABSOLUTE | _MOUSEEVENTF_VIRTUALDESK | _MOUSEEVENTF_MOVE
        mouse_data = 0
        if kind == "mouse_down":
            flags |= _MOUSEEVENTF_LEFTDOWN
        elif kind == "mouse_up":
            flags |= _MOUSEEVENTF_LEFTUP
        elif kind == "scroll":
            flags |= _MOUSEEVENTF_WHEEL
            mouse_data = int(event["delta"]) & 0xFFFFFFFF
        inp.mi = _MOUSEINPUT(
            dx=nx,
            dy=ny,
            mouseData=mouse_data,
            dwFlags=flags,
            time=0,
            dwExtraInfo=0,
        )
    elif kind in ("key_down", "key_up"):
        inp.type = _INPUT_KEYBOARD
        inp.ki = _KEYBDINPUT(
            wVk=int(event["vk_code"]),
            wScan=0,
            dwFlags=0 if kind == "key_down" else _KEYEVENTF_KEYUP,
            time=0,
            dwExtraInfo=0,
        )
    else:
        raise ValueError(f"Unsupported input event kind: {kind!r}")

    ctypes.set_last_error(0)
    inserted = int(user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(_INPUT)))
    if inserted != 1:
        err = ctypes.get_last_error()
        if err == _ERROR_ACCESS_DENIED:
            raise ElevationMismatchError(
                f"SendInput rejected with ERROR_ACCESS_DENIED (hwnd={hwnd})."
            )
        raise RuntimeError(f"SendInput failed (inserted={inserted}, win32_error={err}).")


def _default_client_to_screen(hwnd: int, x: int, y: int) -> tuple[int, int]:
    import win32gui

    sx, sy = win32gui.ClientToScreen(hwnd, (x, y))
    return int(sx), int(sy)


def _default_post_message(hwnd: int, msg: int, wparam: int, lparam: int) -> None:
    import win32gui

    win32gui.PostMessage(hwnd, msg, wparam, lparam)


def _pack_lparam(x: int, y: int) -> int:
    return ((y & 0xFFFF) << 16) | (x & 0xFFFF)


def _emit_input_event(
    event_bus: EventBus | None,
    action: str,
    *,
    dry_run: bool,
    payload: dict[str, Any],
) -> None:
    if event_bus is None:
        return
    event_bus.publish(
        EngineEvent(
            timestamp=datetime.now(UTC),
            level="INFO",
            category="input",
            message=f"{'dry_run ' if dry_run else ''}{action}",
            payload={"action": action, "dry_run": dry_run, **payload},
        )
    )


def _default_is_iconic(hwnd: int) -> bool:
    if sys.platform != "win32" or hwnd == 0:
        return False
    import win32gui

    return bool(win32gui.IsIconic(hwnd))


def _default_get_foreground_hwnd() -> int:
    if sys.platform != "win32":
        return 0
    import win32gui

    return int(win32gui.GetForegroundWindow())


def _default_set_foreground_window(hwnd: int) -> None:
    if sys.platform != "win32" or hwnd == 0:
        return
    import win32gui

    win32gui.SetForegroundWindow(hwnd)


class ForegroundHumanizedInput:
    """Humanized foreground input driver with Bezier paths, jitter, and safety guards."""

    def __init__(
        self,
        hwnd: int = 0,
        *,
        mapper: CoordinateMapper | None = None,
        emergency_stop: GlobalEmergencyStop | None = None,
        event_bus: EventBus | None = None,
        dry_run: bool = False,
        send_fn: Callable[[dict[str, Any]], None] | None = None,
        elevation_check_fn: Callable[[int], bool] | None = None,
        is_iconic_fn: Callable[[int], bool] | None = None,
        foreground_hwnd_fn: Callable[[], int] | None = None,
        focus_window_fn: Callable[[int], Any] | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
        rng: random.Random | None = None,
    ) -> None:
        self.hwnd = hwnd
        self._mapper = mapper or CoordinateMapper(CANONICAL_WIDTH, CANONICAL_HEIGHT)
        self._emergency_stop = emergency_stop or GlobalEmergencyStop()
        self._event_bus = event_bus
        self.dry_run = dry_run
        self._send_fn = send_fn or _default_send_input
        self._elevation_check_fn = elevation_check_fn or check_process_elevation
        self._is_iconic_fn = is_iconic_fn or _default_is_iconic
        self._foreground_hwnd_fn = foreground_hwnd_fn or _default_get_foreground_hwnd
        self._focus_window_fn = focus_window_fn or _default_set_foreground_window
        self._sleep_fn = sleep_fn
        self._rng = rng or random.Random()
        self._last_pos = Point(x=CANONICAL_WIDTH // 2, y=CANONICAL_HEIGHT // 2)

    def _guard(self) -> None:
        self._emergency_stop.check_or_raise()
        if not self.dry_run and self.hwnd == 0:
            raise ExiliumError("Target game window not bound (hwnd=0); launch game first.")
        if self._elevation_check_fn(self.hwnd):
            raise ElevationMismatchError(
                f"Target window hwnd={self.hwnd} runs elevated while ExiliumPilot does not."
            )
        if not self.dry_run:
            if self._is_iconic_fn(self.hwnd):
                raise ExiliumError(
                    "Target game window is minimized; restore it before running "
                    "foreground automation."
                )
            if self._foreground_hwnd_fn() != self.hwnd:
                self._focus_window_fn(self.hwnd)
                self._sleep_fn(0.08)

    def _send(self, event: dict[str, Any]) -> None:
        if not self.dry_run:
            self._send_fn(event)

    def _move_bezier(
        self,
        start: Point,
        end: Point,
        *,
        steps: int,
        step_delay_sec: float,
        on_move: Callable[[Point], None] | None = None,
    ) -> None:
        path = generate_bezier_path(start, end, steps=steps, rng=self._rng)
        for idx, waypoint in enumerate(path):
            self._emergency_stop.check_or_raise()
            client_pt = self._mapper.to_client(waypoint)
            self._send({"kind": "move", "x": client_pt.x, "y": client_pt.y, "hwnd": self.hwnd})
            if on_move is not None:
                on_move(client_pt)
            if not self.dry_run and idx < len(path) - 1 and step_delay_sec > 0.0:
                self._sleep_fn(step_delay_sec)
        self._last_pos = end

    def click(self, pt: Point, *, jitter_px: int = 4) -> None:
        """Move along a Bezier curve to ``pt`` (with jitter) and perform a humanized click."""
        self._guard()
        target = apply_truncated_jitter(
            pt, jitter_px, (CANONICAL_WIDTH, CANONICAL_HEIGHT), self._rng
        )
        press_ms = self._rng.randint(45, 110)
        _emit_input_event(
            self._event_bus,
            "click",
            dry_run=self.dry_run,
            payload={"point": target.model_dump(), "press_ms": press_ms},
        )
        self._move_bezier(self._last_pos, target, steps=12, step_delay_sec=0.004)
        client_pt = self._mapper.to_client(target)
        button_down = False
        try:
            self._emergency_stop.check_or_raise()
            if not self.dry_run:
                self._send(
                    {"kind": "mouse_down", "x": client_pt.x, "y": client_pt.y, "hwnd": self.hwnd}
                )
                button_down = True
                self._sleep_fn(press_ms / 1000.0)
            self._emergency_stop.check_or_raise()
        finally:
            if button_down:
                self._send(
                    {"kind": "mouse_up", "x": client_pt.x, "y": client_pt.y, "hwnd": self.hwnd}
                )

    def long_press(self, pt: Point, duration_ms: int) -> None:
        """Move to ``pt`` and hold primary button for ``duration_ms``."""
        self._guard()
        target = apply_truncated_jitter(pt, 0, (CANONICAL_WIDTH, CANONICAL_HEIGHT), self._rng)
        _emit_input_event(
            self._event_bus,
            "long_press",
            dry_run=self.dry_run,
            payload={"point": target.model_dump(), "duration_ms": duration_ms},
        )
        self._move_bezier(self._last_pos, target, steps=12, step_delay_sec=0.004)
        client_pt = self._mapper.to_client(target)
        button_down = False
        try:
            self._emergency_stop.check_or_raise()
            if not self.dry_run:
                self._send(
                    {"kind": "mouse_down", "x": client_pt.x, "y": client_pt.y, "hwnd": self.hwnd}
                )
                button_down = True
                remaining = max(0.0, duration_ms / 1000.0)
                while remaining > 0.0:
                    self._emergency_stop.check_or_raise()
                    chunk = min(0.025, remaining)
                    self._sleep_fn(chunk)
                    remaining -= chunk
            self._emergency_stop.check_or_raise()
        finally:
            if button_down:
                self._send(
                    {"kind": "mouse_up", "x": client_pt.x, "y": client_pt.y, "hwnd": self.hwnd}
                )

    def drag(self, start: Point, end: Point, duration_ms: int = 450) -> None:
        """Drag smoothly along a Bezier trajectory from ``start`` to ``end``."""
        self._guard()
        _emit_input_event(
            self._event_bus,
            "drag",
            dry_run=self.dry_run,
            payload={
                "start": start.model_dump(),
                "end": end.model_dump(),
                "duration_ms": duration_ms,
            },
        )
        self._move_bezier(self._last_pos, start, steps=8, step_delay_sec=0.003)
        start_client = self._mapper.to_client(start)
        last_client_pt = start_client
        button_down = False

        def _track_last_pt(client_pt: Point) -> None:
            nonlocal last_client_pt
            last_client_pt = client_pt

        try:
            self._emergency_stop.check_or_raise()
            if not self.dry_run:
                self._send(
                    {
                        "kind": "mouse_down",
                        "x": start_client.x,
                        "y": start_client.y,
                        "hwnd": self.hwnd,
                    }
                )
                button_down = True
            steps = 12
            delay_sec = max(0.0, duration_ms / 1000.0) / steps
            self._move_bezier(
                start,
                end,
                steps=steps,
                step_delay_sec=delay_sec,
                on_move=_track_last_pt,
            )
            self._emergency_stop.check_or_raise()
        finally:
            if button_down:
                self._send(
                    {
                        "kind": "mouse_up",
                        "x": last_client_pt.x,
                        "y": last_client_pt.y,
                        "hwnd": self.hwnd,
                    }
                )

    def scroll(self, pt: Point, delta: int) -> None:
        """Move to ``pt`` and emit a mouse wheel event."""
        self._guard()
        _emit_input_event(
            self._event_bus,
            "scroll",
            dry_run=self.dry_run,
            payload={"point": pt.model_dump(), "delta": delta},
        )
        self._move_bezier(self._last_pos, pt, steps=6, step_delay_sec=0.003)
        self._emergency_stop.check_or_raise()
        client_pt = self._mapper.to_client(pt)
        self._send(
            {
                "kind": "scroll",
                "x": client_pt.x,
                "y": client_pt.y,
                "delta": delta,
                "hwnd": self.hwnd,
            }
        )

    def press_key(self, vk_code: int) -> None:
        """Tap a virtual key with humanized hold duration."""
        self._guard()
        press_ms = self._rng.randint(45, 110)
        _emit_input_event(
            self._event_bus,
            "press_key",
            dry_run=self.dry_run,
            payload={"vk_code": vk_code, "press_ms": press_ms},
        )
        key_down = False
        try:
            self._emergency_stop.check_or_raise()
            if not self.dry_run:
                self._send({"kind": "key_down", "vk_code": vk_code, "hwnd": self.hwnd})
                key_down = True
                self._sleep_fn(press_ms / 1000.0)
            self._emergency_stop.check_or_raise()
        finally:
            if key_down:
                self._send({"kind": "key_up", "vk_code": vk_code, "hwnd": self.hwnd})


class PostMessageInput:
    """Experimental background window-message input driver (WM_MOUSE*/WM_KEY*)."""

    def __init__(
        self,
        hwnd: int,
        *,
        mapper: CoordinateMapper | None = None,
        emergency_stop: GlobalEmergencyStop | None = None,
        event_bus: EventBus | None = None,
        dry_run: bool = False,
        post_fn: Callable[[int, int, int, int], None] | None = None,
        elevation_check_fn: Callable[[int], bool] | None = None,
        client_to_screen_fn: Callable[[int, int, int], tuple[int, int]] | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
        rng: random.Random | None = None,
    ) -> None:
        self.hwnd = hwnd
        self._mapper = mapper or CoordinateMapper(CANONICAL_WIDTH, CANONICAL_HEIGHT)
        self._emergency_stop = emergency_stop or GlobalEmergencyStop()
        self._event_bus = event_bus
        self.dry_run = dry_run
        self._post_fn = post_fn or _default_post_message
        self._elevation_check_fn = elevation_check_fn or check_process_elevation
        self._client_to_screen_fn = client_to_screen_fn or _default_client_to_screen
        self._sleep_fn = sleep_fn
        self._rng = rng or random.Random()

    def _guard(self) -> None:
        self._emergency_stop.check_or_raise()
        if not self.dry_run and self.hwnd == 0:
            raise ExiliumError("Target game window not bound (hwnd=0); launch game first.")
        if self._elevation_check_fn(self.hwnd):
            raise ElevationMismatchError(
                f"Target window hwnd={self.hwnd} runs elevated while ExiliumPilot does not."
            )

    def _post(self, msg: int, wparam: int, lparam: int) -> None:
        if not self.dry_run:
            self._post_fn(self.hwnd, msg, wparam, lparam)

    def click(self, pt: Point, *, jitter_px: int = 4) -> None:
        """Post mouse move, down, and up messages at ``pt`` (with optional jitter)."""
        self._guard()
        target = apply_truncated_jitter(
            pt, jitter_px, (CANONICAL_WIDTH, CANONICAL_HEIGHT), self._rng
        )
        press_ms = self._rng.randint(45, 110)
        _emit_input_event(
            self._event_bus,
            "click",
            dry_run=self.dry_run,
            payload={"point": target.model_dump(), "press_ms": press_ms, "driver": "post_message"},
        )
        cp = self._mapper.to_client(target)
        lp = _pack_lparam(cp.x, cp.y)
        self._post(_WM_MOUSEMOVE, 0, lp)
        button_down = False
        try:
            self._emergency_stop.check_or_raise()
            if not self.dry_run:
                self._post(_WM_LBUTTONDOWN, _MK_LBUTTON, lp)
                button_down = True
                self._sleep_fn(press_ms / 1000.0)
            self._emergency_stop.check_or_raise()
        finally:
            if button_down:
                self._post(_WM_LBUTTONUP, 0, lp)

    def long_press(self, pt: Point, duration_ms: int) -> None:
        """Post a held left button click at ``pt`` for ``duration_ms``."""
        self._guard()
        _emit_input_event(
            self._event_bus,
            "long_press",
            dry_run=self.dry_run,
            payload={
                "point": pt.model_dump(),
                "duration_ms": duration_ms,
                "driver": "post_message",
            },
        )
        cp = self._mapper.to_client(pt)
        lp = _pack_lparam(cp.x, cp.y)
        self._post(_WM_MOUSEMOVE, 0, lp)
        button_down = False
        try:
            self._emergency_stop.check_or_raise()
            if not self.dry_run:
                self._post(_WM_LBUTTONDOWN, _MK_LBUTTON, lp)
                button_down = True
                remaining = max(0.0, duration_ms / 1000.0)
                while remaining > 0.0:
                    self._emergency_stop.check_or_raise()
                    chunk = min(0.025, remaining)
                    self._sleep_fn(chunk)
                    remaining -= chunk
            self._emergency_stop.check_or_raise()
        finally:
            if button_down:
                self._post(_WM_LBUTTONUP, 0, lp)

    def drag(self, start: Point, end: Point, duration_ms: int = 450) -> None:
        """Post drag messages along a Bezier trajectory from ``start`` to ``end``."""
        self._guard()
        _emit_input_event(
            self._event_bus,
            "drag",
            dry_run=self.dry_run,
            payload={
                "start": start.model_dump(),
                "end": end.model_dump(),
                "duration_ms": duration_ms,
                "driver": "post_message",
            },
        )
        sp = self._mapper.to_client(start)
        last_client_pt = sp
        self._post(_WM_MOUSEMOVE, 0, _pack_lparam(sp.x, sp.y))
        button_down = False
        try:
            self._emergency_stop.check_or_raise()
            if not self.dry_run:
                self._post(_WM_LBUTTONDOWN, _MK_LBUTTON, _pack_lparam(sp.x, sp.y))
                button_down = True
            path = generate_bezier_path(start, end, steps=12, rng=self._rng)
            delay_sec = max(0.0, duration_ms / 1000.0) / max(len(path) - 1, 1)
            for idx, wp in enumerate(path):
                self._emergency_stop.check_or_raise()
                cp = self._mapper.to_client(wp)
                self._post(_WM_MOUSEMOVE, _MK_LBUTTON, _pack_lparam(cp.x, cp.y))
                last_client_pt = cp
                if not self.dry_run and idx < len(path) - 1 and delay_sec > 0.0:
                    self._sleep_fn(delay_sec)
            self._emergency_stop.check_or_raise()
        finally:
            if button_down:
                self._post(_WM_LBUTTONUP, 0, _pack_lparam(last_client_pt.x, last_client_pt.y))

    def scroll(self, pt: Point, delta: int) -> None:
        """Post a WM_MOUSEWHEEL message at ``pt`` using screen coordinates in ``lParam``."""
        self._guard()
        _emit_input_event(
            self._event_bus,
            "scroll",
            dry_run=self.dry_run,
            payload={"point": pt.model_dump(), "delta": delta, "driver": "post_message"},
        )
        if not self.dry_run:
            cp = self._mapper.to_client(pt)
            sx, sy = self._client_to_screen_fn(self.hwnd, cp.x, cp.y)
            self._post(_WM_MOUSEWHEEL, (delta & 0xFFFF) << 16, _pack_lparam(sx, sy))

    def press_key(self, vk_code: int) -> None:
        """Post WM_KEYDOWN / WM_KEYUP for ``vk_code``."""
        self._guard()
        press_ms = self._rng.randint(45, 110)
        _emit_input_event(
            self._event_bus,
            "press_key",
            dry_run=self.dry_run,
            payload={"vk_code": vk_code, "press_ms": press_ms, "driver": "post_message"},
        )
        key_down = False
        try:
            self._emergency_stop.check_or_raise()
            if not self.dry_run:
                self._post(_WM_KEYDOWN, vk_code, 0)
                key_down = True
                self._sleep_fn(press_ms / 1000.0)
            self._emergency_stop.check_or_raise()
        finally:
            if key_down:
                self._post(_WM_KEYUP, vk_code, 0)


class Win32Controller(Controller):
    """Concrete Controller composing a Win32 capture backend, input driver, and safety guards."""

    def __init__(
        self,
        capture: CaptureBackend,
        input_driver: InputDriver,
        mapper: CoordinateMapper,
        emergency_stop: GlobalEmergencyStop | None = None,
        event_bus: EventBus | None = None,
        *,
        dry_run: bool | None = None,
    ) -> None:
        if dry_run is not None and input_driver.dry_run != dry_run:
            raise ValueError(
                f"Win32Controller dry_run ({dry_run}) does not match "
                f"input_driver.dry_run ({input_driver.dry_run})."
            )
        enable_per_monitor_dpi_awareness()
        self._capture = capture
        self._input_driver = input_driver
        self._mapper = mapper
        self._emergency_stop = emergency_stop or GlobalEmergencyStop()
        self._event_bus = event_bus
        self._dry_run = input_driver.dry_run

    def _refresh_window_binding(self) -> None:
        try:
            win_info = self._capture.get_window_info()
        except (ExiliumError, RuntimeError, OSError):
            return
        if win_info.hwnd <= 0 or win_info.client_width <= 0 or win_info.client_height <= 0:
            return
        current_hwnd = (
            self._input_driver.hwnd
            if isinstance(self._input_driver, ForegroundHumanizedInput | PostMessageInput)
            else win_info.hwnd
        )
        dims_changed = (
            self._mapper.client_width != win_info.client_width
            or self._mapper.client_height != win_info.client_height
        )
        if current_hwnd != win_info.hwnd or dims_changed:
            if dims_changed:
                self._mapper = CoordinateMapper(
                    win_info.client_width,
                    win_info.client_height,
                    aspect_mode=self._mapper.aspect_mode,
                )
            if isinstance(self._input_driver, ForegroundHumanizedInput | PostMessageInput):
                self._input_driver.hwnd = win_info.hwnd
                self._input_driver._mapper = self._mapper

    @property
    def is_dry_run(self) -> bool:
        return bool(self._input_driver.dry_run)

    def set_dry_run(self, dry_run: bool) -> None:
        self._input_driver.dry_run = dry_run
        self._dry_run = dry_run

    def capture(self) -> np.ndarray:
        self._emergency_stop.check_or_raise()
        self._refresh_window_binding()
        if self._mapper.aspect_mode == "strict_16_9":
            self._mapper.validate_aspect_ratio()
        raw = self._capture.grab()
        return self._mapper.normalize_frame(raw)

    def click(self, pt: Point, *, jitter_px: int = 4) -> None:
        self._emergency_stop.check_or_raise()
        self._refresh_window_binding()
        self._input_driver.click(pt, jitter_px=jitter_px)

    def long_press(self, pt: Point, duration_ms: int) -> None:
        self._emergency_stop.check_or_raise()
        self._refresh_window_binding()
        self._input_driver.long_press(pt, duration_ms)

    def drag(self, start: Point, end: Point, duration_ms: int = 450) -> None:
        self._emergency_stop.check_or_raise()
        self._refresh_window_binding()
        self._input_driver.drag(start, end, duration_ms=duration_ms)

    def scroll(self, pt: Point, delta: int) -> None:
        self._emergency_stop.check_or_raise()
        self._refresh_window_binding()
        self._input_driver.scroll(pt, delta)

    def press_key(self, vk_code: int) -> None:
        self._emergency_stop.check_or_raise()
        self._refresh_window_binding()
        self._input_driver.press_key(vk_code)

    def get_window_info(self) -> WindowInfo:
        info = self._capture.get_window_info()
        if info.client_width > 0 and info.client_height > 0:
            if (
                self._mapper.client_width != info.client_width
                or self._mapper.client_height != info.client_height
            ):
                self._mapper = CoordinateMapper(
                    info.client_width,
                    info.client_height,
                    aspect_mode=self._mapper.aspect_mode,
                )
            return info.model_copy(
                update={
                    "effective_viewport": self._mapper.effective_viewport,
                    "scale_factor": self._mapper.scale_factor,
                    "resolution_mode": self._mapper.resolution_mode,
                }
            )
        return info

    def close(self) -> None:
        self._emergency_stop.stop()
