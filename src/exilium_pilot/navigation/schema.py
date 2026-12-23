"""Pydantic schemas and enums for declarative navigation graphs and recovery."""

from __future__ import annotations

from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, Field, model_validator

from exilium_pilot.models.common import ExiliumError, Point, Rect, ServerRegion
from exilium_pilot.models.vision import DebugAnnotation, TemplateSpec


class HardGuardrailError(ExiliumError):
    """Raised immediately when a forbidden currency/item popup is detected."""


class AnchorSpec(BaseModel):
    """Single template or OCR anchor used to recognize a page or popup."""

    kind: Literal["template", "ocr"]
    template: TemplateSpec | None = None
    ocr_text: str | None = None
    ocr_roi: Rect | None = None
    fuzzy_threshold: float = Field(default=0.75, ge=0.0, le=1.0)
    weight: float = Field(default=1.0, gt=0.0)

    @model_validator(mode="after")
    def _validate_required_fields(self) -> AnchorSpec:
        if self.kind == "template" and self.template is None:
            raise ValueError("AnchorSpec.template is required when kind == 'template'.")
        if self.kind == "ocr" and not self.ocr_text:
            raise ValueError("AnchorSpec.ocr_text is required when kind == 'ocr'.")
        return self


class AnchorGroup(BaseModel):
    """Logical group of anchors evaluated with ``all_of`` or ``any_of`` semantics."""

    mode: Literal["all_of", "any_of"] = "all_of"
    items: list[AnchorSpec] = Field(min_length=1)


class TransitionAction(BaseModel):
    """Single UI action executed to traverse a graph edge or dismiss a popup."""

    kind: Literal["click_template", "click_point", "press_key", "click_ocr"]
    template: TemplateSpec | None = None
    point: Point | None = None
    vk_code: int | None = None
    ocr_text: str | None = None
    ocr_roi: Rect | None = None

    @model_validator(mode="after")
    def _validate_required_fields(self) -> TransitionAction:
        if self.kind == "click_template" and self.template is None:
            raise ValueError("TransitionAction.template is required when kind == 'click_template'.")
        if self.kind == "click_point" and self.point is None:
            raise ValueError("TransitionAction.point is required when kind == 'click_point'.")
        if self.kind == "press_key" and self.vk_code is None:
            raise ValueError("TransitionAction.vk_code is required when kind == 'press_key'.")
        if self.kind == "click_ocr" and not self.ocr_text:
            raise ValueError("TransitionAction.ocr_text is required when kind == 'click_ocr'.")
        return self


class TransitionSpec(BaseModel):
    """Directed edge in a declarative PageGraph."""

    target: str
    action: TransitionAction
    cost: float = Field(default=1.0, gt=0.0)
    wait_ms: int = Field(default=400, ge=0)


class PageSpec(BaseModel):
    """Declarative specification for a recognizable game screen and its outgoing edges."""

    id: str = Field(min_length=1)
    display_name: str = ""
    priority: int = 0
    anchors: AnchorGroup
    transitions: list[TransitionSpec] = Field(default_factory=list)


class PopupSpec(BaseModel):
    """Declarative specification for a modal/popup and whether it is safe to dismiss."""

    id: str
    priority: int = 0
    detect: AnchorGroup
    dismiss_action: TransitionAction
    safe: bool = True


class AssetManifest(BaseModel):
    """Server-region asset pack manifest and safety keyword list."""

    server: ServerRegion
    canonical_width: int = 1920
    canonical_height: int = 1080
    ocr_lang: str = "ch"
    danger_keywords: list[str] = Field(
        default_factory=lambda: ["坍塌晶条", "购买晶条", "基原信息核"]
    )


class PageMatch(BaseModel):
    """Result of running global page detection over a canonical frame."""

    page_id: str
    confidence: float = 0.0
    annotations: list[DebugAnnotation] = Field(default_factory=list)


class RecoveryAction(StrEnum):
    """Outcome returned by ``DeterministicHealer.try_recover``."""

    DISMISSED_POPUP = "DISMISSED_POPUP"
    FALLBACK_NAV = "FALLBACK_NAV"
    HARD_GUARDRAIL_ABORT = "HARD_GUARDRAIL_ABORT"
    PAUSED_WITH_SNAPSHOT = "PAUSED_WITH_SNAPSHOT"
    NO_ACTION = "NO_ACTION"
