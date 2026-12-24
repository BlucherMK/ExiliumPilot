"""End-to-end integration tests driving the real FastAPI/WS stack over synthetic mocks."""

from __future__ import annotations

import base64
import shutil
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import cv2
import numpy as np
import yaml
from fastapi.testclient import TestClient

from exilium_pilot.core.events import EventBus
from exilium_pilot.driver.coords import CANONICAL_HEIGHT, CANONICAL_WIDTH
from exilium_pilot.driver.hotkey import GlobalEmergencyStop
from exilium_pilot.driver.mock import MockScenario, MockState, ScenarioMockController
from exilium_pilot.models.common import Point, Rect, TaskOutcome, TaskStatus
from exilium_pilot.models.config import AppConfig
from exilium_pilot.models.tasks import DollGoalStatus
from exilium_pilot.models.vision import OcrBox
from exilium_pilot.navigation.assets import AssetLoader
from exilium_pilot.navigation.healer import DeterministicHealer
from exilium_pilot.navigation.page_graph import PageGraph
from exilium_pilot.server.app import EngineRuntime, build_runtime, create_app
from exilium_pilot.tasks.base import TaskContext
from exilium_pilot.tasks.doll_planner import DollProgressionPlanner, RefittingUiConfig
from exilium_pilot.tasks.runner import TaskRunner
from exilium_pilot.tasks.supply import SupplyStageTask, SupplyUiConfig
from exilium_pilot.vision.matcher import TemplateMatcher
from exilium_pilot.vision.ocr import LocalOcrEngine
from tests.fixtures.synthetic import crop_template, draw_button, make_canvas

_REPO_CN_ASSETS = Path(__file__).resolve().parents[2] / "assets" / "cn"

_LOBBY_CAMPAIGN_RECT = Rect(x=1440, y=150, w=320, h=110)
_LOBBY_REFITTING_POINT = Point(x=1620, y=420)
_LOBBY_SUPPLY_POINT = Point(x=1620, y=220)

_REFITTING_BADGE_RECT = Rect(x=60, y=30, w=260, h=60)
_DOLL_A_RECT = Rect(x=60, y=180, w=240, h=60)
_CONFIRM_BTN_RECT = Rect(x=1460, y=870, w=260, h=70)
_SOURCE_JUMP_RECT = Rect(x=840, y=580, w=240, h=80)

_SUPPLY_HUB_REPORT_RECT = Rect(x=240, y=280, w=260, h=80)
_SUPPLY_HUB_GOLD_RECT = Rect(x=640, y=280, w=260, h=80)
_SUPPLY_HUB_BT_RECT = Rect(x=1040, y=280, w=260, h=80)

_SWEEP_BTN_RECT = Rect(x=1220, y=890, w=200, h=80)
_SWEEP_CONFIRM_RECT = Rect(x=1040, y=680, w=240, h=80)

_CLOSE_X_RECT = Rect(x=1760, y=80, w=60, h=60)
_BATTLE_AUTO_RECT = Rect(x=1620, y=40, w=180, h=60)


def _save_png(path: Path, image: np.ndarray) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    ok, encoded = cv2.imencode(".png", image)
    assert ok
    encoded.tofile(str(path))


def _prepare_cn_asset_pack(
    tmp_path: Path,
    refitting_ui: RefittingUiConfig,
    supply_ui: SupplyUiConfig,
) -> Path:
    """Copy real CN YAML specs into ``tmp_path`` and populate synthetic template PNGs."""
    assets_root = tmp_path / "assets"
    cn_dst = assets_root / "cn"
    shutil.copytree(_REPO_CN_ASSETS, cn_dst)
    tpl_dir = cn_dst / "templates"

    # Templates referenced by assets/cn/{pages,popups}/*.yaml
    lobby_canvas = make_canvas((22, 26, 34))
    draw_button(lobby_canvas, _LOBBY_CAMPAIGN_RECT, (55, 110, 195), "CAMPAIGN")
    _save_png(tpl_dir / "lobby/btn_campaign.png", crop_template(lobby_canvas, _LOBBY_CAMPAIGN_RECT))

    room_canvas = make_canvas((24, 30, 36))
    draw_button(room_canvas, _REFITTING_BADGE_RECT, (70, 130, 160), "REFIT")
    _save_png(
        tpl_dir / "refitting/badge_room.png", crop_template(room_canvas, _REFITTING_BADGE_RECT)
    )

    battle_canvas = make_canvas((20, 20, 26))
    draw_button(battle_canvas, _BATTLE_AUTO_RECT, (90, 145, 70), "AUTO")
    _save_png(tpl_dir / "battle/btn_auto.png", crop_template(battle_canvas, _BATTLE_AUTO_RECT))

    close_canvas = make_canvas((20, 20, 24))
    draw_button(close_canvas, _CLOSE_X_RECT, (165, 55, 55), "X")
    _save_png(tpl_dir / "common/btn_close_x.png", crop_template(close_canvas, _CLOSE_X_RECT))

    # Templates referenced by RefittingUiConfig & SupplyUiConfig
    lv_canvas = make_canvas((20, 28, 32))
    draw_button(lv_canvas, _CONFIRM_BTN_RECT, (50, 175, 90), "LEVEL UP")
    _save_png(
        tpl_dir / refitting_ui.confirm_level_up_button.path,
        crop_template(lv_canvas, _CONFIRM_BTN_RECT),
    )

    bt_canvas = make_canvas((20, 28, 32))
    draw_button(bt_canvas, _CONFIRM_BTN_RECT, (60, 115, 215), "BREAK")
    _save_png(
        tpl_dir / refitting_ui.confirm_breakthrough_button.path,
        crop_template(bt_canvas, _CONFIRM_BTN_RECT),
    )

    src_canvas = make_canvas((20, 28, 32))
    draw_button(src_canvas, _SOURCE_JUMP_RECT, (190, 140, 40), "SOURCE")
    _save_png(
        tpl_dir / refitting_ui.source_jump_button.path,
        crop_template(src_canvas, _SOURCE_JUMP_RECT),
    )

    sw_canvas = make_canvas((26, 26, 36))
    draw_button(sw_canvas, _SWEEP_BTN_RECT, (45, 160, 180), "SWEEP")
    _save_png(tpl_dir / supply_ui.sweep_button.path, crop_template(sw_canvas, _SWEEP_BTN_RECT))

    swc_canvas = make_canvas((26, 26, 36))
    draw_button(swc_canvas, _SWEEP_CONFIRM_RECT, (65, 190, 120), "OK")
    _save_png(
        tpl_dir / supply_ui.sweep_confirm_button.path,
        crop_template(swc_canvas, _SWEEP_CONFIRM_RECT),
    )
    return assets_root


@dataclass
class _E2EWorld:
    doll_name: str = "可露凯"
    level: int = 28
    cap: int = 30
    next_cap: int = 40
    target_after_breakthrough: int = 35
    selected_doll: str = ""
    gold_owned: int = 65_000
    gold_needed_lv: int = 10_000
    gold_needed_bt: int = 20_000
    combat_reports: int = 5
    reports_needed_lv: int = 15
    bt_mat: int = 2
    bt_mat_needed: int = 10
    stamina: int = 300
    stage_cost: int = 20
    source_jump_used: bool = False
    supply_sweeps: dict[str, int] | None = None

    def __post_init__(self) -> None:
        if self.supply_sweeps is None:
            self.supply_sweeps = {
                "combat_report": 0,
                "sardis_gold": 0,
                "breakthrough_mat": 0,
            }


def _near_point(pt: Point, target: Point, tol: int = 6) -> bool:
    return abs(pt.x - target.x) <= tol and abs(pt.y - target.y) <= tol


def _ocr_box(text: str, rect: Rect) -> OcrBox:
    return OcrBox(text=text, box=rect, confidence=0.99)


def _render_world_frame(state: str) -> np.ndarray:
    if state == "lobby":
        frame = make_canvas((22, 26, 34))
        draw_button(frame, _LOBBY_CAMPAIGN_RECT, (55, 110, 195), "CAMPAIGN")
        return frame
    if state == "refitting_room":
        frame = make_canvas((24, 30, 36))
        draw_button(frame, _REFITTING_BADGE_RECT, (70, 130, 160), "REFIT")
        return frame
    if state == "refitting_level_up_preview":
        frame = make_canvas((20, 28, 32))
        draw_button(frame, _CONFIRM_BTN_RECT, (50, 175, 90), "LEVEL UP")
        return frame
    if state == "refitting_breakthrough":
        frame = make_canvas((20, 28, 32))
        draw_button(frame, _CONFIRM_BTN_RECT, (60, 115, 215), "BREAK")
        return frame
    if state == "refitting_source_popup":
        frame = make_canvas((20, 28, 32))
        draw_button(frame, _SOURCE_JUMP_RECT, (190, 140, 40), "SOURCE")
        return frame
    if state in ("supply_combat_report", "supply_sardis_gold", "supply_breakthrough"):
        frame = make_canvas((26, 26, 36))
        draw_button(frame, _SWEEP_BTN_RECT, (45, 160, 180), "SWEEP")
        return frame
    if state.endswith("_sweep_confirm"):
        frame = make_canvas((26, 26, 36))
        draw_button(frame, _SWEEP_CONFIRM_RECT, (65, 190, 120), "OK")
        return frame
    return make_canvas((24, 28, 36))


def _build_e2e_runtime(
    tmp_path: Path,
) -> tuple[EngineRuntime, _E2EWorld, ScenarioMockController, list[str]]:
    refitting_ui = RefittingUiConfig(max_scrolls=2)
    supply_ui = SupplyUiConfig()
    assets_root = _prepare_cn_asset_pack(tmp_path, refitting_ui, supply_ui)

    loader = AssetLoader(assets_root, server="cn")
    assert loader.validate_asset_pack(require_templates=True) == []
    manifest = loader.load_manifest()
    pages = loader.load_pages()
    popups = loader.load_popups()

    world = _E2EWorld()
    state_ids = [
        "lobby",
        "refitting_room",
        "refitting_level_up_open",
        "refitting_level_up_preview",
        "refitting_breakthrough",
        "refitting_source_popup",
        "supply_hub",
        "supply_combat_report",
        "supply_combat_report_sweep_confirm",
        "supply_sardis_gold",
        "supply_sardis_gold_sweep_confirm",
        "supply_breakthrough",
        "supply_breakthrough_sweep_confirm",
    ]
    scenario = MockScenario(
        name="e2e_doll_progression",
        initial_state="lobby",
        states={sid: MockState(id=sid) for sid in state_ids},
    )

    class _InteractiveMockController(ScenarioMockController):
        def capture(self) -> np.ndarray:
            self._emergency_stop.check_or_raise()
            return self._mapper.normalize_frame(_render_world_frame(self.current_state))

        def press_key(self, vk_code: int) -> None:
            super().press_key(vk_code)
            if vk_code != 0x1B:
                return
            back_map = {
                "refitting_room": "lobby",
                "refitting_level_up_open": "refitting_room",
                "refitting_level_up_preview": "refitting_room",
                "refitting_breakthrough": "refitting_room",
                "refitting_source_popup": "refitting_breakthrough",
                "supply_hub": "lobby",
                "supply_combat_report": "supply_hub",
                "supply_sardis_gold": "supply_hub",
                "supply_breakthrough": "supply_hub",
            }
            if self.current_state in back_map:
                self.current_state = back_map[self.current_state]

        def click(self, pt: Point, *, jitter_px: int = 4) -> None:
            super().click(pt, jitter_px=jitter_px)
            st = self.current_state
            if st == "lobby":
                if _near_point(pt, _LOBBY_SUPPLY_POINT, tol=20):
                    self.current_state = "supply_hub"
                elif _near_point(pt, _LOBBY_REFITTING_POINT, tol=20):
                    self.current_state = "refitting_room"
                return

            if st == "supply_hub":
                if _SUPPLY_HUB_REPORT_RECT.contains(pt):
                    self.current_state = "supply_combat_report"
                elif _SUPPLY_HUB_GOLD_RECT.contains(pt):
                    self.current_state = "supply_sardis_gold"
                elif _SUPPLY_HUB_BT_RECT.contains(pt):
                    self.current_state = "supply_breakthrough"
                return

            if st in ("supply_combat_report", "supply_sardis_gold", "supply_breakthrough"):
                if _SWEEP_BTN_RECT.contains(pt):
                    self.current_state = f"{st}_sweep_confirm"
                return

            if st.endswith("_sweep_confirm") and _SWEEP_CONFIRM_RECT.contains(pt):
                assert world.supply_sweeps is not None
                world.stamina = max(0, world.stamina - world.stage_cost)
                if st == "supply_combat_report_sweep_confirm":
                    world.combat_reports += 10
                    world.supply_sweeps["combat_report"] += 1
                    self.current_state = "supply_combat_report"
                elif st == "supply_sardis_gold_sweep_confirm":
                    world.gold_owned += 30_000
                    world.supply_sweeps["sardis_gold"] += 1
                    self.current_state = "supply_sardis_gold"
                else:
                    world.bt_mat += 5
                    world.supply_sweeps["breakthrough_mat"] += 1
                    self.current_state = "supply_breakthrough"
                return

            if st == "refitting_room":
                if _DOLL_A_RECT.contains(pt):
                    world.selected_doll = world.doll_name
                elif _near_point(pt, refitting_ui.open_level_up_point):
                    self.current_state = "refitting_level_up_open"
                elif _near_point(pt, refitting_ui.open_breakthrough_point):
                    self.current_state = "refitting_breakthrough"
                return

            if st == "refitting_level_up_open":
                if _near_point(pt, refitting_ui.preview_max_level_point):
                    self.current_state = "refitting_level_up_preview"
                return

            if st == "refitting_level_up_preview" and _CONFIRM_BTN_RECT.contains(pt):
                world.gold_owned -= world.gold_needed_lv
                world.combat_reports = max(0, world.combat_reports - world.reports_needed_lv)
                world.level = (
                    world.cap
                    if world.cap == 30
                    else min(world.cap, world.target_after_breakthrough)
                )
                self.current_state = "refitting_room"
                return

            if st == "refitting_breakthrough":
                if _near_point(pt, refitting_ui.missing_breakthrough_mat_point):
                    self.current_state = "refitting_source_popup"
                elif _CONFIRM_BTN_RECT.contains(pt):
                    world.gold_owned -= world.gold_needed_bt
                    world.bt_mat = max(0, world.bt_mat - world.bt_mat_needed)
                    world.cap = world.next_cap
                    self.current_state = "refitting_room"
                return

            if st == "refitting_source_popup" and _SOURCE_JUMP_RECT.contains(pt):
                world.source_jump_used = True
                self.current_state = "supply_breakthrough"

    recorded_categories: list[str] = []

    class _RecordingEventBus(EventBus):
        def publish(self, event: Any) -> None:
            recorded_categories.append(event.category)
            super().publish(event)

    event_bus = _RecordingEventBus()
    emergency_stop = GlobalEmergencyStop()
    controller = _InteractiveMockController(
        scenario,
        emergency_stop=emergency_stop,
        event_bus=event_bus,
    )

    def ocr_backend(crop: np.ndarray) -> list[OcrBox]:
        h, w = crop.shape[:2]
        st = controller.current_state

        # Full-frame danger guardrail scans (no danger keywords present in this E2E scenario).
        if h >= CANONICAL_HEIGHT and w >= CANONICAL_WIDTH:
            return []

        # Page anchors & supply_hub navigation buttons.
        if (w, h) == (460, 220) and st == "lobby":
            return [_ocr_box("战役推进", Rect(x=40, y=30, w=200, h=40))]
        if (w, h) == (420, 100):
            if st == "refitting_room":
                return [_ocr_box("整备室", Rect(x=20, y=10, w=180, h=40))]
            if st in ("refitting_level_up_open", "refitting_level_up_preview"):
                return [_ocr_box("升级", Rect(x=20, y=10, w=120, h=40))]
            if st in ("refitting_breakthrough", "refitting_source_popup"):
                return [_ocr_box("突破", Rect(x=20, y=10, w=120, h=40))]
            if st == "supply_hub":
                return [_ocr_box("补给作战", Rect(x=20, y=10, w=200, h=40))]
            return []
        if (w, h) == (500, 100):
            if st.startswith("supply_combat_report"):
                return [_ocr_box("作战报告", Rect(x=20, y=10, w=200, h=40))]
            if st.startswith("supply_sardis_gold"):
                return [_ocr_box("萨狄斯金", Rect(x=20, y=10, w=200, h=40))]
            if st.startswith("supply_breakthrough"):
                return [_ocr_box("突破材料", Rect(x=20, y=10, w=200, h=40))]
            return []
        if (w, h) == (1760, 720) and st == "supply_hub":
            return [
                _ocr_box(
                    "军备解析",
                    Rect(
                        x=_SUPPLY_HUB_REPORT_RECT.x - 80,
                        y=_SUPPLY_HUB_REPORT_RECT.y - 180,
                        w=_SUPPLY_HUB_REPORT_RECT.w,
                        h=_SUPPLY_HUB_REPORT_RECT.h,
                    ),
                ),
                _ocr_box(
                    "萨狄斯金",
                    Rect(
                        x=_SUPPLY_HUB_GOLD_RECT.x - 80,
                        y=_SUPPLY_HUB_GOLD_RECT.y - 180,
                        w=_SUPPLY_HUB_GOLD_RECT.w,
                        h=_SUPPLY_HUB_GOLD_RECT.h,
                    ),
                ),
                _ocr_box(
                    "深度搜索",
                    Rect(
                        x=_SUPPLY_HUB_BT_RECT.x - 80,
                        y=_SUPPLY_HUB_BT_RECT.y - 180,
                        w=_SUPPLY_HUB_BT_RECT.w,
                        h=_SUPPLY_HUB_BT_RECT.h,
                    ),
                ),
            ]

        # SupplyStageTask ROIs.
        if st.startswith("supply_"):
            if (w, h) == (supply_ui.stamina_roi.w, supply_ui.stamina_roi.h):
                return [_ocr_box(f"{world.stamina}/300", Rect(x=10, y=10, w=120, h=30))]
            if (w, h) == (supply_ui.stage_cost_roi.w, supply_ui.stage_cost_roi.h):
                return [_ocr_box(str(world.stage_cost), Rect(x=10, y=10, w=80, h=30))]
            return []

        # DollProgressionPlanner ROIs.
        if (w, h) == (refitting_ui.doll_list_roi.w, refitting_ui.doll_list_roi.h):
            return [
                _ocr_box(
                    world.doll_name,
                    Rect(
                        x=_DOLL_A_RECT.x - refitting_ui.doll_list_roi.x,
                        y=_DOLL_A_RECT.y - refitting_ui.doll_list_roi.y,
                        w=_DOLL_A_RECT.w,
                        h=_DOLL_A_RECT.h,
                    ),
                )
            ]
        if (w, h) == (refitting_ui.level_ratio_roi.w, refitting_ui.level_ratio_roi.h):
            return [_ocr_box(f"{world.level}/{world.cap}", Rect(x=10, y=10, w=120, h=30))]
        if (w, h) == (refitting_ui.commander_cap_roi.w, refitting_ui.commander_cap_roi.h):
            return []
        if (w, h) == (refitting_ui.gold_owned_roi.w, refitting_ui.gold_owned_roi.h):
            return [_ocr_box(f"{world.gold_owned:,}", Rect(x=10, y=10, w=140, h=30))]
        if (w, h) == (refitting_ui.gold_needed_roi.w, refitting_ui.gold_needed_roi.h):
            needed = (
                world.gold_needed_bt if st == "refitting_breakthrough" else world.gold_needed_lv
            )
            return [_ocr_box(f"{needed:,}", Rect(x=10, y=10, w=140, h=30))]
        if (w, h) == (
            refitting_ui.combat_report_ratio_roi.w,
            refitting_ui.combat_report_ratio_roi.h,
        ):
            text = (
                f"{world.bt_mat}/{world.bt_mat_needed}"
                if st == "refitting_breakthrough"
                else f"{world.combat_reports}/{world.reports_needed_lv}"
            )
            return [_ocr_box(text, Rect(x=10, y=10, w=120, h=30))]
        return []

    cfg = AppConfig()
    matcher = TemplateMatcher(loader.templates_dir, event_bus=event_bus)
    ocr = LocalOcrEngine(backend=ocr_backend, event_bus=event_bus)
    healer = DeterministicHealer(
        popups=popups,
        matcher=matcher,
        ocr=ocr,
        controller=controller,
        snapshot_dir=tmp_path / "snapshots",
        event_bus=event_bus,
        danger_keywords=manifest.danger_keywords,
    )
    page_graph = PageGraph(
        pages=pages,
        matcher=matcher,
        ocr=ocr,
        controller=controller,
        healer=healer,
        event_bus=event_bus,
        step_sleep_fn=lambda _s: None,
    )

    def _ctx_factory(stop_event: threading.Event) -> TaskContext:
        return TaskContext(
            controller=controller,
            matcher=matcher,
            ocr=ocr,
            page_graph=page_graph,
            healer=healer,
            safety=cfg.safety,
            event_bus=event_bus,
            stop_event=stop_event,
            sleep_fn=lambda _s: None,
        )

    def _build_planner(req: Any) -> DollProgressionPlanner:
        return DollProgressionPlanner(
            req,
            ui=refitting_ui,
            supply_ui=supply_ui,
            supply_task_factory=lambda s_cfg: SupplyStageTask(
                s_cfg,
                ui=supply_ui,
                poll_interval_sec=0.0,
            ),
            ui_settle_sec=0.0,
        )

    runner = TaskRunner(
        context_factory=_ctx_factory,
        event_bus=event_bus,
        emergency_stop=emergency_stop,
        task_builders={"doll_progression": _build_planner},
    )
    runtime = EngineRuntime(
        config=cfg,
        controller=controller,
        matcher=matcher,
        ocr=ocr,
        page_graph=page_graph,
        healer=healer,
        runner=runner,
        event_bus=event_bus,
        assets_root=assets_root,
        snapshot_dir=tmp_path / "snapshots",
        mock_mode=True,
        emergency_stop=emergency_stop,
    )
    return runtime, world, controller, recorded_categories


def test_e2e_doll_progression_closed_loop_through_fastapi_and_ws(tmp_path: Path) -> None:
    """Exercise full FastAPI + WS + TaskRunner + DollProgressionPlanner + SupplyStageTask loop."""
    runtime, world, controller, recorded_categories = _build_e2e_runtime(tmp_path)
    app = create_app(runtime, web_dist_dir=tmp_path / "no_dist")

    ws_messages: list[dict[str, Any]] = []
    with TestClient(app) as client, client.websocket_connect("/ws/stream") as ws:
        initial_msg = ws.receive_json()
        assert initial_msg["type"] == "status"
        ws_messages.append(initial_msg)

        start_resp = client.post(
            "/api/tasks/start",
            json={
                "kind": "doll_progression",
                "batch_runs": 2,
                "goals": [
                    {"doll_name": "可露凯", "target_level": 35, "allow_breakthrough": True},
                    {"doll_name": "不存在的人形", "target_level": 40, "allow_breakthrough": True},
                ],
            },
        )
        assert start_resp.status_code == 200
        assert start_resp.json()["started"] is True

        # Wait deterministically via TaskRunner instead of relying on WS queue retention
        # (a fast zero-sleep burst of >200 vision events can evict earlier WS messages).
        result = runtime.runner.wait_until_idle(timeout=15.0)
        assert result is not None

        # Verify /ws/stream actively delivered at least one live event packet.
        for _ in range(25):
            msg = ws.receive_json()
            ws_messages.append(msg)
            if msg["type"] == "event":
                break
        assert any(m["type"] == "event" for m in ws_messages), "No live event received over WS."

        status_resp = client.get("/api/status")
        assert status_resp.status_code == 200
        task_snap = status_resp.json()["task"]
        assert task_snap["status"] == TaskStatus.IDLE.value

        events_resp = client.get("/api/events?limit=500")
        assert events_resp.status_code == 200
        history_events = events_resp.json()

    last_result = task_snap["last_result"]
    assert last_result is not None
    assert last_result["outcome"] == TaskOutcome.PARTIAL_BLOCKED.value

    goals_by_name = {g["doll_name"]: g for g in last_result["metrics"]["goals"]}
    doll_a = goals_by_name["可露凯"]
    assert doll_a["status"] == DollGoalStatus.DONE.value
    assert doll_a["current_level"] == 35
    assert doll_a["level_cap"] == 40
    assert doll_a["farm_cycles"] >= 3

    doll_b = goals_by_name["不存在的人形"]
    assert doll_b["status"] == DollGoalStatus.BLOCKED.value
    assert doll_b["reason"] == "DOLL_NOT_FOUND"

    # Verify all three deficit paths executed (combat reports re-farmed after breakthrough too).
    assert world.supply_sweeps == {
        "combat_report": 4,
        "sardis_gold": 2,
        "breakthrough_mat": 2,
    }
    assert world.source_jump_used is True
    assert world.gold_owned >= runtime.config.safety.min_gold_reserve
    assert controller.current_state == "refitting_room"

    # Verify GET /api/events returns recent events, and full lifecycle categories were emitted
    # without flaking when >500 high-frequency vision.annotation events overflow ring buffers.
    assert any(ev["category"] == "runner.finished" for ev in history_events)
    for expected in (
        "runner.started",
        "planner.dispatch_supply",
        "planner.confirmed",
        "planner.goal_done",
        "planner.goal_stopped",
        "runner.finished",
    ):
        assert expected in recorded_categories, f"Missing lifecycle event category: {expected}"


def test_e2e_webui_static_bundle_and_vision_studio_roundtrip(tmp_path: Path) -> None:
    """Verify SPA serving and Vision Studio capture -> ROI template save roundtrip."""
    assets_root = tmp_path / "assets"
    shutil.copytree(_REPO_CN_ASSETS, assets_root / "cn")
    (assets_root / "cn" / "templates").mkdir(parents=True, exist_ok=True)

    runtime = build_runtime(
        assets_root=assets_root,
        snapshot_dir=tmp_path / "snapshots",
        mock_mode=True,
        ocr_backend=lambda _img: [],
    )

    # Keep a temp dist bundle so CI python-ci stays self-contained when web/dist is absent.
    fallback_dist = tmp_path / "dist"
    (fallback_dist / "assets").mkdir(parents=True, exist_ok=True)
    (fallback_dist / "index.html").write_text(
        "<!doctype html><html><body><div id='root'></div></body></html>",
        encoding="utf-8",
    )
    (fallback_dist / "assets" / "bundle.js").write_text("console.log('ok');", encoding="utf-8")
    real_dist = Path(__file__).resolve().parents[2] / "web" / "dist"
    dist_to_mount = real_dist if (real_dist / "index.html").is_file() else fallback_dist

    app = create_app(runtime, web_dist_dir=dist_to_mount)
    with TestClient(app) as client:
        index_resp = client.get("/")
        assert index_resp.status_code == 200
        assert "text/html" in index_resp.headers["content-type"]
        assert "root" in index_resp.text

        if dist_to_mount is fallback_dist:
            asset_resp = client.get("/assets/bundle.js")
            assert asset_resp.status_code == 200
            assert "console.log" in asset_resp.text

        cap_resp = client.post("/api/vision/capture")
        assert cap_resp.status_code == 200
        cap_data = cap_resp.json()
        assert cap_data["width"] == CANONICAL_WIDTH
        assert cap_data["height"] == CANONICAL_HEIGHT
        raw_bytes = base64.b64decode(cap_data["raw_image_b64"])
        decoded = cv2.imdecode(np.frombuffer(raw_bytes, dtype=np.uint8), cv2.IMREAD_COLOR)
        assert decoded is not None
        assert decoded.shape == (CANONICAL_HEIGHT, CANONICAL_WIDTH, 3)

        roi = {"x": 120, "y": 80, "w": 240, "h": 90}
        save_resp = client.post(
            "/api/vision/templates",
            json={
                "name": "e2e/sample_anchor",
                "roi": roi,
                "image_b64": cap_data["raw_image_b64"],
                "threshold": 0.86,
            },
        )
        assert save_resp.status_code == 200
        saved = save_resp.json()
        assert saved["saved_path"] == "e2e/sample_anchor.png"

        saved_file = runtime.templates_dir / "e2e" / "sample_anchor.png"
        assert saved_file.is_file()
        crop = cv2.imdecode(np.fromfile(str(saved_file), dtype=np.uint8), cv2.IMREAD_COLOR)
        assert crop is not None
        assert crop.shape == (roi["h"], roi["w"], 3)

        snippet = yaml.safe_load(saved["yaml_snippet"])
        assert snippet == {
            "kind": "template",
            "template": {
                "name": "e2e_sample_anchor",
                "path": "e2e/sample_anchor.png",
                "roi": roi,
                "threshold": 0.86,
            },
        }
