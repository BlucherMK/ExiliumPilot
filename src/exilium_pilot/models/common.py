"""Common types, geometry primitives, enums, and exception hierarchy."""

from __future__ import annotations

from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

ServerRegion = Literal["cn", "global"]


class Point(BaseModel):
    """Immutable 2D pixel coordinate in canonical 1920x1080 space."""

    model_config = ConfigDict(frozen=True)

    x: int
    y: int


class Rect(BaseModel):
    """Immutable axis-aligned rectangle using top-left origin and positive size."""

    model_config = ConfigDict(frozen=True)

    x: int
    y: int
    w: int = Field(gt=0)
    h: int = Field(gt=0)

    @property
    def x2(self) -> int:
        return self.x + self.w

    @property
    def y2(self) -> int:
        return self.y + self.h

    @property
    def center(self) -> Point:
        return Point(x=self.x + self.w // 2, y=self.y + self.h // 2)

    def contains(self, pt: Point) -> bool:
        return self.x <= pt.x < self.x2 and self.y <= pt.y < self.y2

    def as_tuple(self) -> tuple[int, int, int, int]:
        return (self.x, self.y, self.w, self.h)


class TaskStatus(StrEnum):
    """Lifecycle status of the automation engine."""

    IDLE = "IDLE"
    RUNNING = "RUNNING"
    PAUSED_NEEDS_INTERVENTION = "PAUSED_NEEDS_INTERVENTION"
    STOPPING = "STOPPING"
    ERROR = "ERROR"


class TaskOutcome(StrEnum):
    """Terminal result of an automation task run."""

    SUCCESS = "SUCCESS"
    STAMINA_EXHAUSTED = "STAMINA_EXHAUSTED"
    EMERGENCY_STOP = "EMERGENCY_STOP"
    HARD_GUARDRAIL_COLLAPSE_PIECES = "HARD_GUARDRAIL_COLLAPSE_PIECES"
    HEALER_PAUSED = "HEALER_PAUSED"
    PARTIAL_BLOCKED = "PARTIAL_BLOCKED"
    FAILED = "FAILED"


class ExiliumError(Exception):
    """Base exception for all ExiliumPilot runtime errors."""


class AspectRatioError(ExiliumError):
    """Raised when the game client aspect ratio deviates beyond tolerance from 16:9."""


class CaptureBlackFrameError(ExiliumError):
    """Raised when screen capture returns an unusable black/empty frame."""


class ElevationMismatchError(ExiliumError):
    """Raised when process privilege level prevents interacting with the game window."""


class EmergencyStopError(ExiliumError):
    """Raised when the user triggers the emergency stop hotkey or command."""


class AssetValidationError(ExiliumError):
    """Raised when template/navigation assets fail integrity or schema checks."""
