"""Unit tests for DollProgressionPlanner and TaskRunner integration."""

from __future__ import annotations

import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

import cv2
import numpy as np
import pytest

from exilium_pilot.core.events import EventBus
from exilium_pilot.driver.hotkey import GlobalEmergencyStop
from exilium_pilot.driver.mock import (
    MockScenario,
    MockState,
    ScenarioMockController,
)
from exilium_pilot.models.common import Point, Rect, TaskOutcome, TaskStatus
from exilium_pilot.models.config import SafetyPolicy
from exilium_pilot.models.tasks import (
    DollGoal,
    DollGoalStatus,
    DollProgressionConfig,
    SupplyStageConfig,
)
from exilium_pilot.models.vision import OcrBox, TemplateSpec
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
from exilium_pilot.tasks.doll_planner import DollProgressionPlanner, RefittingUiConfig
from exilium_pilot.tasks.runner import TaskRunner
from exilium_pilot.vision.matcher import TemplateMatcher
from exilium_pilot.vision.ocr import LocalOcrEngine
from tests.fixtures.synthetic import crop_template, draw_button, make_canvas


def _save_png(path: Path, image: np.ndarray) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    ok, encoded = cv2.imencode(".png", image)
    assert ok
    encoded.tofile(str(path))


def _make_refitting_ui() -> RefittingUiConfig:
    return RefittingUiConfig(
        doll_list_roi=Rect(x=40, y=140, w=320, h=860),
        doll_list_drag_start=Point(x=200, y=820),
        doll_list_drag_end=Point(x=200, y=280),
        max_scrolls=2,
        level_ratio_roi=Rect(x=1400, y=180, w=260, h=70),
        commander_cap_roi=Rect(x=1360, y=260, w=460, h=60),
        gold_owned_roi=Rect(x=1260, y=20, w=240, h=60),
        gold_needed_roi=Rect(x=1460, y=720, w=260, h=60),
        combat_report_ratio_roi=Rect(x=1400, y=480, w=320, h=70),
        breakthrough_mat_ratio_roi=Rect(x=1400, y=560, w=320, h=70),
        open_level_up_point=Point(x=1620, y=800),
        preview_max_level_point=Point(x=1660, y=420),
        confirm_level_up_button=TemplateSpec(
            name="refitting_confirm_level_up",
            path="refitting/btn_confirm_level_up.png",
            roi=Rect(x=1420, y=840, w=420, h=140),
            threshold=0.9,
        ),
        open_breakthrough_point=Point(x=1620, y=900),
        confirm_breakthrough_button=TemplateSpec(
            name="refitting_confirm_breakthrough",
            path="refitting/btn_confirm_breakthrough.png",
            roi=Rect(x=1420, y=840, w=420, h=140),
            threshold=0.9,
        ),
        missing_breakthrough_mat_point=Point(x=1480, y=595),
        source_jump_button=TemplateSpec(
            name="refitting_source_jump",
            path="refitting/btn_source_jump.png",
            roi=Rect(x=700, y=520, w=560, h=220),
            threshold=0.9,
        ),
    )


def _create_refitting_templates(tmp_path: Path, ui: RefittingUiConfig) -> Path:
    tpl_dir = tmp_path / "templates"
    lv_rect = Rect(x=1460, y=870, w=260, h=70)
    bt_rect = Rect(x=1460, y=870, w=260, h=70)

    lv_canvas = make_canvas(bg_bgr=(20, 24, 30))
    draw_button(lv_canvas, lv_rect, (50, 170, 90), "LEVEL UP")
    _save_png(tpl_dir / ui.confirm_level_up_button.path, crop_template(lv_canvas, lv_rect))

    bt_canvas = make_canvas(bg_bgr=(20, 24, 30))
    draw_button(bt_canvas, bt_rect, (60, 120, 210), "BREAK")
    _save_png(tpl_dir / ui.confirm_breakthrough_button.path, crop_template(bt_canvas, bt_rect))
    return tpl_dir


def _make_refitting_pages() -> list[PageSpec]:
    return [
        PageSpec(
            id="refitting_room",
            display_name="整备室",
            priority=20,
            anchors=AnchorGroup(items=[AnchorSpec(kind="ocr", ocr_text="整备室")]),
            transitions=[],
        ),
        PageSpec(
            id="refitting_level_up",
            display_name="人形升级",
            priority=30,
            anchors=AnchorGroup(items=[AnchorSpec(kind="ocr", ocr_text="升级界面")]),
            transitions=[
                TransitionSpec(
                    target="refitting_room",
                    cost=1.0,
                    wait_ms=0,
                    action=TransitionAction(kind="press_key", vk_code=0x1B),
                )
            ],
        ),
        PageSpec(
            id="refitting_breakthrough",
            display_name="人形突破",
            priority=30,
            anchors=AnchorGroup(items=[AnchorSpec(kind="ocr", ocr_text="突破界面")]),
            transitions=[
                TransitionSpec(
                    target="refitting_room",
                    cost=1.0,
                    wait_ms=0,
                    action=TransitionAction(kind="press_key", vk_code=0x1B),
                )
            ],
        ),
    ]


@dataclass
class _DollSim:
    name: str
    level: int
    cap: int
    commander_capped: bool = False
    gold_needed_lv: int = 10_000
    gold_needed_bt: int = 15_000
    report_text: str = "20/15"
    bt_mat_text: str = "10/10"
    next_cap: int = 40
    next_level_after_up: int | None = None
    listed: bool = True


@dataclass
class _RigState:
    dolls: dict[str, _DollSim]
    gold_owned: int = 200_000
    selected: str = ""
    mode: str = "room"  # "room", "level_up_open", "level_up_preview", "bt_preview", "source_popup"
    source_jump_text: str | None = "获取途径"
    danger_in_mode: str | None = None
    danger_text: str = "消耗坍塌晶条"
    gold_owned_unreadable: bool = False
    gold_needed_unreadable: bool = False
    dispatched_supplies: list[SupplyStageConfig] = field(default_factory=list)
    confirm_clicks: list[tuple[str, str]] = field(default_factory=list)
    source_jump_clicks: int = 0


def _build_harness(
    tmp_path: Path,
    ui: RefittingUiConfig,
    rig: _RigState,
    *,
    safety: SafetyPolicy | None = None,
) -> tuple[TaskContext, ScenarioMockController, EventBus]:
    tpl_dir = _create_refitting_templates(tmp_path, ui)
    confirm_rect = Rect(x=1460, y=870, w=260, h=70)
    source_jump_rect = Rect(x=840, y=580, w=240, h=80)

    doll_rects = {
        name: Rect(x=60, y=180 + idx * 100, w=240, h=60) for idx, name in enumerate(rig.dolls)
    }

    class _DynamicController(ScenarioMockController):
        def capture(self) -> np.ndarray:
            frame = make_canvas(bg_bgr=(15, 24, 30))
            if rig.mode == "level_up_preview":
                draw_button(frame, confirm_rect, (50, 170, 90), "LEVEL UP")
            elif rig.mode == "bt_preview":
                draw_button(frame, confirm_rect, (60, 120, 210), "BREAK")
            return frame

        def press_key(self, vk_code: int) -> None:
            super().press_key(vk_code)
            if vk_code == 0x1B and rig.mode in ("level_up_open", "level_up_preview", "bt_preview"):
                rig.mode = "room"

        def click(self, pt: Point, *, jitter_px: int = 4) -> None:
            super().click(pt, jitter_px=jitter_px)
            if rig.mode == "room":
                for name, rect in doll_rects.items():
                    if rig.dolls[name].listed and rect.contains(pt):
                        rig.selected = name
                        return
                if (
                    abs(pt.x - ui.open_level_up_point.x) <= 5
                    and abs(pt.y - ui.open_level_up_point.y) <= 5
                ):
                    rig.mode = "level_up_open"
                    return
                if (
                    abs(pt.x - ui.open_breakthrough_point.x) <= 5
                    and abs(pt.y - ui.open_breakthrough_point.y) <= 5
                ):
                    rig.mode = "bt_preview"
                    return
            elif rig.mode == "level_up_open":
                if (
                    abs(pt.x - ui.preview_max_level_point.x) <= 5
                    and abs(pt.y - ui.preview_max_level_point.y) <= 5
                ):
                    rig.mode = "level_up_preview"
                    return
            elif rig.mode == "level_up_preview":
                if confirm_rect.contains(pt):
                    doll = rig.dolls[rig.selected]
                    rig.confirm_clicks.append(("level_up", doll.name))
                    rig.gold_owned = max(0, rig.gold_owned - doll.gold_needed_lv)
                    doll.level = (
                        doll.next_level_after_up
                        if doll.next_level_after_up is not None
                        else doll.cap
                    )
                    rig.mode = "room"
                    return
            elif rig.mode == "bt_preview":
                if confirm_rect.contains(pt):
                    doll = rig.dolls[rig.selected]
                    rig.confirm_clicks.append(("breakthrough", doll.name))
                    rig.gold_owned = max(0, rig.gold_owned - doll.gold_needed_bt)
                    doll.cap = doll.next_cap
                    rig.mode = "room"
                    return
                if (
                    abs(pt.x - ui.missing_breakthrough_mat_point.x) <= 5
                    and abs(pt.y - ui.missing_breakthrough_mat_point.y) <= 5
                ):
                    rig.mode = "source_popup"
                    return
            elif rig.mode == "source_popup" and source_jump_rect.contains(pt):
                rig.source_jump_clicks += 1
                rig.mode = "room"
                return

    ctrl = _DynamicController(
        scenario=MockScenario(
            name="refitting_sim",
            initial_state="refitting",
            states={"refitting": MockState(id="refitting")},
        ),
        frame_provider=lambda _s, _c: make_canvas(bg_bgr=(15, 24, 30)),
    )

    def _box(text: str, rect: Rect) -> OcrBox:
        return OcrBox(text=text, box=rect, confidence=0.99)

    def ocr_backend(crop: np.ndarray) -> list[OcrBox]:
        h, w = crop.shape[:2]
        if h >= 1000 and w >= 1900:
            if rig.mode in ("level_up_open", "level_up_preview"):
                boxes = [_box("升级界面", Rect(x=60, y=40, w=160, h=40))]
            elif rig.mode == "bt_preview":
                boxes = [_box("突破界面", Rect(x=60, y=40, w=160, h=40))]
            else:
                boxes = [_box("整备室", Rect(x=60, y=40, w=160, h=40))]
            if rig.danger_in_mode is not None and rig.mode == rig.danger_in_mode:
                boxes.append(_box(rig.danger_text, Rect(x=640, y=400, w=420, h=60)))
            return boxes

        doll = rig.dolls.get(rig.selected) if rig.selected else None
        if (w, h) == (ui.doll_list_roi.w, ui.doll_list_roi.h):
            return [
                _box(
                    d.name,
                    Rect(
                        x=doll_rects[d.name].x - ui.doll_list_roi.x,
                        y=doll_rects[d.name].y - ui.doll_list_roi.y,
                        w=doll_rects[d.name].w,
                        h=doll_rects[d.name].h,
                    ),
                )
                for d in rig.dolls.values()
                if d.listed
            ]
        if doll is None:
            return []
        if (w, h) == (ui.level_ratio_roi.w, ui.level_ratio_roi.h):
            return [_box(f"{doll.level}/{doll.cap}", Rect(x=10, y=10, w=120, h=30))]
        if (w, h) == (ui.commander_cap_roi.w, ui.commander_cap_roi.h):
            return (
                [_box("指挥官等级不足", Rect(x=10, y=10, w=200, h=30))]
                if doll.commander_capped
                else []
            )
        if (w, h) == (ui.gold_owned_roi.w, ui.gold_owned_roi.h):
            if rig.gold_owned_unreadable:
                return []
            return [_box(f"{rig.gold_owned:,}", Rect(x=10, y=10, w=150, h=30))]
        if (w, h) == (ui.gold_needed_roi.w, ui.gold_needed_roi.h):
            if rig.gold_needed_unreadable:
                return []
            needed = doll.gold_needed_bt if rig.mode == "bt_preview" else doll.gold_needed_lv
            return [_box(f"{needed:,}", Rect(x=10, y=10, w=150, h=30))]
        if (w, h) == (ui.combat_report_ratio_roi.w, ui.combat_report_ratio_roi.h):
            text = doll.bt_mat_text if rig.mode == "bt_preview" else doll.report_text
            return [_box(text, Rect(x=10, y=10, w=120, h=30))]
        if (w, h) == (ui.source_jump_button.roi.w, ui.source_jump_button.roi.h):
            if rig.mode == "source_popup" and rig.source_jump_text is not None:
                return [
                    _box(
                        rig.source_jump_text,
                        Rect(
                            x=source_jump_rect.x - ui.source_jump_button.roi.x,
                            y=source_jump_rect.y - ui.source_jump_button.roi.y,
                            w=source_jump_rect.w,
                            h=source_jump_rect.h,
                        ),
                    )
                ]
            return []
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
        pages=_make_refitting_pages(),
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
        safety=safety or SafetyPolicy(),
        event_bus=event_bus,
        stop_event=threading.Event(),
        sleep_fn=lambda _s: None,
    )
    return ctx, ctrl, event_bus


def _make_fake_supply_factory(
    rig: _RigState,
    handler: Callable[[SupplyStageConfig], TaskResult],
) -> Callable[[SupplyStageConfig], BaseTask]:
    class _FakeSupplyTask(BaseTask):
        def __init__(self, supply_cfg: SupplyStageConfig) -> None:
            self._cfg = supply_cfg

        @property
        def name(self) -> str:
            return f"supply:{self._cfg.resource_type}"

        def run(self, ctx: TaskContext) -> TaskResult:
            del ctx
            rig.dispatched_supplies.append(self._cfg)
            rig.mode = "room"
            return handler(self._cfg)

    return _FakeSupplyTask


def test_planner_levels_doll_and_breaks_through_when_materials_ready(tmp_path: Path) -> None:
    ui = _make_refitting_ui()
    rig = _RigState(
        dolls={
            "托洛洛": _DollSim(
                name="托洛洛",
                level=28,
                cap=30,
                next_cap=40,
                next_level_after_up=35,
            )
        }
    )
    # First level-up goes 28 -> 30; after breakthrough (cap 40) second level-up goes 30 -> 35.
    rig.dolls["托洛洛"].next_level_after_up = None

    ctx, _, _ = _build_harness(tmp_path, ui, rig, safety=SafetyPolicy(min_gold_reserve=50_000))

    # Override level-up click behavior: 28->30 first, then 30->35 after cap reaches 40.
    orig_click = ctx.controller.click

    def tracked_click(pt: Point, *, jitter_px: int = 4) -> None:
        if rig.mode == "level_up_preview" and rig.dolls["托洛洛"].cap == 40:
            rig.dolls["托洛洛"].next_level_after_up = 35
        orig_click(pt, jitter_px=jitter_px)

    ctx.controller.click = tracked_click  # type: ignore[method-assign]

    planner = DollProgressionPlanner(
        DollProgressionConfig(
            goals=[DollGoal(doll_name="托洛洛", target_level=35, allow_breakthrough=True)],
            batch_runs=3,
        ),
        ui=ui,
        supply_task_factory=_make_fake_supply_factory(
            rig, lambda _c: TaskResult(outcome=TaskOutcome.SUCCESS, summary="unexpected")
        ),
    )
    result = planner.run(ctx)

    assert result.outcome == TaskOutcome.SUCCESS
    assert rig.dispatched_supplies == []
    assert rig.confirm_clicks == [
        ("level_up", "托洛洛"),
        ("breakthrough", "托洛洛"),
        ("level_up", "托洛洛"),
    ]
    assert result.metrics["completed_count"] == 1
    assert result.metrics["blocked_count"] == 0
    assert result.metrics["total_farm_cycles"] == 0
    goal_report = result.metrics["goals"][0]
    assert goal_report["status"] == DollGoalStatus.DONE
    assert goal_report["current_level"] == 35
    assert goal_report["level_cap"] == 40


def test_planner_farms_combat_report_on_shortfall_then_upgrades(tmp_path: Path) -> None:
    ui = _make_refitting_ui()
    rig = _RigState(
        dolls={
            "琼玖": _DollSim(
                name="琼玖",
                level=25,
                cap=30,
                report_text="0/15",
            )
        }
    )
    ctx, _, _ = _build_harness(tmp_path, ui, rig)

    def handle_supply(cfg: SupplyStageConfig) -> TaskResult:
        if cfg.resource_type == "combat_report":
            rig.dolls["琼玖"].report_text = "30/15"
        return TaskResult(outcome=TaskOutcome.SUCCESS, summary="farmed")

    planner = DollProgressionPlanner(
        DollProgressionConfig(
            goals=[DollGoal(doll_name="琼玖", target_level=30, allow_breakthrough=False)],
            batch_runs=4,
        ),
        ui=ui,
        supply_task_factory=_make_fake_supply_factory(rig, handle_supply),
    )
    result = planner.run(ctx)

    assert result.outcome == TaskOutcome.SUCCESS
    assert len(rig.dispatched_supplies) == 1
    assert rig.dispatched_supplies[0].resource_type == "combat_report"
    assert rig.dispatched_supplies[0].target_runs == 4
    assert rig.dispatched_supplies[0].entry_mode == "supply_hub"
    assert rig.confirm_clicks == [("level_up", "琼玖")]
    assert result.metrics["total_farm_cycles"] == 1
    assert result.metrics["goals"][0]["status"] == DollGoalStatus.DONE
    assert result.metrics["goals"][0]["farm_cycles"] == 1


def test_planner_gold_reserve_guardrail_farms_gold_or_blocks(tmp_path: Path) -> None:
    ui = _make_refitting_ui()

    # Case A: allow_auto_farm=True -> farms sardis_gold first, then upgrades.
    rig_farm = _RigState(
        dolls={"克罗丽科": _DollSim(name="克罗丽科", level=20, cap=30, gold_needed_lv=20_000)},
        gold_owned=60_000,
    )
    ctx_farm, _, _ = _build_harness(
        tmp_path / "farm",
        ui,
        rig_farm,
        safety=SafetyPolicy(min_gold_reserve=50_000, allow_auto_farm=True),
    )

    def handle_gold(cfg: SupplyStageConfig) -> TaskResult:
        assert cfg.resource_type == "sardis_gold"
        rig_farm.gold_owned += 60_000
        return TaskResult(outcome=TaskOutcome.SUCCESS, summary="gold farmed")

    planner_farm = DollProgressionPlanner(
        DollProgressionConfig(
            goals=[DollGoal(doll_name="克罗丽科", target_level=30)],
            batch_runs=2,
        ),
        ui=ui,
        supply_task_factory=_make_fake_supply_factory(rig_farm, handle_gold),
    )
    res_farm = planner_farm.run(ctx_farm)

    assert res_farm.outcome == TaskOutcome.SUCCESS
    assert len(rig_farm.dispatched_supplies) == 1
    assert rig_farm.dispatched_supplies[0].resource_type == "sardis_gold"
    assert rig_farm.dispatched_supplies[0].entry_mode == "supply_hub"
    assert rig_farm.confirm_clicks == [("level_up", "克罗丽科")]
    assert rig_farm.gold_owned >= 50_000

    # Case B: allow_auto_farm=False -> blocks doll 1 with GOLD_RESERVE_GUARDRAIL and continues.
    rig_block = _RigState(
        dolls={
            "克罗丽科": _DollSim(name="克罗丽科", level=20, cap=30, gold_needed_lv=20_000),
            "纳美西丝": _DollSim(name="纳美西丝", level=30, cap=30),
        },
        gold_owned=60_000,
    )
    ctx_block, _, _ = _build_harness(
        tmp_path / "block",
        ui,
        rig_block,
        safety=SafetyPolicy(min_gold_reserve=50_000, allow_auto_farm=False),
    )
    planner_block = DollProgressionPlanner(
        DollProgressionConfig(
            goals=[
                DollGoal(doll_name="克罗丽科", target_level=30),
                DollGoal(doll_name="纳美西丝", target_level=30),
            ]
        ),
        ui=ui,
        supply_task_factory=_make_fake_supply_factory(
            rig_block, lambda _c: TaskResult(outcome=TaskOutcome.SUCCESS, summary="unexpected")
        ),
    )
    res_block = planner_block.run(ctx_block)

    assert res_block.outcome == TaskOutcome.PARTIAL_BLOCKED
    assert rig_block.dispatched_supplies == []
    assert rig_block.confirm_clicks == []
    assert res_block.metrics["goals"][0]["status"] == DollGoalStatus.BLOCKED
    assert res_block.metrics["goals"][0]["reason"] == "GOLD_RESERVE_GUARDRAIL"
    assert res_block.metrics["goals"][1]["status"] == DollGoalStatus.DONE
    assert res_block.metrics["completed_count"] == 1
    assert res_block.metrics["blocked_count"] == 1


@pytest.mark.parametrize(
    ("source_jump_text", "expected_entry", "expected_jump_clicks"),
    [
        ("获取途径", "source_jump", 1),
        ("前往", "source_jump", 1),
        (None, "supply_hub", 0),
    ],
)
def test_planner_breakthrough_uses_source_jump_then_falls_back(
    tmp_path: Path,
    source_jump_text: str | None,
    expected_entry: str,
    expected_jump_clicks: int,
) -> None:
    ui = _make_refitting_ui()
    rig = _RigState(
        dolls={
            "闪电": _DollSim(
                name="闪电",
                level=30,
                cap=30,
                bt_mat_text="2/10",
                next_cap=40,
            )
        },
        source_jump_text=source_jump_text,
    )
    ctx, _, _ = _build_harness(tmp_path, ui, rig)

    def handle_supply(cfg: SupplyStageConfig) -> TaskResult:
        rig.dolls["闪电"].bt_mat_text = "12/10"
        return TaskResult(outcome=TaskOutcome.SUCCESS, summary="bt mat farmed")

    planner = DollProgressionPlanner(
        DollProgressionConfig(
            goals=[DollGoal(doll_name="闪电", target_level=35, allow_breakthrough=True)],
            batch_runs=3,
        ),
        ui=ui,
        supply_task_factory=_make_fake_supply_factory(rig, handle_supply),
    )
    # Complete immediately after breakthrough reaches cap 40 by simulating level 35.
    orig_click = ctx.controller.click

    def finish_after_bt(pt: Point, *, jitter_px: int = 4) -> None:
        was_bt = rig.mode == "bt_preview"
        orig_click(pt, jitter_px=jitter_px)
        if was_bt and rig.dolls["闪电"].cap == 40:
            rig.dolls["闪电"].level = 35

    ctx.controller.click = finish_after_bt  # type: ignore[method-assign]

    result = planner.run(ctx)

    assert result.outcome == TaskOutcome.SUCCESS
    assert len(rig.dispatched_supplies) == 1
    assert rig.dispatched_supplies[0].resource_type == "breakthrough_mat"
    assert rig.dispatched_supplies[0].entry_mode == expected_entry
    assert rig.source_jump_clicks == expected_jump_clicks
    assert rig.confirm_clicks == [("breakthrough", "闪电")]


@pytest.mark.parametrize("danger_phase", ["level_up_preview", "source_popup", "farming"])
def test_planner_aborts_immediately_on_collapse_piece_modal(
    tmp_path: Path,
    danger_phase: str,
) -> None:
    ui = _make_refitting_ui()
    rig = _RigState(
        dolls={
            "塞布丽娜": _DollSim(
                name="塞布丽娜",
                level=30 if danger_phase == "source_popup" else 25,
                cap=30,
                report_text="0/15" if danger_phase == "farming" else "20/15",
                bt_mat_text="0/10" if danger_phase == "source_popup" else "10/10",
            ),
            "维普蕾": _DollSim(name="维普蕾", level=20, cap=30),
        },
        danger_in_mode=danger_phase if danger_phase != "farming" else None,
    )
    ctx, _, _ = _build_harness(tmp_path, ui, rig)

    def handle_supply(_cfg: SupplyStageConfig) -> TaskResult:
        if danger_phase == "farming":
            return TaskResult(
                outcome=TaskOutcome.HARD_GUARDRAIL_COLLAPSE_PIECES,
                summary="collapse pieces detected during supply run",
            )
        return TaskResult(outcome=TaskOutcome.SUCCESS, summary="unexpected")

    planner = DollProgressionPlanner(
        DollProgressionConfig(
            goals=[
                DollGoal(doll_name="塞布丽娜", target_level=35, allow_breakthrough=True),
                DollGoal(doll_name="维普蕾", target_level=30, allow_breakthrough=True),
            ]
        ),
        ui=ui,
        supply_task_factory=_make_fake_supply_factory(rig, handle_supply),
    )
    result = planner.run(ctx)

    assert result.outcome == TaskOutcome.HARD_GUARDRAIL_COLLAPSE_PIECES
    assert rig.confirm_clicks == []
    assert len(result.metrics["goals"]) == 1  # Aborted before touching second doll.


def test_planner_skips_local_blockers_and_halts_on_global_stamina_empty(tmp_path: Path) -> None:
    ui = _make_refitting_ui()

    # Part 1: Local blockers mark individual goal and continue to the remaining dolls.
    rig_local = _RigState(
        dolls={
            "Missing": _DollSim(name="Missing", level=10, cap=30, listed=False),
            "NoBreak": _DollSim(name="NoBreak", level=30, cap=30),
            "CapHit": _DollSim(name="CapHit", level=30, cap=30, commander_capped=True),
            "MaxFarm": _DollSim(name="MaxFarm", level=20, cap=30, report_text="0/15"),
            "Ready": _DollSim(name="Ready", level=40, cap=40),
        }
    )
    ctx_local, _, _ = _build_harness(
        tmp_path / "local",
        ui,
        rig_local,
        safety=SafetyPolicy(max_farm_cycles_per_goal=2, allow_auto_farm=True),
    )
    planner_local = DollProgressionPlanner(
        DollProgressionConfig(
            goals=[
                DollGoal(doll_name="Missing", target_level=30),
                DollGoal(doll_name="NoBreak", target_level=35, allow_breakthrough=False),
                DollGoal(doll_name="CapHit", target_level=35, allow_breakthrough=True),
                DollGoal(doll_name="MaxFarm", target_level=30, allow_breakthrough=False),
                DollGoal(doll_name="Ready", target_level=40),
            ]
        ),
        ui=ui,
        supply_task_factory=_make_fake_supply_factory(
            rig_local, lambda _c: TaskResult(outcome=TaskOutcome.SUCCESS, summary="not enough")
        ),
    )
    res_local = planner_local.run(ctx_local)

    assert res_local.outcome == TaskOutcome.PARTIAL_BLOCKED
    by_name = {g["doll_name"]: g for g in res_local.metrics["goals"]}
    assert by_name["Missing"]["status"] == DollGoalStatus.BLOCKED
    assert by_name["Missing"]["reason"] == "DOLL_NOT_FOUND"
    assert by_name["NoBreak"]["status"] == DollGoalStatus.SKIPPED
    assert by_name["NoBreak"]["reason"] == "BREAKTHROUGH_DISABLED"
    assert by_name["CapHit"]["status"] == DollGoalStatus.BLOCKED
    assert by_name["CapHit"]["reason"] == "COMMANDER_LEVEL_CAP"
    assert by_name["MaxFarm"]["status"] == DollGoalStatus.BLOCKED
    assert by_name["MaxFarm"]["reason"] == "MAX_FARM_CYCLES_REACHED"
    assert by_name["MaxFarm"]["farm_cycles"] == 2
    assert by_name["Ready"]["status"] == DollGoalStatus.DONE
    assert res_local.metrics["completed_count"] == 1
    assert res_local.metrics["blocked_count"] == 3
    assert res_local.metrics["total_farm_cycles"] == 2

    # Part 2: Global STAMINA_EXHAUSTED halts the entire queue immediately.
    rig_global = _RigState(
        dolls={
            "NeedFarm": _DollSim(name="NeedFarm", level=20, cap=30, report_text="0/15"),
            "NeverReached": _DollSim(name="NeverReached", level=40, cap=40),
        }
    )
    ctx_global, _, _ = _build_harness(tmp_path / "global", ui, rig_global)
    planner_global = DollProgressionPlanner(
        DollProgressionConfig(
            goals=[
                DollGoal(doll_name="NeedFarm", target_level=30),
                DollGoal(doll_name="NeverReached", target_level=40),
            ]
        ),
        ui=ui,
        supply_task_factory=_make_fake_supply_factory(
            rig_global,
            lambda _c: TaskResult(
                outcome=TaskOutcome.STAMINA_EXHAUSTED,
                summary="out of stamina",
            ),
        ),
    )
    res_global = planner_global.run(ctx_global)

    assert res_global.outcome == TaskOutcome.STAMINA_EXHAUSTED
    assert len(res_global.metrics["goals"]) == 1
    assert res_global.metrics["goals"][0]["doll_name"] == "NeedFarm"


def test_task_runner_dispatches_doll_progression_request(tmp_path: Path) -> None:
    ui = _make_refitting_ui()
    rig = _RigState(dolls={"夏克里": _DollSim(name="夏克里", level=40, cap=40)})
    ctx, _, event_bus = _build_harness(tmp_path, ui, rig)
    emergency_stop = GlobalEmergencyStop(key_state_fn=lambda _vk: 0)

    req = DollProgressionConfig(goals=[DollGoal(doll_name="夏克里", target_level=40)])

    # Inject ROI-aligned OCR matching default RefittingUiConfig so TaskRunner itself
    # constructs DollProgressionPlanner with no custom task_builders.
    default_ui = RefittingUiConfig()

    def default_ocr_backend(crop: np.ndarray) -> list[OcrBox]:
        h, w = crop.shape[:2]
        if h >= 1000 and w >= 1900:
            return [OcrBox(text="整备室", box=Rect(x=60, y=40, w=160, h=40), confidence=0.99)]
        if (w, h) == (default_ui.doll_list_roi.w, default_ui.doll_list_roi.h):
            return [OcrBox(text="夏克里", box=Rect(x=20, y=20, w=200, h=50), confidence=0.99)]
        if (w, h) == (default_ui.level_ratio_roi.w, default_ui.level_ratio_roi.h):
            return [OcrBox(text="40/40", box=Rect(x=10, y=10, w=120, h=30), confidence=0.99)]
        return []

    default_ocr = LocalOcrEngine(backend=default_ocr_backend)
    default_healer = DeterministicHealer(
        popups=[],
        matcher=ctx.matcher,
        ocr=default_ocr,
        controller=ctx.controller,
        snapshot_dir=tmp_path / "snaps2",
        event_bus=event_bus,
    )
    default_graph = PageGraph(
        pages=_make_refitting_pages(),
        matcher=ctx.matcher,
        ocr=default_ocr,
        controller=ctx.controller,
        healer=default_healer,
        event_bus=event_bus,
        step_sleep_fn=lambda _s: None,
    )
    runner_default = TaskRunner(
        context_factory=lambda stop_ev: TaskContext(
            controller=ctx.controller,
            matcher=ctx.matcher,
            ocr=default_ocr,
            page_graph=default_graph,
            healer=default_healer,
            safety=SafetyPolicy(),
            event_bus=event_bus,
            stop_event=stop_ev,
            sleep_fn=lambda _s: None,
        ),
        event_bus=event_bus,
        emergency_stop=emergency_stop,
    )

    runner_default.start(req)
    result = runner_default.wait_until_idle(timeout=2.0)

    assert result is not None
    assert result.outcome == TaskOutcome.SUCCESS
    assert result.metrics["completed_count"] == 1
    assert result.metrics["goals"][0]["status"] == DollGoalStatus.DONE
    assert runner_default.get_status_snapshot().status == TaskStatus.IDLE


@pytest.mark.parametrize(
    ("gold_owned", "min_reserve", "owned_unreadable", "needed_unreadable"),
    [
        (200_000, 50_000, False, True),
        (0, 0, True, False),
    ],
)
def test_planner_fails_closed_when_gold_ocr_unreadable(
    tmp_path: Path,
    gold_owned: int,
    min_reserve: int,
    owned_unreadable: bool,
    needed_unreadable: bool,
) -> None:
    ui = _make_refitting_ui()
    rig = _RigState(
        dolls={
            "克罗丽科": _DollSim(name="克罗丽科", level=20, cap=30, gold_needed_lv=20_000),
            "纳美西丝": _DollSim(name="纳美西丝", level=30, cap=30),
        },
        gold_owned=gold_owned,
        gold_owned_unreadable=owned_unreadable,
        gold_needed_unreadable=needed_unreadable,
    )
    ctx, _, _ = _build_harness(
        tmp_path,
        ui,
        rig,
        safety=SafetyPolicy(min_gold_reserve=min_reserve, allow_auto_farm=True),
    )
    planner = DollProgressionPlanner(
        DollProgressionConfig(
            goals=[
                DollGoal(doll_name="克罗丽科", target_level=30),
                DollGoal(doll_name="纳美西丝", target_level=30),
            ]
        ),
        ui=ui,
        supply_task_factory=_make_fake_supply_factory(
            rig, lambda _c: TaskResult(outcome=TaskOutcome.SUCCESS, summary="unexpected")
        ),
    )
    result = planner.run(ctx)

    assert result.outcome == TaskOutcome.PARTIAL_BLOCKED
    assert rig.confirm_clicks == []
    assert rig.dispatched_supplies == []
    assert result.metrics["goals"][0]["status"] == DollGoalStatus.BLOCKED
    assert result.metrics["goals"][0]["reason"] == "GOLD_UNREADABLE"
    assert result.metrics["goals"][1]["status"] == DollGoalStatus.DONE


def test_planner_waits_ui_settle_after_clicks_and_drags(tmp_path: Path) -> None:
    ui = _make_refitting_ui()
    rig = _RigState(
        dolls={
            "Missing": _DollSim(name="Missing", level=10, cap=30, listed=False),
            "托洛洛": _DollSim(name="托洛洛", level=28, cap=30, next_cap=40),
            "闪电": _DollSim(name="闪电", level=30, cap=30, bt_mat_text="2/10", next_cap=40),
        },
        source_jump_text="获取途径",
    )
    ctx, _, _ = _build_harness(tmp_path, ui, rig)

    timeline: list[tuple[str, float | None]] = []
    orig_click = ctx.controller.click
    orig_drag = ctx.controller.drag

    def tracked_click(pt: Point, *, jitter_px: int = 4) -> None:
        timeline.append(("click", None))
        orig_click(pt, jitter_px=jitter_px)

    def tracked_drag(start: Point, end: Point, duration_ms: int = 450) -> None:
        timeline.append(("drag", None))
        orig_drag(start, end, duration_ms=duration_ms)

    def finish_bt_supply(cfg: SupplyStageConfig) -> TaskResult:
        rig.dolls["闪电"].bt_mat_text = "12/10"
        return TaskResult(outcome=TaskOutcome.SUCCESS, summary="farmed")

    ctx.controller.click = tracked_click  # type: ignore[method-assign]
    ctx.controller.drag = tracked_drag  # type: ignore[method-assign]
    ctx.sleep_fn = lambda sec: timeline.append(("sleep", sec))

    orig_click_for_bt = tracked_click

    def tracked_click_with_bt(pt: Point, *, jitter_px: int = 4) -> None:
        was_bt = rig.mode == "bt_preview"
        orig_click_for_bt(pt, jitter_px=jitter_px)
        if was_bt and rig.selected == "闪电" and rig.dolls["闪电"].cap == 40:
            rig.dolls["闪电"].level = 35

    ctx.controller.click = tracked_click_with_bt  # type: ignore[method-assign]

    planner = DollProgressionPlanner(
        DollProgressionConfig(
            goals=[
                DollGoal(doll_name="Missing", target_level=30),
                DollGoal(doll_name="托洛洛", target_level=30, allow_breakthrough=False),
                DollGoal(doll_name="闪电", target_level=35, allow_breakthrough=True),
            ]
        ),
        ui=ui,
        supply_task_factory=_make_fake_supply_factory(rig, finish_bt_supply),
        ui_settle_sec=0.35,
    )
    result = planner.run(ctx)

    assert result.outcome == TaskOutcome.PARTIAL_BLOCKED
    action_indices = [i for i, (kind, _) in enumerate(timeline) if kind in ("click", "drag")]
    assert any(kind == "drag" for kind, _ in timeline)
    assert len(action_indices) >= 9
    for idx in action_indices:
        assert idx + 1 < len(timeline)
        assert timeline[idx + 1] == ("sleep", 0.35)


def test_planner_step_level_up_fresh_confirm_guard_esc_and_unreadable_materials(
    tmp_path: Path,
) -> None:
    # 1. Configured step_level_up_point clicks target_level - current_level times.
    step_pt = Point(x=1700, y=500)
    ui_step = _make_refitting_ui().model_copy(update={"step_level_up_point": step_pt})
    rig_step = _RigState(
        dolls={"托洛洛": _DollSim(name="托洛洛", level=25, cap=30, next_level_after_up=28)}
    )
    ctx_step, _, _ = _build_harness(tmp_path / "step", ui_step, rig_step)
    progress_updates: list[dict[str, object]] = []
    ctx_step.update_progress_callback = progress_updates.append
    step_clicks = 0
    orig_click_step = ctx_step.controller.click

    def track_step_click(pt: Point, *, jitter_px: int = 4) -> None:
        nonlocal step_clicks
        if rig_step.mode == "level_up_open" and pt == step_pt:
            step_clicks += 1
            if step_clicks == 3:
                rig_step.mode = "level_up_preview"
            return
        orig_click_step(pt, jitter_px=jitter_px)

    ctx_step.controller.click = track_step_click  # type: ignore[method-assign]
    res_step = DollProgressionPlanner(
        DollProgressionConfig(
            goals=[DollGoal(doll_name="托洛洛", target_level=28, allow_breakthrough=False)]
        ),
        ui=ui_step,
        supply_task_factory=_make_fake_supply_factory(
            rig_step, lambda _c: TaskResult(outcome=TaskOutcome.SUCCESS, summary="unexpected")
        ),
    ).run(ctx_step)
    assert res_step.outcome == TaskOutcome.SUCCESS
    assert step_clicks == 3
    assert any(u.get("active_doll") == "托洛洛" for u in progress_updates)
    assert progress_updates[-1]["active_doll"] is None

    # 2. Missing step_level_up_point emits planner.level_cap_preview WARNING.
    ui_warn = _make_refitting_ui()
    rig_warn = _RigState(
        dolls={"琼玖": _DollSim(name="琼玖", level=25, cap=30, next_level_after_up=30)}
    )
    ctx_warn, _, bus_warn = _build_harness(tmp_path / "warn", ui_warn, rig_warn)
    res_warn = DollProgressionPlanner(
        DollProgressionConfig(
            goals=[DollGoal(doll_name="琼玖", target_level=28, allow_breakthrough=False)]
        ),
        ui=ui_warn,
        supply_task_factory=_make_fake_supply_factory(
            rig_warn, lambda _c: TaskResult(outcome=TaskOutcome.SUCCESS, summary="unexpected")
        ),
    ).run(ctx_warn)
    assert res_warn.outcome == TaskOutcome.SUCCESS
    assert any(
        ev.level == "WARNING" and ev.category == "planner.level_cap_preview"
        for ev in bus_warn.recent()
    )

    # 3. Fresh pre-confirm capture blocks late-appearing collapse-piece modal.
    rig_race = _RigState(dolls={"闪电": _DollSim(name="闪电", level=25, cap=30)})
    ctx_race, _, _ = _build_harness(tmp_path / "race", ui_warn, rig_race)
    orig_capture = ctx_race.controller.capture
    preview_caps = 0

    def race_capture() -> np.ndarray:
        nonlocal preview_caps
        if rig_race.mode == "level_up_preview":
            preview_caps += 1
            if preview_caps == 2:
                rig_race.danger_in_mode = "level_up_preview"
        return orig_capture()

    ctx_race.controller.capture = race_capture  # type: ignore[method-assign]
    res_race = DollProgressionPlanner(
        DollProgressionConfig(goals=[DollGoal(doll_name="闪电", target_level=30)]),
        ui=ui_warn,
        supply_task_factory=_make_fake_supply_factory(
            rig_race, lambda _c: TaskResult(outcome=TaskOutcome.SUCCESS, summary="unexpected")
        ),
    ).run(ctx_race)
    assert res_race.outcome == TaskOutcome.HARD_GUARDRAIL_COLLAPSE_PIECES
    assert rig_race.confirm_clicks == []

    # 4. Breakthrough source fallback presses ESC (0x1B) to close popup before supply_hub.
    rig_esc = _RigState(
        dolls={
            "维普蕾": _DollSim(name="维普蕾", level=30, cap=30, bt_mat_text="1/10", next_cap=40)
        },
        source_jump_text=None,
    )
    ctx_esc, ctrl_esc, _ = _build_harness(tmp_path / "esc", ui_warn, rig_esc)
    orig_click_esc = ctx_esc.controller.click

    def finish_bt_esc(pt: Point, *, jitter_px: int = 4) -> None:
        was_bt = rig_esc.mode == "bt_preview"
        orig_click_esc(pt, jitter_px=jitter_px)
        if was_bt and rig_esc.dolls["维普蕾"].cap == 40:
            rig_esc.dolls["维普蕾"].level = 35

    ctx_esc.controller.click = finish_bt_esc  # type: ignore[method-assign]

    def fill_bt(_cfg: SupplyStageConfig) -> TaskResult:
        rig_esc.dolls["维普蕾"].bt_mat_text = "10/10"
        return TaskResult(outcome=TaskOutcome.SUCCESS, summary="farmed")

    res_esc = DollProgressionPlanner(
        DollProgressionConfig(
            goals=[DollGoal(doll_name="维普蕾", target_level=35, allow_breakthrough=True)]
        ),
        ui=ui_warn,
        supply_task_factory=_make_fake_supply_factory(rig_esc, fill_bt),
    ).run(ctx_esc)
    assert res_esc.outcome == TaskOutcome.SUCCESS
    assert any(a.kind == "press_key" and a.value == 0x1B for a in ctrl_esc.actions)

    # 5. Unreadable (empty) material OCR boxes fail closed with MATERIALS_UNREADABLE.
    rig_unr = _RigState(
        dolls={"克罗丽科": _DollSim(name="克罗丽科", level=25, cap=30, report_text="")}
    )
    ctx_unr, _, _ = _build_harness(tmp_path / "unr", ui_warn, rig_unr)
    res_unr = DollProgressionPlanner(
        DollProgressionConfig(goals=[DollGoal(doll_name="克罗丽科", target_level=30)]),
        ui=ui_warn,
        supply_task_factory=_make_fake_supply_factory(
            rig_unr, lambda _c: TaskResult(outcome=TaskOutcome.SUCCESS, summary="unexpected")
        ),
    ).run(ctx_unr)
    assert res_unr.outcome == TaskOutcome.PARTIAL_BLOCKED
    assert res_unr.metrics["goals"][0]["status"] == DollGoalStatus.BLOCKED
    assert res_unr.metrics["goals"][0]["reason"] == "MATERIALS_UNREADABLE"
    assert rig_unr.confirm_clicks == []
