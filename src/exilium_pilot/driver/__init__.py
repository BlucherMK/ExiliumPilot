"""Device abstraction layer for ExiliumPilot capture, input, safety, and simulation."""

from exilium_pilot.driver.base import CaptureBackend, Controller, InputDriver, WindowInfo
from exilium_pilot.driver.coords import (
    CANONICAL_HEIGHT,
    CANONICAL_WIDTH,
    MAX_ASPECT_RATIO_DEVIATION,
    TARGET_ASPECT_RATIO,
    CoordinateMapper,
)
from exilium_pilot.driver.hotkey import GlobalEmergencyStop
from exilium_pilot.driver.mock import (
    MockScenario,
    MockState,
    MockTransition,
    RecordedAction,
    ScenarioMockController,
)
from exilium_pilot.driver.win32 import (
    BitBltCapture,
    ForegroundHumanizedInput,
    PostMessageInput,
    PrintWindowCapture,
    Win32Controller,
    apply_truncated_jitter,
    check_process_elevation,
    enable_per_monitor_dpi_awareness,
    generate_bezier_path,
)

__all__ = [
    "CANONICAL_HEIGHT",
    "CANONICAL_WIDTH",
    "MAX_ASPECT_RATIO_DEVIATION",
    "TARGET_ASPECT_RATIO",
    "BitBltCapture",
    "CaptureBackend",
    "Controller",
    "CoordinateMapper",
    "ForegroundHumanizedInput",
    "GlobalEmergencyStop",
    "InputDriver",
    "MockScenario",
    "MockState",
    "MockTransition",
    "PostMessageInput",
    "PrintWindowCapture",
    "RecordedAction",
    "ScenarioMockController",
    "Win32Controller",
    "WindowInfo",
    "apply_truncated_jitter",
    "check_process_elevation",
    "enable_per_monitor_dpi_awareness",
    "generate_bezier_path",
]
