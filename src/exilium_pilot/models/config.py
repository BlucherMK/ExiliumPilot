"""Application, capture, input, and safety policy configuration models."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from exilium_pilot.models.common import ServerRegion


class SafetyPolicy(BaseModel):
    """Safety invariants and configurable spending/farming guardrails."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    # Immutable V1 hard locks
    forbid_collapse_pieces: Literal[True] = True
    forbid_neural_core: Literal[True] = True
    allow_stamina_refill: Literal[False] = False

    # Configurable guardrails
    min_gold_reserve: int = Field(default=50_000, ge=0)
    allow_auto_farm: bool = True
    max_farm_cycles_per_goal: int = Field(default=10, ge=1, le=50)
    stamina_floor: int = Field(default=0, ge=0)
    dry_run: bool = False


AspectMode = Literal["auto", "letterbox", "stretch", "strict_16_9"]


class CaptureConfig(BaseModel):
    """Window capture backend settings."""

    backend: Literal["print_window", "bitblt", "mock"] = "print_window"
    window_title_pattern: str = "少女前线2"
    aspect_mode: AspectMode = "auto"


class InputConfig(BaseModel):
    """Input driver settings and emergency stop hotkey."""

    driver: Literal["foreground_humanized", "post_message", "mock"] = "foreground_humanized"
    emergency_stop_vk: int = 0x79  # VK_F10
    jitter_px: int = Field(default=4, ge=0, le=20)


class AppConfig(BaseModel):
    """Root runtime configuration for ExiliumPilot."""

    server: ServerRegion = "cn"
    safety: SafetyPolicy = Field(default_factory=SafetyPolicy)
    capture: CaptureConfig = Field(default_factory=CaptureConfig)
    input: InputConfig = Field(default_factory=InputConfig)
