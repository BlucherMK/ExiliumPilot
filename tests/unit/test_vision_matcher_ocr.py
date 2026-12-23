"""Unit tests for pure-local vision matcher, OCR parsers/engine, and annotator."""

from __future__ import annotations

from pathlib import Path

import cv2
import numpy as np
import pytest

from exilium_pilot.core.events import EventBus
from exilium_pilot.models.common import Rect
from exilium_pilot.models.vision import DebugAnnotation, HsvRange, OcrBox, TemplateSpec
from exilium_pilot.vision.annotator import render_annotations
from exilium_pilot.vision.matcher import TemplateMatcher
from exilium_pilot.vision.ocr import (
    LocalOcrEngine,
    fuzzy_similarity,
    normalize_numeric_ocr,
    parse_int_text,
    parse_ratio_text,
)
from tests.fixtures.synthetic import crop_template, draw_button, make_canvas


def _save_png(path: Path, image: np.ndarray) -> None:
    """Save an image to a potentially Unicode Windows path using cv2.imencode."""
    path.parent.mkdir(parents=True, exist_ok=True)
    ok, buf = cv2.imencode(".png", image)
    assert ok
    buf.tofile(str(path))


def test_template_matcher_finds_icon_inside_roi_and_emits_annotation(tmp_path: Path) -> None:
    frame = make_canvas()
    btn_rect = Rect(x=1400, y=820, w=200, h=70)
    draw_button(frame, btn_rect, bgr=(40, 170, 230), label="GO", label_color=(25, 25, 25))
    tpl_img = crop_template(frame, btn_rect)
    _save_png(tmp_path / "ui" / "go_btn.png", tpl_img)

    bus = EventBus()
    matcher = TemplateMatcher(tmp_path, event_bus=bus)
    search_roi = Rect(x=1200, y=700, w=600, h=300)
    spec = TemplateSpec(name="go_btn", path="ui/go_btn.png", roi=search_roi, threshold=0.9)

    result = matcher.match(frame, spec)

    assert result.matched is True
    assert result.hsv_passed is True
    assert result.score >= 0.95
    assert result.box == btn_rect
    assert result.template_name == "go_btn"
    assert result.elapsed_ms >= 0.0

    events = bus.recent(limit=10)
    assert len(events) == 1
    assert events[0].category == "vision.annotation"
    ann = DebugAnnotation.model_validate(events[0].payload["annotation"])
    assert ann.kind == "template"
    assert ann.label == "go_btn"
    assert ann.roi == search_roi
    assert ann.box == btn_rect
    assert ann.matched is True
    assert ann.score is not None and ann.score >= 0.95


def test_template_matcher_hsv_gate_rejects_grayed_out_button(tmp_path: Path) -> None:
    btn_rect = Rect(x=900, y=500, w=220, h=76)
    active_bgr = (120, 200, 240)  # warm amber: high saturation in OpenCV HSV
    gray_bgr = (190, 190, 190)  # desaturated gray with matching luminance contrast

    active_frame = make_canvas()
    draw_button(active_frame, btn_rect, bgr=active_bgr, label="START", label_color=(20, 20, 20))
    _save_png(tmp_path / "start.png", crop_template(active_frame, btn_rect))

    gray_frame = make_canvas()
    draw_button(gray_frame, btn_rect, bgr=gray_bgr, label="START", label_color=(20, 20, 20))

    amber_hsv = HsvRange(h_min=10, h_max=35, s_min=60, s_max=255, v_min=120, v_max=255)
    spec = TemplateSpec(name="start_btn", path="start.png", threshold=0.85, hsv_range=amber_hsv)
    matcher = TemplateMatcher(tmp_path)

    active_res = matcher.match(active_frame, spec)
    assert active_res.matched is True
    assert active_res.hsv_passed is True
    assert active_res.score >= 0.95
    assert active_res.box == btn_rect

    gray_res = matcher.match(gray_frame, spec)
    assert gray_res.score > 0.85
    assert gray_res.hsv_passed is False
    assert gray_res.matched is False
    assert gray_res.box == btn_rect


def test_template_matcher_unicode_missing_and_roi_guards(tmp_path: Path) -> None:
    tpl_dir = tmp_path / "中文模板"
    frame = make_canvas()
    btn_rect = Rect(x=1750, y=990, w=120, h=60)
    draw_button(frame, btn_rect, bgr=(80, 160, 220), label="OK")
    _save_png(tpl_dir / "确认按钮.png", crop_template(frame, btn_rect))

    matcher = TemplateMatcher(tpl_dir)
    # Out-of-bounds ROI is clamped safely to frame bounds.
    out_roi = Rect(x=1700, y=950, w=500, h=400)
    res = matcher.match(frame, TemplateSpec(name="ok", path="确认按钮.png", roi=out_roi))
    assert res.matched is True
    assert res.box == btn_rect

    # Search ROI smaller than template returns clean miss.
    tiny_roi = Rect(x=1700, y=950, w=40, h=20)
    miss = matcher.match(frame, TemplateSpec(name="ok", path="确认按钮.png", roi=tiny_roi))
    assert miss.matched is False
    assert miss.score == 0.0
    assert miss.box is None

    # Cache clear and missing file behavior.
    matcher.clear_cache()
    with pytest.raises(FileNotFoundError, match="missing\\.png"):
        matcher.match(frame, TemplateSpec(name="missing", path="missing.png"))


def test_ocr_number_and_ratio_parsers_handle_noise() -> None:
    assert normalize_numeric_ocr("O40 / 40") == "040/40"
    assert normalize_numeric_ocr("I20 / l80") == "120/180"
    assert normalize_numeric_ocr("1,250,000") == "1250000"
    assert normalize_numeric_ocr("l2O") == "120"
    assert normalize_numeric_ocr("Total 1,250") == "Total 1250"
    assert normalize_numeric_ocr("No. 12.5万") == "No. 12.5万"
    assert normalize_numeric_ocr("142／180") == "142/180"
    assert normalize_numeric_ocr("invalid") == "invalid"

    assert parse_ratio_text("142/180") == (142, 180)
    assert parse_ratio_text("142／180") == (142, 180)
    assert parse_ratio_text("O40 / 40") == (40, 40)
    assert parse_ratio_text("I20 / l80") == (120, 180)
    assert parse_ratio_text("Lv.30/30") == (30, 30)
    assert parse_ratio_text("Level 40/40") == (40, 40)
    assert parse_ratio_text("Doll 10/20") == (10, 20)
    assert parse_ratio_text("12 / 20") == (12, 20)
    assert parse_ratio_text("invalid") is None

    assert parse_int_text("Total 1,250") == 1250
    assert parse_int_text("No. 12") == 12
    assert parse_int_text("No. 12.5万") == 125000
    assert parse_int_text("12.5万") == 125000
    assert parse_int_text("3万") == 30000
    assert parse_int_text("1.2亿") == 120000000
    assert parse_int_text("1,250,000") == 1250000
    assert parse_int_text("invalid") is None

    assert fuzzy_similarity("可露凯", "可露凯") == pytest.approx(1.0)
    assert fuzzy_similarity("可露凯", "可露恺") >= 0.65
    assert fuzzy_similarity("可露凯", "玛绮朵") < 0.65


def test_ocr_find_text_fuzzy_matches_cn_doll_name() -> None:
    roi = Rect(x=300, y=200, w=500, h=400)
    bus = EventBus()

    def fake_backend(_crop: np.ndarray) -> list[OcrBox]:
        return [
            OcrBox(text="玛绮朵", box=Rect(x=10, y=20, w=90, h=32), confidence=0.98),
            OcrBox(text="可露恺", box=Rect(x=150, y=80, w=96, h=34), confidence=0.91),
            OcrBox(text="12.5万", box=Rect(x=10, y=200, w=100, h=30), confidence=0.95),
            OcrBox(text="O40 / 40", box=Rect(x=10, y=260, w=120, h=30), confidence=0.93),
        ]

    engine = LocalOcrEngine(backend=fake_backend, event_bus=bus)
    frame = make_canvas()

    hit = engine.find_text(frame, roi=roi, target="可露凯", fuzzy_threshold=0.65)
    assert hit is not None
    assert hit.text == "可露恺"
    # Offset back to canonical 1920x1080 coordinates.
    assert hit.box == Rect(x=450, y=280, w=96, h=34)

    assert engine.find_text(frame, roi=roi, target="托洛洛", fuzzy_threshold=0.65) is None
    assert engine.read_int(frame, roi=roi) == 125000
    assert engine.read_ratio(frame, roi=roi) == (40, 40)

    events = bus.recent(limit=10)
    assert len(events) >= 1
    assert events[0].category == "vision.annotation"
    ann = DebugAnnotation.model_validate(events[0].payload["annotation"])
    assert ann.kind == "ocr"
    assert ann.roi == roi


def test_ocr_read_ratio_and_int_preserve_box_boundaries() -> None:
    roi = Rect(x=100, y=100, w=400, h=120)
    frame = make_canvas()

    def split_ratio_backend(_crop: np.ndarray) -> list[OcrBox]:
        return [
            OcrBox(text="Level", box=Rect(x=0, y=0, w=80, h=30), confidence=0.96),
            OcrBox(text="40/40", box=Rect(x=90, y=0, w=80, h=30), confidence=0.95),
        ]

    def split_token_ratio_backend(_crop: np.ndarray) -> list[OcrBox]:
        return [
            OcrBox(text="Level", box=Rect(x=0, y=0, w=80, h=30), confidence=0.96),
            OcrBox(text="40", box=Rect(x=90, y=0, w=35, h=30), confidence=0.95),
            OcrBox(text="/", box=Rect(x=128, y=0, w=12, h=30), confidence=0.94),
            OcrBox(text="40", box=Rect(x=144, y=0, w=35, h=30), confidence=0.95),
        ]

    def split_int_backend(_crop: np.ndarray) -> list[OcrBox]:
        return [
            OcrBox(text="Total", box=Rect(x=0, y=0, w=80, h=30), confidence=0.97),
            OcrBox(text="1,250", box=Rect(x=90, y=0, w=80, h=30), confidence=0.96),
        ]

    assert LocalOcrEngine(backend=split_ratio_backend).read_ratio(frame, roi=roi) == (40, 40)
    assert LocalOcrEngine(backend=split_token_ratio_backend).read_ratio(frame, roi=roi) == (40, 40)
    assert LocalOcrEngine(backend=split_int_backend).read_int(frame, roi=roi) == 1250


def test_annotator_draws_boxes_without_mutating_input_frame() -> None:
    frame = make_canvas()
    original = frame.copy()
    annotations = [
        DebugAnnotation(
            kind="template",
            label="start_btn",
            roi=Rect(x=100, y=100, w=400, h=200),
            box=Rect(x=150, y=140, w=120, h=50),
            score=0.97,
            matched=True,
        ),
        DebugAnnotation(
            kind="template",
            label="disabled_btn",
            box=Rect(x=320, y=140, w=120, h=50),
            score=0.91,
            matched=False,
        ),
        DebugAnnotation(
            kind="click",
            label="tap",
            box=Rect(x=600, y=300, w=20, h=20),
            matched=True,
        ),
    ]

    annotated = render_annotations(frame, annotations)

    assert annotated is not frame
    assert np.array_equal(frame, original)
    assert annotated.shape == frame.shape
    assert not np.array_equal(annotated, original)
    # Green matched border pixel should be drawn on the output copy.
    assert np.array_equal(annotated[140, 150], np.array([60, 220, 90], dtype=np.uint8))
    # Red failed border pixel should be drawn on the output copy.
    assert np.array_equal(annotated[140, 320], np.array([60, 60, 230], dtype=np.uint8))


def test_rapidocr_lazy_backend_smoke() -> None:
    img = make_canvas(bg_bgr=(240, 240, 240), width=320, height=100)
    cv2.putText(img, "142/180", (30, 65), cv2.FONT_HERSHEY_SIMPLEX, 1.5, (20, 20, 20), 3)

    engine = LocalOcrEngine()
    result = engine.read_boxes(img)

    assert result.elapsed_ms >= 0.0
    assert isinstance(result.boxes, list)
