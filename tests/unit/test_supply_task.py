"""Unit tests for AutoBattlePolicy, SupplyStageTask, and async TaskRunner."""

from __future__ import annotations

import threading
import time
from pathlib import Path

import numpy as np
import pytest

from exilium_pilot.core.events import EventBus
from exilium_pilot.driver.hotkey import GlobalEmergencyStop
from exilium_pilot.driver.mock import (
    MockScenario,
    MockState,
    MockTransition,
    ScenarioMockController,
)
from exilium_pilot.models.common import Point, Rect, TaskOutcome, TaskStatus
from exilium_pilot.models.config import SafetyPolicy
from exilium_pilot.models.tasks import SupplyStageConfig
from exilium_pilot.models.vision import OcrBox, OcrResult, TemplateSpec
from exilium_pilot.navigation.healer import DeterministicHealer
from exilium_pilot.navigation.page_graph import PageGraph
from exilium_pilot.navigation.schema import (
    AnchorGroup,
    AnchorSpec,
    PageSpec,
    TransitionAction,
    TransitionSpec,
)
from exilium_pilot.tasks.base import BaseTask, TaskContext, TaskResult
from exilium_pilot.tasks.battle_policy import AutoBattlePolicy, AutoBattleUiConfig
from exilium_pilot.tasks.runner import TaskRunner
from exilium_pilot.tasks.supply import SupplyStageTask, SupplyUiConfig
from exilium_pilot.vision.matcher import TemplateMatcher
from exilium_pilot.vision.ocr import LocalOcrEngine
from tests.fixtures.synthetic import crop_template, draw_button, make_canvas


def _save_png(path: Path, image: np.ndarray) -> None:
    import cv2

    path.parent.mkdir(parents=True, exist_ok=True)
    ok, encoded = cv2.imencode(".png", image)
    assert ok
    encoded.tofile(str(path))


def _make_marker_ocr(
    texts_by_marker: dict[int, list[tuple[str, Rect]]],
    dynamic_provider: object | None = None,
) -> LocalOcrEngine:
    """Build a LocalOcrEngine keyed by the top-left blue byte (and optional full-frame hook)."""

    def backend(crop: np.ndarray) -> list[OcrBox]:
        if callable(dynamic_provider):
            return dynamic_provider(crop)  # type: ignore[no-any-return]
        marker = int(crop[0, 0, 0])
        entries = texts_by_marker.get(marker, [])
        return [OcrBox(text=text, box=rect, confidence=0.98) for text, rect in entries]

    return LocalOcrEngine(backend=backend)


def _make_supply_ui(tmp_path: Path) -> SupplyUiConfig:
    return SupplyUiConfig(
        stamina_roi=Rect(x=1400, y=20, w=260, h=70),
        stage_cost_roi=Rect(x=1520, y=800, w=240, h=60),
        sweep_button=TemplateSpec(
            name="supply_sweep_btn",
            path="supply/btn_sweep.png",
            roi=Rect(x=1200, y=860, w=260, h=140),
            threshold=0.9,
        ),
        sweep_confirm_button=TemplateSpec(
            name="supply_sweep_confirm",
            path="supply/btn_sweep_confirm.png",
            roi=Rect(x=980, y=640, w=400, h=160),
            threshold=0.9,
        ),
        start_battle_button=TemplateSpec(
            name="supply_start_battle",
            path="supply/btn_start_battle.png",
            roi=Rect(x=1480, y=860, w=360, h=140),
            threshold=0.9,
        ),
        battle_prep_start_button=TemplateSpec(
            name="battle_prep_start",
            path="battle/btn_deploy.png",
            roi=Rect(x=1480, y=860, w=360, h=140),
            threshold=0.9,
        ),
        settlement_continue_point=Point(x=960, y=920),
    )


def _make_templates(tmp_path: Path, ui: SupplyUiConfig) -> tuple[Path, np.ndarray, np.ndarray]:
    tpl_dir = tmp_path / "templates"
    sweep_tpl_rect = Rect(x=1220, y=890, w=180, h=70)
    confirm_tpl_rect = Rect(x=1040, y=680, w=220, h=70)
    start_tpl_rect = Rect(x=1520, y=890, w=240, h=70)
    deploy_tpl_rect = Rect(x=1520, y=890, w=240, h=70)

    stage_proto = make_canvas(bg_bgr=(20, 24, 30))
    draw_button(stage_proto, sweep_tpl_rect, (60, 140, 80), "SWEEP")
    draw_button(stage_proto, start_tpl_rect, (180, 110, 40), "START")
    _save_png(tpl_dir / ui.sweep_button.path, crop_template(stage_proto, sweep_tpl_rect))
    _save_png(tpl_dir / ui.start_battle_button.path, crop_template(stage_proto, start_tpl_rect))

    confirm_proto = make_canvas(bg_bgr=(22, 26, 32))
    draw_button(confirm_proto, confirm_tpl_rect, (60, 160, 200), "CONFIRM")
    _save_png(
        tpl_dir / ui.sweep_confirm_button.path,
        crop_template(confirm_proto, confirm_tpl_rect),
    )

    prep_proto = make_canvas(bg_bgr=(24, 28, 34))
    draw_button(prep_proto, deploy_tpl_rect, (40, 100, 210), "DEPLOY")
    _save_png(
        tpl_dir / ui.battle_prep_start_button.path,
        crop_template(prep_proto, deploy_tpl_rect),
    )

    return (
        tpl_dir,
        crop_template(stage_proto, sweep_tpl_rect),
        crop_template(confirm_proto, confirm_tpl_rect),
    )


def _make_supply_pages(hub_to_stage_rect: Rect) -> list[PageSpec]:
    return [
        PageSpec(
            id="supply_hub",
            display_name="补给作战总览",
            priority=20,
            anchors=AnchorGroup(items=[AnchorSpec(kind="ocr", ocr_text="补给作战")]),
            transitions=[
                TransitionSpec(
                    target="supply_combat_report",
                    cost=1.0,
                    wait_ms=0,
                    action=TransitionAction(kind="click_point", point=hub_to_stage_rect.center),
                )
            ],
        ),
        PageSpec(
            id="supply_combat_report",
            display_name="作战报告副本",
            priority=30,
            anchors=AnchorGroup(items=[AnchorSpec(kind="ocr", ocr_text="作战报告")]),
            transitions=[],
        ),
        PageSpec(
            id="battle_settlement",
            display_name="战斗结算",
            priority=45,
            anchors=AnchorGroup(items=[AnchorSpec(kind="ocr", ocr_text="作战完成")]),
            transitions=[],
        ),
    ]


def _make_region_aware_ocr(
    texts_by_state_code: dict[int, list[tuple[str, Rect]]],
    stamina_ref: dict[str, int],
    stamina_roi: Rect,
    cost_roi: Rect,
    stage_cost: int = 20,
) -> LocalOcrEngine:
    """Return an OCR engine whose frame-level and ROI-level crops use the state marker byte."""

    # Because ROI crops start at (roi.x, roi.y), encode state code across the entire canvas
    # background blue channel so both full-frame and ROI crops can read state reliably.
    def backend(crop: np.ndarray) -> list[OcrBox]:
        h, w = crop.shape[:2]
        code = int(crop[0, 0, 0])
        if h == stamina_roi.h and w == stamina_roi.w:
            cur = stamina_ref["stamina"]
            return [
                OcrBox(
                    text=f"{cur}/180",
                    box=Rect(x=10, y=10, w=min(120, w - 10), h=min(30, h - 10)),
                    confidence=0.99,
                )
            ]
        if h == cost_roi.h and w == cost_roi.w:
            return [
                OcrBox(
                    text=f"{stage_cost}",
                    box=Rect(x=10, y=10, w=min(80, w - 10), h=min(30, h - 10)),
                    confidence=0.99,
                )
            ]
        boxes: list[OcrBox] = []
        for text, rect in texts_by_state_code.get(code, []):
            # Return matches that fall inside full-frame or matching-size ROI crops.
            if h >= 1000 and w >= 1900:
                boxes.append(OcrBox(text=text, box=rect, confidence=0.98))
            elif rect.x < w + 1920 and rect.w <= w and rect.h <= h:
                # For small ROI crops in tests, place the box locally within the crop.
                boxes.append(
                    OcrBox(
                        text=text,
                        box=Rect(x=0, y=0, w=min(rect.w, w), h=min(rect.h, h)),
                        confidence=0.98,
                    )
                )
        return boxes

    return LocalOcrEngine(backend=backend)


def test_supply_stage_sweep_preferred_completes_target_runs(tmp_path: Path) -> None:
    ui = _make_supply_ui(tmp_path)
    tpl_dir, _, _ = _make_templates(tmp_path, ui)
    hub_btn_rect = Rect(x=300, y=300, w=260, h=120)
    sweep_rect = Rect(x=1220, y=890, w=180, h=70)
    confirm_rect = Rect(x=1040, y=680, w=220, h=70)
    refill_rect = Rect(x=1660, y=20, w=60, h=60)

    scenario = MockScenario(
        name="sweep_3_runs",
        initial_state="supply_hub",
        counters={"stamina": 120, "sweeps": 0},
        states={
            "supply_hub": MockState(
                id="supply_hub",
                transitions=[
                    MockTransition(
                        trigger="click",
                        rect=hub_btn_rect,
                        next_state="stage_screen",
                    )
                ],
            ),
            "stage_screen": MockState(
                id="stage_screen",
                transitions=[
                    MockTransition(
                        trigger="click",
                        rect=sweep_rect,
                        next_state="sweep_confirm",
                    )
                ],
            ),
            "sweep_confirm": MockState(
                id="sweep_confirm",
                transitions=[
                    MockTransition(
                        trigger="click",
                        rect=confirm_rect,
                        next_state="stage_screen",
                        counter_deltas={"stamina": -20, "sweeps": 1},
                    )
                ],
            ),
        },
    )

    state_codes = {"supply_hub": 11, "stage_screen": 12, "sweep_confirm": 13}

    def frame_provider(state: str, counters: dict[str, int]) -> np.ndarray:
        del counters
        frame = make_canvas(bg_bgr=(state_codes[state], 24, 30))
        if state == "stage_screen":
            draw_button(frame, sweep_rect, (60, 140, 80), "SWEEP")
        elif state == "sweep_confirm":
            draw_button(frame, confirm_rect, (60, 160, 200), "CONFIRM")
        return frame

    ctrl = ScenarioMockController(scenario=scenario, frame_provider=frame_provider)
    ocr = _make_region_aware_ocr(
        {
            11: [("补给作战", Rect(x=60, y=40, w=180, h=40))],
            12: [("作战报告", Rect(x=60, y=40, w=180, h=40))],
            13: [("确认扫荡", Rect(x=700, y=300, w=200, h=50))],
        },
        ctrl.counters,
        ui.stamina_roi,
        ui.stage_cost_roi,
        stage_cost=20,
    )
    event_bus = EventBus()
    matcher = TemplateMatcher(tpl_dir, event_bus=event_bus)
    healer = DeterministicHealer(
        popups=[],
        matcher=matcher,
        ocr=ocr,
        controller=ctrl,
        snapshot_dir=tmp_path / "snaps",
        event_bus=event_bus,
    )
    page_graph = PageGraph(
        pages=_make_supply_pages(hub_btn_rect),
        matcher=matcher,
        ocr=ocr,
        controller=ctrl,
        healer=healer,
        event_bus=event_bus,
        step_sleep_fn=lambda _s: None,
    )
    ctx = TaskContext(
        controller=ctrl,
        matcher=matcher,
        ocr=ocr,
        page_graph=page_graph,
        healer=healer,
        safety=SafetyPolicy(stamina_floor=0),
        event_bus=event_bus,
        stop_event=threading.Event(),
        sleep_fn=lambda _s: None,
    )

    task = SupplyStageTask(
        SupplyStageConfig(
            resource_type="combat_report",
            run_mode="sweep_preferred",
            target_runs=3,
            entry_mode="supply_hub",
        ),
        ui=ui,
        poll_interval_sec=0.0,
    )
    result = task.run(ctx)

    assert result.outcome == TaskOutcome.SUCCESS
    assert result.metrics["runs_completed"] == 3
    assert result.metrics["stamina_spent"] == 60
    assert result.metrics["resource_type"] == "combat_report"
    assert ctrl.counters["sweeps"] == 3
    assert ctrl.counters["stamina"] == 60
    assert not any(a.point is not None and refill_rect.contains(a.point) for a in ctrl.actions)


def test_supply_stage_falls_back_to_auto_battle_policy(tmp_path: Path) -> None:
    ui = _make_supply_ui(tmp_path)
    tpl_dir, _, _ = _make_templates(tmp_path, ui)
    start_rect = Rect(x=1520, y=890, w=240, h=70)
    deploy_rect = Rect(x=1520, y=890, w=240, h=70)
    auto_rect = Rect(x=1620, y=40, w=120, h=60)
    speed_rect = Rect(x=1440, y=40, w=100, h=60)
    settle_rect = Rect(x=600, y=820, w=720, h=200)

    scenario = MockScenario(
        name="fallback_auto_battle",
        initial_state="stage_no_sweep",
        counters={"stamina": 100, "victories": 0},
        states={
            "stage_no_sweep": MockState(
                id="stage_no_sweep",
                transitions=[
                    MockTransition(trigger="click", rect=start_rect, next_state="battle_prep")
                ],
            ),
            "battle_prep": MockState(
                id="battle_prep",
                transitions=[
                    MockTransition(trigger="click", rect=deploy_rect, next_state="battle_manual")
                ],
            ),
            "battle_manual": MockState(
                id="battle_manual",
                transitions=[
                    MockTransition(trigger="click", rect=auto_rect, next_state="battle_auto_1x")
                ],
            ),
            "battle_auto_1x": MockState(
                id="battle_auto_1x",
                transitions=[
                    MockTransition(trigger="click", rect=speed_rect, next_state="battle_settlement")
                ],
            ),
            "battle_settlement": MockState(
                id="battle_settlement",
                transitions=[
                    MockTransition(
                        trigger="click",
                        rect=settle_rect,
                        next_state="stage_no_sweep",
                        counter_deltas={"stamina": -20, "victories": 1},
                    )
                ],
            ),
        },
    )

    state_codes = {
        "stage_no_sweep": 21,
        "battle_prep": 22,
        "battle_manual": 23,
        "battle_auto_1x": 24,
        "battle_settlement": 25,
    }

    def frame_provider(state: str, counters: dict[str, int]) -> np.ndarray:
        del counters
        frame = make_canvas(bg_bgr=(state_codes[state], 24, 30))
        if state == "stage_no_sweep":
            # Intentionally omit sweep button so sweep template matching fails.
            draw_button(frame, start_rect, (180, 110, 40), "START")
        elif state == "battle_prep":
            draw_button(frame, deploy_rect, (40, 100, 210), "DEPLOY")
        return frame

    ctrl = ScenarioMockController(scenario=scenario, frame_provider=frame_provider)

    battle_ui = AutoBattleUiConfig(
        auto_roi=Rect(x=1580, y=20, w=300, h=120),
        speed_roi=Rect(x=1400, y=20, w=180, h=120),
        settlement_title_roi=Rect(x=600, y=120, w=720, h=200),
        settlement_continue_roi=Rect(x=600, y=820, w=720, h=200),
        settlement_continue_point=Point(x=960, y=920),
    )

    def ocr_backend(crop: np.ndarray) -> list[OcrBox]:
        h, w = crop.shape[:2]
        code = int(crop[0, 0, 0])
        if h == ui.stamina_roi.h and w == ui.stamina_roi.w:
            return [
                OcrBox(
                    text=f"{ctrl.counters['stamina']}/180",
                    box=Rect(x=10, y=10, w=120, h=30),
                    confidence=0.99,
                )
            ]
        if h == ui.stage_cost_roi.h and w == ui.stage_cost_roi.w:
            return [OcrBox(text="20", box=Rect(x=10, y=10, w=60, h=30), confidence=0.99)]
        if code == 21 and h >= 1000:
            return [OcrBox(text="作战报告", box=Rect(x=60, y=40, w=180, h=40), confidence=0.98)]
        if code == 23 and (h, w) == (battle_ui.auto_roi.h, battle_ui.auto_roi.w):
            return [OcrBox(text="自律", box=Rect(x=40, y=20, w=120, h=60), confidence=0.99)]
        if code == 24 and (h, w) == (battle_ui.speed_roi.h, battle_ui.speed_roi.w):
            return [OcrBox(text="1x", box=Rect(x=40, y=20, w=100, h=60), confidence=0.99)]
        if code == 25:
            if (h, w) == (battle_ui.settlement_title_roi.h, battle_ui.settlement_title_roi.w):
                return [
                    OcrBox(text="作战胜利", box=Rect(x=200, y=60, w=260, h=80), confidence=0.99)
                ]
            if (h, w) == (battle_ui.settlement_continue_roi.h, battle_ui.settlement_continue_roi.w):
                return [
                    OcrBox(
                        text="点击空白处继续",
                        box=Rect(x=200, y=60, w=320, h=60),
                        confidence=0.99,
                    )
                ]
        return []

    ocr = LocalOcrEngine(backend=ocr_backend)
    event_bus = EventBus()
    matcher = TemplateMatcher(tpl_dir, event_bus=event_bus)
    healer = DeterministicHealer(
        popups=[],
        matcher=matcher,
        ocr=ocr,
        controller=ctrl,
        snapshot_dir=tmp_path / "snaps",
        event_bus=event_bus,
    )
    page_graph = PageGraph(
        pages=_make_supply_pages(Rect(x=300, y=300, w=260, h=120)),
        matcher=matcher,
        ocr=ocr,
        controller=ctrl,
        healer=healer,
        event_bus=event_bus,
        step_sleep_fn=lambda _s: None,
    )
    ctx = TaskContext(
        controller=ctrl,
        matcher=matcher,
        ocr=ocr,
        page_graph=page_graph,
        healer=healer,
        safety=SafetyPolicy(stamina_floor=0),
        event_bus=event_bus,
        stop_event=threading.Event(),
        sleep_fn=lambda _s: None,
    )

    task = SupplyStageTask(
        SupplyStageConfig(
            resource_type="combat_report",
            run_mode="sweep_preferred",
            target_runs=1,
            entry_mode="source_jump",
        ),
        battle_policy=AutoBattlePolicy(ui=battle_ui),
        ui=ui,
        max_battle_polls=10,
        poll_interval_sec=0.0,
    )
    result = task.run(ctx)

    assert result.outcome == TaskOutcome.SUCCESS
    assert result.metrics["runs_completed"] == 1
    assert result.metrics["stamina_spent"] == 20
    assert ctrl.counters["victories"] == 1
    assert any(
        a.state_before == "battle_manual" and a.state_after == "battle_auto_1x"
        for a in ctrl.actions
    )
    assert any(
        a.state_before == "battle_auto_1x" and a.state_after == "battle_settlement"
        for a in ctrl.actions
    )
    assert any(
        a.state_before == "battle_settlement" and a.state_after == "stage_no_sweep"
        for a in ctrl.actions
    )


def test_supply_stage_stops_cleanly_at_stamina_floor(tmp_path: Path) -> None:
    ui = _make_supply_ui(tmp_path)
    tpl_dir, _, _ = _make_templates(tmp_path, ui)
    sweep_rect = Rect(x=1220, y=890, w=180, h=70)
    confirm_rect = Rect(x=1040, y=680, w=220, h=70)

    scenario = MockScenario(
        name="stamina_floor",
        initial_state="stage_screen",
        counters={"stamina": 70, "sweeps": 0},
        states={
            "stage_screen": MockState(
                id="stage_screen",
                transitions=[
                    MockTransition(trigger="click", rect=sweep_rect, next_state="sweep_confirm")
                ],
            ),
            "sweep_confirm": MockState(
                id="sweep_confirm",
                transitions=[
                    MockTransition(
                        trigger="click",
                        rect=confirm_rect,
                        next_state="stage_screen",
                        counter_deltas={"stamina": -20, "sweeps": 1},
                    )
                ],
            ),
        },
    )

    state_codes = {"stage_screen": 31, "sweep_confirm": 32}

    def frame_provider(state: str, counters: dict[str, int]) -> np.ndarray:
        del counters
        frame = make_canvas(bg_bgr=(state_codes[state], 24, 30))
        if state == "stage_screen":
            draw_button(frame, sweep_rect, (60, 140, 80), "SWEEP")
        elif state == "sweep_confirm":
            draw_button(frame, confirm_rect, (60, 160, 200), "CONFIRM")
        return frame

    ctrl = ScenarioMockController(scenario=scenario, frame_provider=frame_provider)
    ocr = _make_region_aware_ocr(
        {31: [("作战报告", Rect(x=60, y=40, w=180, h=40))], 32: []},
        ctrl.counters,
        ui.stamina_roi,
        ui.stage_cost_roi,
        stage_cost=20,
    )
    event_bus = EventBus()
    matcher = TemplateMatcher(tpl_dir, event_bus=event_bus)
    healer = DeterministicHealer(
        popups=[],
        matcher=matcher,
        ocr=ocr,
        controller=ctrl,
        snapshot_dir=tmp_path / "snaps",
        event_bus=event_bus,
    )
    page_graph = PageGraph(
        pages=_make_supply_pages(Rect(x=300, y=300, w=260, h=120)),
        matcher=matcher,
        ocr=ocr,
        controller=ctrl,
        healer=healer,
        event_bus=event_bus,
        step_sleep_fn=lambda _s: None,
    )
    ctx = TaskContext(
        controller=ctrl,
        matcher=matcher,
        ocr=ocr,
        page_graph=page_graph,
        healer=healer,
        # With stamina_floor=40 and cost=20: 70 -> 50 (allowed), 50 -> 30 < 40 (must stop).
        safety=SafetyPolicy(stamina_floor=40),
        event_bus=event_bus,
        stop_event=threading.Event(),
        sleep_fn=lambda _s: None,
    )

    task = SupplyStageTask(
        SupplyStageConfig(
            resource_type="combat_report",
            run_mode="sweep_preferred",
            target_runs=5,
            entry_mode="source_jump",
        ),
        ui=ui,
        poll_interval_sec=0.0,
    )
    result = task.run(ctx)

    assert result.outcome == TaskOutcome.STAMINA_EXHAUSTED
    assert result.metrics["runs_completed"] == 1
    assert result.metrics["stamina_spent"] == 20
    assert ctrl.counters["stamina"] == 50
    assert len(ctrl.actions) == 2  # Exactly 1 sweep click + 1 confirm click, zero refill clicks.


def test_supply_stage_source_jump_entry_skips_supply_hub_nav(tmp_path: Path) -> None:
    ui = _make_supply_ui(tmp_path)
    tpl_dir, _, _ = _make_templates(tmp_path, ui)
    sweep_rect = Rect(x=1220, y=890, w=180, h=70)
    confirm_rect = Rect(x=1040, y=680, w=220, h=70)

    scenario = MockScenario(
        name="source_jump",
        initial_state="jumped_stage",
        counters={"stamina": 80, "sweeps": 0},
        states={
            "jumped_stage": MockState(
                id="jumped_stage",
                transitions=[
                    MockTransition(trigger="click", rect=sweep_rect, next_state="sweep_confirm")
                ],
            ),
            "sweep_confirm": MockState(
                id="sweep_confirm",
                transitions=[
                    MockTransition(
                        trigger="click",
                        rect=confirm_rect,
                        next_state="jumped_stage",
                        counter_deltas={"stamina": -20, "sweeps": 1},
                    )
                ],
            ),
        },
    )
    state_codes = {"jumped_stage": 41, "sweep_confirm": 42}

    def frame_provider(state: str, counters: dict[str, int]) -> np.ndarray:
        del counters
        frame = make_canvas(bg_bgr=(state_codes[state], 24, 30))
        if state == "jumped_stage":
            draw_button(frame, sweep_rect, (60, 140, 80), "SWEEP")
        elif state == "sweep_confirm":
            draw_button(frame, confirm_rect, (60, 160, 200), "CONFIRM")
        return frame

    ctrl = ScenarioMockController(scenario=scenario, frame_provider=frame_provider)
    ocr = _make_region_aware_ocr(
        {41: [("作战报告", Rect(x=60, y=40, w=180, h=40))], 42: []},
        ctrl.counters,
        ui.stamina_roi,
        ui.stage_cost_roi,
        stage_cost=20,
    )
    event_bus = EventBus()
    matcher = TemplateMatcher(tpl_dir, event_bus=event_bus)
    healer = DeterministicHealer(
        popups=[],
        matcher=matcher,
        ocr=ocr,
        controller=ctrl,
        snapshot_dir=tmp_path / "snaps",
        event_bus=event_bus,
    )

    class _ForbidNavGraph(PageGraph):
        def navigate_to(
            self,
            target_page_id: str,
            *,
            max_steps: int = 12,
            max_retries_per_step: int = 3,
            task_name: str = "navigation",
            stop_event: threading.Event | None = None,
        ) -> bool:
            del stop_event
            raise AssertionError(f"navigate_to({target_page_id!r}) must not be called")

    page_graph = _ForbidNavGraph(
        pages=_make_supply_pages(Rect(x=300, y=300, w=260, h=120)),
        matcher=matcher,
        ocr=ocr,
        controller=ctrl,
        healer=healer,
        event_bus=event_bus,
        step_sleep_fn=lambda _s: None,
    )
    ctx = TaskContext(
        controller=ctrl,
        matcher=matcher,
        ocr=ocr,
        page_graph=page_graph,
        healer=healer,
        safety=SafetyPolicy(stamina_floor=0),
        event_bus=event_bus,
        stop_event=threading.Event(),
        sleep_fn=lambda _s: None,
    )

    task = SupplyStageTask(
        SupplyStageConfig(
            resource_type="combat_report",
            run_mode="sweep_preferred",
            target_runs=2,
            entry_mode="source_jump",
        ),
        ui=ui,
        poll_interval_sec=0.0,
    )
    result = task.run(ctx)

    assert result.outcome == TaskOutcome.SUCCESS
    assert result.metrics["runs_completed"] == 2
    assert ctrl.counters["sweeps"] == 2


def test_supply_stage_aborts_on_collapse_pieces_guardrail(tmp_path: Path) -> None:
    ui = _make_supply_ui(tmp_path)
    tpl_dir, _, _ = _make_templates(tmp_path, ui)
    sweep_rect = Rect(x=1220, y=890, w=180, h=70)
    confirm_rect = Rect(x=1040, y=680, w=220, h=70)

    scenario = MockScenario(
        name="collapse_piece_abort",
        initial_state="stage_screen",
        counters={"stamina": 100},
        states={
            "stage_screen": MockState(
                id="stage_screen",
                transitions=[
                    MockTransition(trigger="click", rect=sweep_rect, next_state="danger_popup")
                ],
            ),
            "danger_popup": MockState(
                id="danger_popup",
                transitions=[
                    MockTransition(trigger="click", rect=confirm_rect, next_state="stage_screen")
                ],
            ),
        },
    )
    state_codes = {"stage_screen": 51, "danger_popup": 52}

    def frame_provider(state: str, counters: dict[str, int]) -> np.ndarray:
        del counters
        frame = make_canvas(bg_bgr=(state_codes[state], 24, 30))
        if state == "stage_screen":
            draw_button(frame, sweep_rect, (60, 140, 80), "SWEEP")
        elif state == "danger_popup":
            draw_button(frame, confirm_rect, (60, 160, 200), "CONFIRM")
        return frame

    ctrl = ScenarioMockController(scenario=scenario, frame_provider=frame_provider)
    ocr = _make_region_aware_ocr(
        {
            51: [("作战报告", Rect(x=60, y=40, w=180, h=40))],
            52: [("消耗坍塌晶条购买体力", Rect(x=600, y=400, w=420, h=60))],
        },
        ctrl.counters,
        ui.stamina_roi,
        ui.stage_cost_roi,
        stage_cost=20,
    )
    event_bus = EventBus()
    matcher = TemplateMatcher(tpl_dir, event_bus=event_bus)
    healer = DeterministicHealer(
        popups=[],
        matcher=matcher,
        ocr=ocr,
        controller=ctrl,
        snapshot_dir=tmp_path / "snaps",
        event_bus=event_bus,
    )
    page_graph = PageGraph(
        pages=_make_supply_pages(Rect(x=300, y=300, w=260, h=120)),
        matcher=matcher,
        ocr=ocr,
        controller=ctrl,
        healer=healer,
        event_bus=event_bus,
        step_sleep_fn=lambda _s: None,
    )
    ctx = TaskContext(
        controller=ctrl,
        matcher=matcher,
        ocr=ocr,
        page_graph=page_graph,
        healer=healer,
        safety=SafetyPolicy(stamina_floor=0),
        event_bus=event_bus,
        stop_event=threading.Event(),
        sleep_fn=lambda _s: None,
    )

    task = SupplyStageTask(
        SupplyStageConfig(
            resource_type="combat_report",
            run_mode="sweep_preferred",
            target_runs=1,
            entry_mode="source_jump",
        ),
        ui=ui,
        poll_interval_sec=0.0,
    )
    result = task.run(ctx)

    assert result.outcome == TaskOutcome.HARD_GUARDRAIL_COLLAPSE_PIECES
    assert result.metrics["runs_completed"] == 0
    assert len(ctrl.actions) == 1  # Clicked sweep, refused to click confirm on danger popup.
    guardrail_errors = [
        ev for ev in event_bus.recent() if ev.level == "ERROR" and ev.category == "healer.guardrail"
    ]
    assert len(guardrail_errors) == 1


def test_task_runner_lifecycle_and_emergency_stop(tmp_path: Path) -> None:
    event_bus = EventBus()
    emergency_stop = GlobalEmergencyStop(key_state_fn=lambda _vk: 0)
    entered = threading.Event()
    attempt = {"count": 0}

    ctrl = ScenarioMockController(
        scenario=MockScenario(
            name="runner_test",
            initial_state="s0",
            states={"s0": MockState(id="s0")},
        ),
        frame_provider=lambda _s, _c: make_canvas(bg_bgr=(15, 20, 25)),
        emergency_stop=emergency_stop,
    )
    ocr = _make_marker_ocr({})
    matcher = TemplateMatcher(tmp_path, event_bus=event_bus)
    healer = DeterministicHealer(
        popups=[],
        matcher=matcher,
        ocr=ocr,
        controller=ctrl,
        snapshot_dir=tmp_path / "snaps",
        event_bus=event_bus,
    )
    page_graph = PageGraph(
        pages=_make_supply_pages(Rect(x=300, y=300, w=260, h=120)),
        matcher=matcher,
        ocr=ocr,
        controller=ctrl,
        healer=healer,
        event_bus=event_bus,
        step_sleep_fn=lambda _s: None,
    )

    def ctx_factory(stop_event: threading.Event) -> TaskContext:
        return TaskContext(
            controller=ctrl,
            matcher=matcher,
            ocr=ocr,
            page_graph=page_graph,
            healer=healer,
            safety=SafetyPolicy(),
            event_bus=event_bus,
            stop_event=stop_event,
            sleep_fn=lambda _s: None,
        )

    class _ControlledTask(BaseTask):
        @property
        def name(self) -> str:
            return "controlled_supply"

        def run(self, ctx: TaskContext) -> TaskResult:
            attempt["count"] += 1
            if ctx.update_frame_callback is not None:
                ctx.update_frame_callback(ctrl.capture(), [], "supply_combat_report")
            entered.set()
            mode = attempt["count"]
            if mode == 1:
                # Wait until runner.stop() triggers cancellation.
                while not ctx.stop_event.is_set():
                    time.sleep(0.01)
                ctx.check_cancelled()
            if mode == 2:
                return TaskResult(outcome=TaskOutcome.HEALER_PAUSED, summary="needs intervention")
            return TaskResult(outcome=TaskOutcome.SUCCESS, summary="resumed and finished")

    runner = TaskRunner(
        context_factory=ctx_factory,
        event_bus=event_bus,
        emergency_stop=emergency_stop,
        task_builders={"supply": lambda _req: _ControlledTask()},
    )
    req = SupplyStageConfig(resource_type="combat_report", target_runs=1)

    # 1. Start and reject concurrent second start.
    runner.start(req)
    assert entered.wait(timeout=2.0)
    assert runner.get_status_snapshot().status == TaskStatus.RUNNING
    with pytest.raises(RuntimeError):
        runner.start(req)

    # Verify thread-safe latest frame snapshot.
    frame, anns, page_id = runner.get_latest_frame()
    assert frame is not None and frame.shape == (1080, 1920, 3)
    assert anns == []
    assert page_id == "supply_combat_report"

    # 2. stop() interrupts via emergency stop, transitions to IDLE, and resets latch.
    runner.stop(wait_timeout_sec=2.0)
    snap_after_stop = runner.get_status_snapshot()
    assert snap_after_stop.status == TaskStatus.IDLE
    assert snap_after_stop.last_result is not None
    assert snap_after_stop.last_result.outcome == TaskOutcome.EMERGENCY_STOP
    assert emergency_stop.is_triggered is False

    # 3. Second start pauses for intervention (HEALER_PAUSED -> PAUSED_NEEDS_INTERVENTION).
    runner.start(req)
    res_paused = runner.wait_until_idle(timeout=2.0)
    assert res_paused is not None and res_paused.outcome == TaskOutcome.HEALER_PAUSED
    assert runner.get_status_snapshot().status == TaskStatus.PAUSED_NEEDS_INTERVENTION
    assert emergency_stop.is_triggered is False  # Reset on new start.

    # 4. resume() re-launches the last TaskRequest from top-level start and finishes SUCCESS -> IDLE.
    runner.resume()
    res_done = runner.wait_until_idle(timeout=2.0)
    assert res_done is not None and res_done.outcome == TaskOutcome.SUCCESS
    assert runner.get_status_snapshot().status == TaskStatus.IDLE
    assert attempt["count"] == 3


def test_supply_stage_refuses_blind_click_on_unrecognized_sweep_modal(tmp_path: Path) -> None:
    ui = _make_supply_ui(tmp_path)
    tpl_dir, _, _ = _make_templates(tmp_path, ui)
    sweep_rect = Rect(x=1220, y=890, w=180, h=70)

    scenario = MockScenario(
        name="unrecognized_sweep_modal",
        initial_state="stage_screen",
        counters={"stamina": 100},
        states={
            "stage_screen": MockState(
                id="stage_screen",
                transitions=[
                    MockTransition(trigger="click", rect=sweep_rect, next_state="unknown_modal")
                ],
            ),
            "unknown_modal": MockState(id="unknown_modal"),
        },
    )
    state_codes = {"stage_screen": 61, "unknown_modal": 62}

    def frame_provider(state: str, counters: dict[str, int]) -> np.ndarray:
        del counters
        frame = make_canvas(bg_bgr=(state_codes[state], 24, 30))
        if state == "stage_screen":
            draw_button(frame, sweep_rect, (60, 140, 80), "SWEEP")
        return frame

    ctrl = ScenarioMockController(scenario=scenario, frame_provider=frame_provider)
    ocr = _make_region_aware_ocr(
        {61: [("作战报告", Rect(x=60, y=40, w=180, h=40))], 62: []},
        ctrl.counters,
        ui.stamina_roi,
        ui.stage_cost_roi,
        stage_cost=20,
    )
    event_bus = EventBus()
    matcher = TemplateMatcher(tpl_dir, event_bus=event_bus)
    healer = DeterministicHealer(
        popups=[],
        matcher=matcher,
        ocr=ocr,
        controller=ctrl,
        snapshot_dir=tmp_path / "snaps",
        event_bus=event_bus,
        max_failures_before_pause=1,
    )
    page_graph = PageGraph(
        pages=_make_supply_pages(Rect(x=300, y=300, w=260, h=120)),
        matcher=matcher,
        ocr=ocr,
        controller=ctrl,
        healer=healer,
        event_bus=event_bus,
        step_sleep_fn=lambda _s: None,
    )
    ctx = TaskContext(
        controller=ctrl,
        matcher=matcher,
        ocr=ocr,
        page_graph=page_graph,
        healer=healer,
        safety=SafetyPolicy(stamina_floor=0),
        event_bus=event_bus,
        stop_event=threading.Event(),
        sleep_fn=lambda _s: None,
    )

    task = SupplyStageTask(
        SupplyStageConfig(
            resource_type="combat_report",
            run_mode="sweep_preferred",
            target_runs=1,
            entry_mode="source_jump",
        ),
        ui=ui,
        poll_interval_sec=0.0,
    )
    result = task.run(ctx)

    assert result.outcome == TaskOutcome.HEALER_PAUSED
    assert result.metrics["runs_completed"] == 0
    assert result.metrics["stamina_spent"] == 0
    click_points = [a.point for a in ctrl.actions if a.kind == "click"]
    assert len(click_points) == 1  # Only clicked sweep; never blindly clicked (960, 920).
    assert ui.settlement_continue_point not in click_points
    assert any(ev.category == "supply.sweep_unrecognized" for ev in event_bus.recent())


def test_auto_battle_policy_reads_each_roi_at_most_once_per_tick(tmp_path: Path) -> None:
    battle_ui = AutoBattleUiConfig(
        auto_roi=Rect(x=1580, y=20, w=300, h=120),
        speed_roi=Rect(x=1400, y=20, w=180, h=120),
        settlement_title_roi=Rect(x=600, y=120, w=720, h=200),
        settlement_continue_roi=Rect(x=600, y=820, w=720, h=200),
        settlement_continue_point=Point(x=960, y=920),
    )
    roi_calls: list[Rect | None] = []

    class _CountingOcr(LocalOcrEngine):
        def read_boxes(self, frame: np.ndarray, roi: Rect | None = None) -> OcrResult:
            roi_calls.append(roi)
            if roi == battle_ui.auto_roi:
                return OcrResult(
                    boxes=[OcrBox(text="自律", box=Rect(x=1620, y=40, w=80, h=40), confidence=0.99)]
                )
            if roi == battle_ui.speed_roi:
                return OcrResult(
                    boxes=[OcrBox(text="1X", box=Rect(x=1440, y=40, w=60, h=40), confidence=0.99)]
                )
            return OcrResult(boxes=[])

    ocr = _CountingOcr(backend=lambda _img: [])
    ctrl = ScenarioMockController(
        scenario=MockScenario(
            name="ocr_count",
            initial_state="active",
            states={"active": MockState(id="active")},
        ),
        frame_provider=lambda _s, _c: make_canvas(bg_bgr=(10, 20, 30)),
    )
    event_bus = EventBus()
    matcher = TemplateMatcher(tmp_path, event_bus=event_bus)
    healer = DeterministicHealer(
        popups=[],
        matcher=matcher,
        ocr=ocr,
        controller=ctrl,
        snapshot_dir=tmp_path / "snaps",
        event_bus=event_bus,
    )
    page_graph = PageGraph(
        pages=[],
        matcher=matcher,
        ocr=ocr,
        controller=ctrl,
        healer=healer,
        event_bus=event_bus,
        step_sleep_fn=lambda _s: None,
    )
    ctx = TaskContext(
        controller=ctrl,
        matcher=matcher,
        ocr=ocr,
        page_graph=page_graph,
        healer=healer,
        safety=SafetyPolicy(),
        event_bus=event_bus,
        stop_event=threading.Event(),
        sleep_fn=lambda _s: None,
    )

    policy = AutoBattlePolicy(ui=battle_ui)
    step_result = policy.step(ctrl.capture(), ctx)

    assert step_result.value == "CONTINUE"
    # Every distinct ROI (including None for full-frame guardrail) must be read at most once.
    counts = {roi: roi_calls.count(roi) for roi in roi_calls}
    assert counts[None] == 1
    assert counts[battle_ui.settlement_title_roi] == 1
    assert counts[battle_ui.settlement_continue_roi] == 1
    assert counts[battle_ui.auto_roi] == 1
    assert counts[battle_ui.speed_roi] == 1
    assert all(count <= 1 for count in counts.values())
    assert len([a for a in ctrl.actions if a.kind == "click"]) == 2
