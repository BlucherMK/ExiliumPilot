"""Unit tests for PageGraph Dijkstra routing, DeterministicHealer, and CN asset schemas."""

from __future__ import annotations

import json
import threading
from pathlib import Path

import numpy as np
import pytest

from exilium_pilot.core.events import EngineEvent, EventBus
from exilium_pilot.driver.mock import (
    MockScenario,
    MockState,
    MockTransition,
    ScenarioMockController,
)
from exilium_pilot.models.common import EmergencyStopError, Point, Rect
from exilium_pilot.models.vision import OcrBox, TemplateSpec
from exilium_pilot.navigation.assets import AssetLoader
from exilium_pilot.navigation.healer import (
    DeterministicHealer,
    HardGuardrailError,
    evaluate_anchor_group,
    execute_transition_action,
)
from exilium_pilot.navigation.page_graph import PageGraph
from exilium_pilot.navigation.schema import (
    AnchorGroup,
    AnchorSpec,
    PageSpec,
    PopupSpec,
    RecoveryAction,
    TransitionAction,
    TransitionSpec,
)
from exilium_pilot.vision.matcher import TemplateMatcher
from exilium_pilot.vision.ocr import LocalOcrEngine
from tests.fixtures.synthetic import make_canvas


def _make_ocr(texts_by_marker: dict[int, list[str]]) -> LocalOcrEngine:
    """Return a LocalOcrEngine keyed by the frame's top-left blue channel marker byte."""

    def backend(image: np.ndarray) -> list[OcrBox]:
        marker = int(image[0, 0, 0])
        texts = texts_by_marker.get(marker, [])
        return [
            OcrBox(
                text=text,
                box=Rect(x=100, y=100 + idx * 60, w=280, h=40),
                confidence=0.98,
            )
            for idx, text in enumerate(texts)
        ]

    return LocalOcrEngine(backend=backend)


def _page_with_ocr(
    page_id: str,
    label: str,
    transitions: list[TransitionSpec],
    priority: int = 0,
) -> PageSpec:
    return PageSpec(
        id=page_id,
        display_name=page_id,
        priority=priority,
        anchors=AnchorGroup(
            mode="all_of",
            items=[AnchorSpec(kind="ocr", ocr_text=label)],
        ),
        transitions=transitions,
    )


def _click_transition(target: str, pt: Point, cost: float = 1.0) -> TransitionSpec:
    return TransitionSpec(
        target=target,
        action=TransitionAction(kind="click_point", point=pt),
        cost=cost,
        wait_ms=0,
    )


def _make_empty_controller(state_id: str = "s0") -> ScenarioMockController:
    scenario = MockScenario(
        name="empty",
        initial_state=state_id,
        states={state_id: MockState(id=state_id)},
    )
    return ScenarioMockController(
        scenario=scenario,
        frame_provider=lambda _s, _c: make_canvas(bg_bgr=(10, 20, 30)),
    )


def test_page_graph_dijkstra_finds_shortest_path(tmp_path: Path) -> None:
    btn = Point(x=200, y=200)
    pages = [
        _page_with_ocr(
            "refitting_level_up",
            "LEVEL_UP",
            [
                _click_transition("refitting_room", btn, cost=1.0),
                _click_transition("supply_combat_report", btn, cost=20.0),
            ],
        ),
        _page_with_ocr(
            "refitting_room",
            "REFITTING",
            [
                _click_transition("lobby", btn, cost=1.0),
                _click_transition("supply_hub", btn, cost=8.0),
            ],
        ),
        _page_with_ocr(
            "lobby",
            "LOBBY",
            [_click_transition("supply_hub", btn, cost=1.0)],
        ),
        _page_with_ocr(
            "supply_hub",
            "SUPPLY_HUB",
            [_click_transition("supply_combat_report", btn, cost=1.0)],
        ),
        _page_with_ocr("supply_combat_report", "COMBAT_REPORT", []),
    ]
    graph = PageGraph(
        pages=pages,
        matcher=TemplateMatcher(tmp_path),
        ocr=_make_ocr({}),
        controller=_make_empty_controller(),
        step_sleep_fn=lambda _s: None,
    )

    path = graph.find_path("refitting_level_up", "supply_combat_report")
    assert [edge.target for edge in path] == [
        "refitting_room",
        "lobby",
        "supply_hub",
        "supply_combat_report",
    ]
    assert graph.find_path("lobby", "lobby") == []


def test_page_graph_breaks_redirect_loop_and_triggers_healer(tmp_path: Path) -> None:
    btn_rect = Rect(x=150, y=150, w=120, h=60)
    pages = [
        _page_with_ocr("page_a", "PAGE_A", [_click_transition("page_b", btn_rect.center)]),
        _page_with_ocr("page_b", "PAGE_B", [_click_transition("page_c", btn_rect.center)]),
        _page_with_ocr("page_c", "PAGE_C", []),
    ]
    ocr = _make_ocr({11: ["PAGE_A"], 22: ["PAGE_B"], 33: ["PAGE_C"]})
    matcher = TemplateMatcher(tmp_path)

    # Case 1: Same-page stuck retry (clicking A -> B keeps returning A).
    stuck_scenario = MockScenario(
        name="stuck_retry",
        initial_state="A",
        states={
            "A": MockState(
                id="A",
                transitions=[MockTransition(trigger="click", rect=btn_rect, next_state="A")],
            ),
            "C": MockState(id="C"),
        },
    )
    stuck_ctrl = ScenarioMockController(
        scenario=stuck_scenario,
        frame_provider=lambda _s, _c: make_canvas(bg_bgr=(11, 20, 30)),
    )
    stuck_calls: list[str] = []

    class _SpyHealer(DeterministicHealer):
        def try_recover(
            self,
            frame: np.ndarray,
            *,
            task_name: str = "unknown",
            annotations: object = (),
        ) -> RecoveryAction:
            stuck_calls.append(task_name)
            return super().try_recover(frame, task_name=task_name, annotations=annotations)  # type: ignore[arg-type]

    stuck_healer = _SpyHealer(
        popups=[],
        matcher=matcher,
        ocr=ocr,
        controller=stuck_ctrl,
        snapshot_dir=tmp_path / "snaps_stuck",
        max_failures_before_pause=2,
    )
    stuck_graph = PageGraph(
        pages=pages,
        matcher=matcher,
        ocr=ocr,
        controller=stuck_ctrl,
        healer=stuck_healer,
        step_sleep_fn=lambda _s: None,
    )
    assert stuck_graph.navigate_to("page_c", max_steps=10, max_retries_per_step=3) is False
    assert len(stuck_calls) == 2
    assert len([a for a in stuck_ctrl.actions if a.kind == "click"]) == 3

    # Case 2: Ping-pong redirect cycle (A -> B succeeds, then B -> C redirects back to A).
    cycle_scenario = MockScenario(
        name="ping_pong",
        initial_state="A",
        states={
            "A": MockState(
                id="A",
                transitions=[MockTransition(trigger="click", rect=btn_rect, next_state="B")],
            ),
            "B": MockState(
                id="B",
                transitions=[MockTransition(trigger="click", rect=btn_rect, next_state="A")],
            ),
            "C": MockState(id="C"),
        },
    )
    state_markers = {"A": (11, 20, 30), "B": (22, 20, 30), "C": (33, 20, 30)}
    cycle_ctrl = ScenarioMockController(
        scenario=cycle_scenario,
        frame_provider=lambda s, _c: make_canvas(bg_bgr=state_markers[s]),
    )
    cycle_calls: list[str] = []

    class _CycleSpyHealer(DeterministicHealer):
        def try_recover(
            self,
            frame: np.ndarray,
            *,
            task_name: str = "unknown",
            annotations: object = (),
        ) -> RecoveryAction:
            cycle_calls.append(task_name)
            return super().try_recover(frame, task_name=task_name, annotations=annotations)  # type: ignore[arg-type]

    cycle_healer = _CycleSpyHealer(
        popups=[],
        matcher=matcher,
        ocr=ocr,
        controller=cycle_ctrl,
        snapshot_dir=tmp_path / "snaps_cycle",
        max_failures_before_pause=1,
    )
    cycle_graph = PageGraph(
        pages=pages,
        matcher=matcher,
        ocr=ocr,
        controller=cycle_ctrl,
        healer=cycle_healer,
        step_sleep_fn=lambda _s: None,
    )
    assert cycle_graph.navigate_to("page_c", max_steps=10, max_retries_per_step=3) is False
    assert len(cycle_calls) == 1


def test_healer_dismisses_safe_popup_but_refuses_collapse_piece_popup(tmp_path: Path) -> None:
    safe_popup = PopupSpec(
        id="click_blank_continue",
        priority=10,
        detect=AnchorGroup(items=[AnchorSpec(kind="ocr", ocr_text="点击空白处继续")]),
        dismiss_action=TransitionAction(kind="click_point", point=Point(x=960, y=900)),
        safe=True,
    )
    event_bus = EventBus()
    ctrl = _make_empty_controller()
    ocr = _make_ocr({41: ["点击空白处继续"], 42: ["消耗坍塌晶条购买体力", "确定"]})
    healer = DeterministicHealer(
        popups=[safe_popup],
        matcher=TemplateMatcher(tmp_path),
        ocr=ocr,
        controller=ctrl,
        snapshot_dir=tmp_path / "snaps",
        event_bus=event_bus,
    )

    safe_frame = make_canvas(bg_bgr=(41, 20, 30))
    assert healer.try_recover(safe_frame, task_name="supply") == RecoveryAction.DISMISSED_POPUP
    assert len([a for a in ctrl.actions if a.kind == "click"]) == 1

    clicks_before = len([a for a in ctrl.actions if a.kind == "click"])
    danger_frame = make_canvas(bg_bgr=(42, 20, 30))
    action = healer.try_recover(danger_frame, task_name="supply")
    assert action == RecoveryAction.HARD_GUARDRAIL_ABORT
    assert len([a for a in ctrl.actions if a.kind == "click"]) == clicks_before
    assert any(ev.level == "ERROR" for ev in event_bus.recent())

    # Also verify PageGraph raises HardGuardrailError when healer reports abort.
    graph = PageGraph(
        pages=[_page_with_ocr("lobby", "LOBBY", [])],
        matcher=TemplateMatcher(tmp_path),
        ocr=ocr,
        controller=ScenarioMockController(
            scenario=MockScenario(
                name="danger",
                initial_state="D",
                states={"D": MockState(id="D")},
            ),
            frame_provider=lambda _s, _c: danger_frame,
        ),
        healer=healer,
        step_sleep_fn=lambda _s: None,
    )
    with pytest.raises(HardGuardrailError, match="HARD_GUARDRAIL_COLLAPSE_PIECES"):
        graph.navigate_to("lobby", max_steps=3)


def test_healer_creates_sanitized_forensic_snapshot_after_5_failures(tmp_path: Path) -> None:
    from datetime import UTC, datetime

    event_bus = EventBus()
    event_bus.publish(
        EngineEvent(
            timestamp=datetime.now(UTC),
            level="INFO",
            category="auth.check",
            message="event with sensitive payload",
            payload={
                "api_token": "super-secret-token",
                "nested": {"password": "hunter2", "safe_key": "ok"},
                "user_cookie": "sid=abc",
            },
        )
    )
    ctrl = _make_empty_controller()
    snap_root = tmp_path / "snapshots"
    healer = DeterministicHealer(
        popups=[],
        matcher=TemplateMatcher(tmp_path),
        ocr=_make_ocr({}),
        controller=ctrl,
        snapshot_dir=snap_root,
        event_bus=event_bus,
        max_failures_before_pause=5,
    )
    unknown_frame = make_canvas(bg_bgr=(55, 60, 65))

    for _ in range(4):
        assert healer.try_recover(unknown_frame, task_name="daily/test") == (
            RecoveryAction.FALLBACK_NAV
        )
    assert len([a for a in ctrl.actions if a.kind == "press_key" and a.value == 0x1B]) == 4

    assert healer.try_recover(unknown_frame, task_name="daily/test") == (
        RecoveryAction.PAUSED_WITH_SNAPSHOT
    )
    snap_dirs = list(snap_root.iterdir())
    assert len(snap_dirs) == 1
    snap_dir = snap_dirs[0]
    assert (snap_dir / "raw.png").is_file()
    assert (snap_dir / "annotated.png").is_file()
    state_data = json.loads((snap_dir / "state.json").read_text(encoding="utf-8"))
    assert state_data["task_name"] == "daily/test"
    event_payload = state_data["recent_events"][0]["payload"]
    assert event_payload["api_token"] == "[REDACTED]"
    assert event_payload["nested"]["password"] == "[REDACTED]"
    assert event_payload["nested"]["safe_key"] == "ok"
    assert event_payload["user_cookie"] == "[REDACTED]"

    # Direct save_forensic_snapshot also sanitizes extra_state keys.
    extra_dir = healer.save_forensic_snapshot(
        unknown_frame,
        [],
        task_name="manual",
        reason="check_redact",
        extra_state={"client_secret": "xyz", "authHeader": "Bearer 1", "credential": "c", "ok": 7},
    )
    extra_state = json.loads((extra_dir / "state.json").read_text(encoding="utf-8"))
    assert extra_state["extra_state"] == {
        "client_secret": "[REDACTED]",
        "authHeader": "[REDACTED]",
        "credential": "[REDACTED]",
        "ok": 7,
    }


def test_cn_asset_pack_schema_validates_cleanly() -> None:
    loader = AssetLoader(Path("assets"), server="cn")
    errors = loader.validate_asset_pack(require_templates=False)
    assert errors == []

    manifest = loader.load_manifest()
    assert manifest.server == "cn"
    assert "坍塌晶条" in manifest.danger_keywords

    pages = loader.load_pages()
    page_ids = {p.id for p in pages}
    expected_pages = {
        "lobby",
        "supply_hub",
        "supply_combat_report",
        "supply_sardis_gold",
        "supply_breakthrough",
        "supply_attachment",
        "refitting_room",
        "refitting_level_up",
        "refitting_breakthrough",
        "battle_prep",
        "battle_active",
        "battle_settlement",
        "platoon_hub",
        "dispatch_orders",
        "shop_hub",
        "mail_box",
        "combat_exercise",
        "daily_missions",
    }
    assert expected_pages.issubset(page_ids)
    assert len(pages) == 18

    popups = loader.load_popups()
    assert any(p.id == "collapse_piece_warning" and not p.safe for p in popups)
    assert any(p.id == "click_blank_continue" and p.safe for p in popups)

    # Confirm require_templates=True catches missing template files cleanly.
    missing_tpl_errors = loader.validate_asset_pack(require_templates=True)
    assert any("missing" in err.lower() or "not found" in err.lower() for err in missing_tpl_errors)

    # Sanity-check TemplateSpec anchor referencing works with validate_asset_pack.
    _ = TemplateSpec(name="dummy", path="common/dummy.png")


def test_page_graph_aborts_when_collapse_piece_modal_overlays_recognized_page(
    tmp_path: Path,
) -> None:
    btn_rect = Rect(x=150, y=150, w=120, h=60)
    pages = [
        _page_with_ocr("page_a", "PAGE_A", [_click_transition("page_b", btn_rect.center)]),
        _page_with_ocr("page_b", "PAGE_B", []),
    ]
    ocr = _make_ocr({77: ["PAGE_A", "消耗坍塌晶条购买体力", "确定"]})
    event_bus = EventBus()
    ctrl = ScenarioMockController(
        scenario=MockScenario(
            name="overlay_danger",
            initial_state="A",
            states={
                "A": MockState(
                    id="A",
                    transitions=[MockTransition(trigger="click", rect=btn_rect, next_state="B")],
                ),
                "B": MockState(id="B"),
            },
        ),
        frame_provider=lambda _s, _c: make_canvas(bg_bgr=(77, 20, 30)),
    )
    matcher = TemplateMatcher(tmp_path)
    healer = DeterministicHealer(
        popups=[],
        matcher=matcher,
        ocr=ocr,
        controller=ctrl,
        snapshot_dir=tmp_path / "snaps_overlay",
        event_bus=event_bus,
    )
    graph = PageGraph(
        pages=pages,
        matcher=matcher,
        ocr=ocr,
        controller=ctrl,
        healer=healer,
        step_sleep_fn=lambda _s: None,
    )

    # Confirm the corner anchor still matches page_a before calling navigate_to.
    assert graph.detect_page(make_canvas(bg_bgr=(77, 20, 30))).page_id == "page_a"

    with pytest.raises(HardGuardrailError, match="HARD_GUARDRAIL_COLLAPSE_PIECES"):
        graph.navigate_to("page_b", max_steps=3)
    assert ctrl.actions == []
    assert any(ev.level == "ERROR" for ev in event_bus.recent())


def test_missing_template_falls_back_in_any_of_and_transition_action(tmp_path: Path) -> None:
    matcher = TemplateMatcher(tmp_path / "empty_templates")
    ocr = _make_ocr({12: ["LOBBY"]})
    ctrl = _make_empty_controller()
    frame = make_canvas(bg_bgr=(12, 20, 30))
    missing_tpl = TemplateSpec(name="missing_badge", path="lobby/missing.png")

    matched, conf, anns = evaluate_anchor_group(
        frame,
        AnchorGroup(
            mode="any_of",
            items=[
                AnchorSpec(kind="template", template=missing_tpl),
                AnchorSpec(kind="ocr", ocr_text="LOBBY"),
            ],
        ),
        matcher,
        ocr,
    )
    assert matched is True
    assert conf > 0.9
    assert anns[0].kind == "template"
    assert anns[0].label == "missing_badge"
    assert anns[0].matched is False
    assert anns[0].score == 0.0
    assert anns[0].text == "missing_template"

    all_matched, all_conf, all_anns = evaluate_anchor_group(
        frame,
        AnchorGroup(
            mode="all_of",
            items=[
                AnchorSpec(kind="template", template=missing_tpl),
                AnchorSpec(kind="ocr", ocr_text="LOBBY"),
            ],
        ),
        matcher,
        ocr,
    )
    assert all_matched is False
    assert all_conf == 0.0
    assert all_anns[0].text == "missing_template"

    ok, action_ann = execute_transition_action(
        frame,
        TransitionAction(kind="click_template", template=missing_tpl),
        matcher,
        ocr,
        ctrl,
    )
    assert ok is False
    assert action_ann is not None
    assert action_ann.matched is False
    assert action_ann.score == 0.0
    assert action_ann.text == "missing_template"


def test_healer_missing_popup_template_falls_back_to_esc_and_snapshot(tmp_path: Path) -> None:
    missing_popup = PopupSpec(
        id="popup_missing_tpl",
        priority=50,
        detect=AnchorGroup(
            items=[
                AnchorSpec(
                    kind="template",
                    template=TemplateSpec(name="popup_x", path="common/missing_x.png"),
                )
            ]
        ),
        dismiss_action=TransitionAction(
            kind="click_template",
            template=TemplateSpec(name="dismiss_x", path="common/missing_dismiss.png"),
        ),
        safe=True,
    )
    ctrl = _make_empty_controller()
    snap_root = tmp_path / "snaps_missing"
    healer = DeterministicHealer(
        popups=[missing_popup],
        matcher=TemplateMatcher(tmp_path / "no_tpls"),
        ocr=_make_ocr({}),
        controller=ctrl,
        snapshot_dir=snap_root,
        max_failures_before_pause=2,
    )
    frame = make_canvas(bg_bgr=(19, 24, 30))
    assert healer.try_recover(frame, task_name="supply") == RecoveryAction.FALLBACK_NAV
    assert len([a for a in ctrl.actions if a.kind == "press_key" and a.value == 0x1B]) == 1
    assert healer.try_recover(frame, task_name="supply") == RecoveryAction.PAUSED_WITH_SNAPSHOT
    assert len(list(snap_root.iterdir())) == 1


def test_healer_evaluates_unsafe_popups_before_safe_popups(tmp_path: Path) -> None:
    safe_high = PopupSpec(
        id="safe_high_prio",
        priority=100,
        detect=AnchorGroup(items=[AnchorSpec(kind="ocr", ocr_text="POPUP_BOTH")]),
        dismiss_action=TransitionAction(kind="click_point", point=Point(x=960, y=900)),
        safe=True,
    )
    unsafe_low = PopupSpec(
        id="unsafe_low_prio",
        priority=10,
        detect=AnchorGroup(items=[AnchorSpec(kind="ocr", ocr_text="POPUP_BOTH")]),
        dismiss_action=TransitionAction(kind="press_key", vk_code=0x1B),
        safe=False,
    )
    ctrl = _make_empty_controller()
    healer = DeterministicHealer(
        popups=[safe_high, unsafe_low],
        matcher=TemplateMatcher(tmp_path),
        ocr=_make_ocr({88: ["POPUP_BOTH"]}),
        controller=ctrl,
        snapshot_dir=tmp_path / "snaps_unsafe_first",
    )
    action = healer.try_recover(make_canvas(bg_bgr=(88, 20, 30)), task_name="supply")
    assert action == RecoveryAction.HARD_GUARDRAIL_ABORT
    assert ctrl.actions == []


def test_healer_save_forensic_snapshot_handles_non_json_values(tmp_path: Path) -> None:
    ctrl = _make_empty_controller()
    healer = DeterministicHealer(
        popups=[],
        matcher=TemplateMatcher(tmp_path),
        ocr=_make_ocr({}),
        controller=ctrl,
        snapshot_dir=tmp_path / "snaps_json",
    )
    snap_dir = healer.save_forensic_snapshot(
        make_canvas(bg_bgr=(10, 20, 30)),
        [],
        task_name="json_test",
        reason="non_json_extra",
        extra_state={"path": Path("foo/bar"), "raw_obj": object()},
    )
    data = json.loads((snap_dir / "state.json").read_text(encoding="utf-8"))
    assert data["extra_state"]["path"] == str(Path("foo/bar"))
    assert "object object" in data["extra_state"]["raw_obj"]


def test_asset_loader_rejects_escaping_template_paths_without_require_templates(
    tmp_path: Path,
) -> None:
    import yaml

    cn_dir = tmp_path / "assets" / "cn"
    (cn_dir / "pages").mkdir(parents=True)
    (cn_dir / "manifest.yaml").write_text(
        "server: cn\ncanonical_width: 1920\ncanonical_height: 1080\nocr_lang: ch\n",
        encoding="utf-8",
    )
    (cn_dir / "pages" / "bad.yaml").write_text(
        yaml.safe_dump(
            {
                "pages": [
                    {
                        "id": "bad_page",
                        "display_name": "Bad",
                        "priority": 1,
                        "anchors": {
                            "mode": "all_of",
                            "items": [
                                {
                                    "kind": "template",
                                    "template": {"name": "esc", "path": "../escape.png"},
                                }
                            ],
                        },
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    loader = AssetLoader(tmp_path / "assets", server="cn")
    errors = loader.validate_asset_pack(require_templates=False)
    assert any("escapes" in err.lower() for err in errors)


def test_page_graph_final_step_landing_stop_event_and_history_clear(tmp_path: Path) -> None:
    btn_rect = Rect(x=150, y=150, w=120, h=60)
    pages = [
        _page_with_ocr("page_a", "ALPHA_SCREEN", [_click_transition("page_b", btn_rect.center)]),
        _page_with_ocr("page_b", "BETA_SCREEN", []),
    ]
    ocr = _make_ocr({11: ["ALPHA_SCREEN"], 22: ["BETA_SCREEN"]})
    state_markers = {"A": (11, 20, 30), "B": (22, 20, 30)}
    ctrl = ScenarioMockController(
        scenario=MockScenario(
            name="final_step",
            initial_state="A",
            states={
                "A": MockState(
                    id="A",
                    transitions=[MockTransition(trigger="click", rect=btn_rect, next_state="B")],
                ),
                "B": MockState(id="B"),
            },
        ),
        frame_provider=lambda s, _c: make_canvas(bg_bgr=state_markers[s]),
    )
    graph = PageGraph(
        pages=pages,
        matcher=TemplateMatcher(tmp_path),
        ocr=ocr,
        controller=ctrl,
        step_sleep_fn=lambda _s: None,
    )
    # Landing on page_b on step 1 with max_steps=1 must return True.
    assert graph.navigate_to("page_b", max_steps=1) is True

    # Already-set stop_event aborts immediately with EmergencyStopError.
    stop_ev = threading.Event()
    stop_ev.set()
    with pytest.raises(EmergencyStopError):
        graph.navigate_to("page_b", max_steps=3, stop_event=stop_ev)

    # Clearing history after DISMISSED_POPUP prevents immediate ping-pong re-trigger.
    popup_healer_calls: list[int] = []
    safe_popup = PopupSpec(
        id="clear_popup",
        priority=10,
        detect=AnchorGroup(items=[AnchorSpec(kind="ocr", ocr_text="ALPHA_SCREEN")]),
        dismiss_action=TransitionAction(kind="press_key", vk_code=0x1B),
        safe=True,
    )

    class _CountingHealer(DeterministicHealer):
        def try_recover(
            self,
            frame: np.ndarray,
            *,
            task_name: str = "unknown",
            annotations: object = (),
        ) -> RecoveryAction:
            popup_healer_calls.append(1)
            return super().try_recover(frame, task_name=task_name, annotations=annotations)  # type: ignore[arg-type]

    cycle_pages = [
        _page_with_ocr("page_a", "ALPHA_SCREEN", [_click_transition("page_b", btn_rect.center)]),
        _page_with_ocr("page_b", "BETA_SCREEN", [_click_transition("page_c", btn_rect.center)]),
        _page_with_ocr("page_c", "GAMMA_SCREEN", []),
    ]
    cycle_ctrl = ScenarioMockController(
        scenario=MockScenario(
            name="ping_pong_clear",
            initial_state="A",
            states={
                "A": MockState(
                    id="A",
                    transitions=[MockTransition(trigger="click", rect=btn_rect, next_state="B")],
                ),
                "B": MockState(
                    id="B",
                    transitions=[MockTransition(trigger="click", rect=btn_rect, next_state="A")],
                ),
                "C": MockState(id="C"),
            },
        ),
        frame_provider=lambda s, _c: make_canvas(bg_bgr=state_markers[s]),
    )
    cycle_healer = _CountingHealer(
        popups=[safe_popup],
        matcher=TemplateMatcher(tmp_path),
        ocr=ocr,
        controller=cycle_ctrl,
        snapshot_dir=tmp_path / "snaps_clear",
        max_failures_before_pause=5,
    )
    cycle_graph = PageGraph(
        pages=cycle_pages,
        matcher=TemplateMatcher(tmp_path),
        ocr=ocr,
        controller=cycle_ctrl,
        healer=cycle_healer,
        step_sleep_fn=lambda _s: None,
    )
    # Steps 1..4 produce A -> B -> A -> B -> A (ping-pong triggers on step 5, clearing history).
    # With max_steps=6, step 6 clicks A -> B without re-triggering healer a second time.
    assert cycle_graph.navigate_to("page_c", max_steps=6, max_retries_per_step=10) is False
    assert len(popup_healer_calls) == 1
