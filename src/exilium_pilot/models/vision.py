"""Vision matching, OCR, and debug annotation models."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

from exilium_pilot.models.common import Rect


class HsvRange(BaseModel):
    """OpenCV HSV threshold bounds (H: 0..179, S/V: 0..255)."""

    h_min: int = Field(ge=0, le=179)
    h_max: int = Field(ge=0, le=179)
    s_min: int = Field(ge=0, le=255)
    s_max: int = Field(ge=0, le=255)
    v_min: int = Field(ge=0, le=255)
    v_max: int = Field(ge=0, le=255)


class TemplateSpec(BaseModel):
    """Template matching specification for a UI element."""

    name: str
    path: str
    roi: Rect | None = None
    threshold: float = Field(default=0.82, ge=0.0, le=1.0)
    hsv_range: HsvRange | None = None


class MatchResult(BaseModel):
    """Result of a single template match operation."""

    matched: bool
    score: float
    box: Rect | None = None
    hsv_passed: bool = True
    elapsed_ms: float = 0.0
    template_name: str = ""


class OcrBox(BaseModel):
    """Single OCR detection with bounding box and confidence."""

    text: str
    box: Rect
    confidence: float


class OcrResult(BaseModel):
    """Aggregated result of an OCR pass."""

    boxes: list[OcrBox]
    elapsed_ms: float = 0.0


class DebugAnnotation(BaseModel):
    """Overlay annotation recorded for vision debugging snapshots."""

    kind: Literal["template", "ocr", "click", "roi"]
    label: str
    roi: Rect | None = None
    box: Rect | None = None
    score: float | None = None
    text: str | None = None
    matched: bool = True
    elapsed_ms: float = 0.0
