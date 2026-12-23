"""Public exports for the pure-local vision engine."""

from exilium_pilot.vision.annotator import render_annotations
from exilium_pilot.vision.matcher import TemplateMatcher, clamp_roi
from exilium_pilot.vision.ocr import (
    LocalOcrEngine,
    fuzzy_similarity,
    normalize_numeric_ocr,
    parse_int_text,
    parse_ratio_text,
)

__all__ = [
    "LocalOcrEngine",
    "TemplateMatcher",
    "clamp_roi",
    "fuzzy_similarity",
    "normalize_numeric_ocr",
    "parse_int_text",
    "parse_ratio_text",
    "render_annotations",
]
