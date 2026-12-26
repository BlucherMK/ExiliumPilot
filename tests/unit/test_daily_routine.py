"""Unit and API tests for customizable daily routine presets and DailyRoutineTask."""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from fastapi.testclient import TestClient

from exilium_pilot.core.events import EventBus
from exilium_pilot.driver.mock import (
    MockScenario,
    MockState,
    MockTransition,
    ScenarioMockController,
)
from exilium_pilot.models.common import Rect, TaskOutcome
from exilium_pilot.models.config import SafetyPolicy
from exilium_pilot.models.tasks import (
    DailyRoutineConfig,
    DailyRoutinePreset,
    DailyStepConfig,
    DailyStepStatus,
)
from exilium_pilot.models.vision import OcrBox
from exilium_pilot.navigation.assets import AssetLoader
from exilium_pilot.navigation.healer import DeterministicHealer, HardGuardrailError
from exilium_pilot.navigation.page_graph import PageGraph
from exilium_pilot.server.app import build_runtime, create_app
from exilium_pilot.tasks.base import TaskContext
from exilium_pilot.tasks.daily import DailyRoutineTask
from exilium_pilot.tasks.daily_presets import DEFAULT_DAILY_PRESET_ID, DailyPresetStore
from exilium_pilot.vision.matcher import TemplateMatcher
from exilium_pilot.vision.ocr import LocalOcrEngine


def _make_daily_scenario() -> MockScenario:
    back_rect = Rect(x=60, y=20, w=80, h=80)
    return MockScenario(
        name="daily_routine_mock",
        initial_state="lobby",
        states={
            "lobby": MockState(
                id="lobby",
                transitions=[
                    MockTransition(
                        trigger="click",
                        rect=Rect(x=1380, y=820, w=80, h=80),
                        next_state="platoon_hub",
                    ),
                    MockTransition(
                        trigger="click",
                        rect=Rect(x=1580, y=560, w=80, h=80),
                        next_state="dispatch_orders",
                    ),
                    MockTransition(
                        trigger="click",
                        rect=Rect(x=1740, y=680, w=80, h=80),
                        next_state="shop_hub",
                    ),
                    MockTransition(
                        trigger="click",
                        rect=Rect(x=80, y=220, w=80, h=80),
                        next_state="mail_box",
                    ),
                    MockTransition(
                        trigger="click",
                        rect=Rect(x=80, y=360, w=80, h=80),
                        next_state="daily_missions",
                    ),
                ],
            ),
            "platoon_hub": MockState(
                id="platoon_hub",
                transitions=[
                    MockTransition(trigger="click", rect=back_rect, next_state="lobby"),
                ],
            ),
            "dispatch_orders": MockState(
                id="dispatch_orders",
                transitions=[
                    MockTransition(trigger="click", rect=back_rect, next_state="lobby"),
                ],
            ),
            "shop_hub": MockState(
                id="shop_hub",
                transitions=[
                    MockTransition(trigger="click", rect=back_rect, next_state="lobby"),
                ],
            ),
            "mail_box": MockState(
                id="mail_box",
                transitions=[
                    MockTransition(trigger="click", rect=back_rect, next_state="lobby"),
                ],
            ),
            "daily_missions": MockState(
                id="daily_missions",
                transitions=[
                    MockTransition(trigger="click", rect=back_rect, next_state="lobby"),
                ],
            ),
        },
    )


def _box(text: str, x: int, y: int, w: int = 160, h: int = 50) -> OcrBox:
    return OcrBox(text=text, box=Rect(x=x, y=y, w=w, h=h), confidence=0.96)


def test_daily_preset_store_crud_and_default_switch(tmp_path: Path) -> None:
    store_path = tmp_path / "daily_presets.json"
    store = DailyPresetStore(store_path)

    initial = store.list_presets()
    assert initial.default_preset_id == DEFAULT_DAILY_PRESET_ID
    assert len(initial.presets) == 1
    assert initial.presets[0].builtin is True
    assert len(initial.presets[0].steps) == 7

    # Create a custom express preset and make it default
    express = DailyRoutinePreset(
        id="express_collect",
        name="极速收菜",
        description="仅跑班组与邮箱",
        steps=[
            DailyStepConfig(id="s1", kind="platoon_checkin", label="班组签到"),
            DailyStepConfig(id="s2", kind="mail_claim", label="邮箱领取"),
        ],
    )
    after_save = store.upsert_preset(express, set_as_default=True)
    assert after_save.default_preset_id == "express_collect"
    assert len(after_save.presets) == 2

    # Reload from disk to confirm atomic persistence
    reloaded = DailyPresetStore(store_path)
    resolved_default = reloaded.resolve_request(DailyRoutineConfig())
    assert resolved_default.preset_id == "express_collect"
    assert resolved_default.steps is not None
    assert [s.id for s in resolved_default.steps] == ["s1", "s2"]

    # Built-in default preset cannot be deleted
    with pytest.raises(ValueError, match="Built-in"):
        reloaded.delete_preset(DEFAULT_DAILY_PRESET_ID)

    # Deleting current default falls back to remaining preset cleanly
    after_del = reloaded.delete_preset("express_collect")
    assert after_del.default_preset_id == DEFAULT_DAILY_PRESET_ID
    assert len(after_del.presets) == 1


def test_daily_routine_executes_steps_skips_paid_shop_and_honors_danger_guard(
    tmp_path: Path, event_bus: EventBus
) -> None:
    loader = AssetLoader(Path("assets"), server="cn")
    manifest = loader.load_manifest()
    pages = loader.load_pages()
    popups = loader.load_popups()

    scenario = _make_daily_scenario()
    controller = ScenarioMockController(scenario, event_bus=event_bus, dry_run=False)

    # Dynamic OCR stub driven by controller.current_state
    shop_mode = {"has_free": False, "danger": False}

    def ocr_backend(_img: np.ndarray) -> list[OcrBox]:
        st = controller.current_state
        if st == "lobby":
            return [_box("战役推进", 1450, 150)]
        if st == "platoon_hub":
            return [_box("班组要务", 150, 100), _box("签到", 1200, 600)]
        if st == "dispatch_orders":
            return [
                _box("每日订单", 120, 60),
                _box("一键领取", 1300, 820),
                _box("一键派遣", 1550, 820),
            ]
        if st == "shop_hub":
            if shop_mode["danger"]:
                return [_box("商城", 120, 60), _box("免费", 700, 500), _box("坍塌晶条", 860, 480)]
            if shop_mode["has_free"]:
                return [_box("商城", 120, 60), _box("免费", 700, 500)]
            return [_box("商城", 120, 60), _box("68元礼包", 700, 500)]
        if st == "mail_box":
            return [_box("邮箱", 120, 60), _box("一键领取", 240, 920)]
        if st == "daily_missions":
            return [_box("委托", 120, 60), _box("一键领取", 1500, 880)]
        return []

    matcher = TemplateMatcher(loader.templates_dir, event_bus=event_bus)
    ocr = LocalOcrEngine(backend=ocr_backend, event_bus=event_bus)
    healer = DeterministicHealer(
        popups=popups,
        matcher=matcher,
        ocr=ocr,
        controller=controller,
        snapshot_dir=tmp_path / "snaps",
        event_bus=event_bus,
        danger_keywords=manifest.danger_keywords,
    )
    page_graph = PageGraph(pages, matcher, ocr, controller, healer=healer, event_bus=event_bus)

    progress_history: list[dict[str, Any]] = []
    ctx = TaskContext(
        controller=controller,
        matcher=matcher,
        ocr=ocr,
        page_graph=page_graph,
        healer=healer,
        safety=SafetyPolicy(),
        event_bus=event_bus,
        stop_event=threading.Event(),
        sleep_fn=lambda _s: None,
        update_progress_callback=progress_history.append,
    )

    cfg = DailyRoutineConfig(
        preset_id="custom_test",
        preset_name="测试自定义一条龙",
        steps=[
            DailyStepConfig(id="p1", kind="platoon_checkin", label="班组签到"),
            DailyStepConfig(id="d1", kind="dispatch_orders", label="每日订单"),
            DailyStepConfig(id="s1", kind="shop_free_pack", label="商城免费包"),
            DailyStepConfig(id="m1", kind="mail_claim", label="邮箱领取", enabled=False),
            DailyStepConfig(id="r1", kind="daily_rewards", label="日常领奖"),
            DailyStepConfig(
                id="c1",
                kind="custom_action",
                label="自定义邮件补领",
                target_page="mail_box",
                click_keywords=["一键领取"],
            ),
        ],
    )

    res = DailyRoutineTask(cfg).run(ctx)
    assert res.outcome == TaskOutcome.SUCCESS
    assert res.metrics["done_count"] == 4
    assert res.metrics["skipped_count"] == 2  # shop (no 免费) + disabled mail
    assert res.metrics["failed_count"] == 0
    step_by_id = {s["step_id"]: s for s in res.metrics["steps"]}
    assert step_by_id["s1"]["status"] == DailyStepStatus.SKIPPED.value
    assert step_by_id["m1"]["status"] == DailyStepStatus.SKIPPED.value
    assert step_by_id["c1"]["status"] == DailyStepStatus.DONE.value
    assert len(progress_history) >= 5

    # Danger guardrail must immediately halt the whole routine (never swallowed by continue_on_step_error)
    shop_mode["danger"] = True
    controller.current_state = "lobby"
    danger_cfg = DailyRoutineConfig(
        preset_id="danger_test",
        continue_on_step_error=True,
        steps=[
            DailyStepConfig(id="s1", kind="shop_free_pack", label="商城免费包"),
            DailyStepConfig(id="r1", kind="daily_rewards", label="日常领奖"),
        ],
    )
    with pytest.raises(HardGuardrailError):
        DailyRoutineTask(danger_cfg).run(ctx)


def test_daily_presets_rest_api_and_start_default(tmp_path: Path) -> None:
    runtime = build_runtime(
        assets_root=Path("assets"),
        snapshot_dir=tmp_path / "data" / "snapshots",
        mock_mode=True,
        ocr_backend=lambda _img: [],
    )
    app = create_app(runtime)
    with TestClient(app) as client:
        res = client.get("/api/daily/presets")
        assert res.status_code == 200
        body = res.json()
        assert body["default_preset_id"] == DEFAULT_DAILY_PRESET_ID
        assert len(body["presets"]) == 1

        # Save a custom preset and set it as default
        put_res = client.put(
            "/api/daily/presets/my_fast_daily",
            json={
                "name": "我的极速一条龙",
                "description": "只做邮箱",
                "continue_on_step_error": True,
                "set_as_default": True,
                "steps": [
                    {
                        "id": "mail_only",
                        "kind": "mail_claim",
                        "label": "邮箱一键领取",
                        "enabled": True,
                    }
                ],
            },
        )
        assert put_res.status_code == 200
        assert put_res.json()["default_preset_id"] == "my_fast_daily"

        # Starting daily_routine with no preset_id automatically runs the active default preset
        start_res = client.post("/api/tasks/start", json={"kind": "daily_routine"})
        assert start_res.status_code == 200
        assert start_res.json()["started"] is True
        result = runtime.runner.wait_until_idle(timeout=5.0)
        assert result is not None
        assert result.metrics["preset_id"] == "my_fast_daily"

        # Switch default back and delete custom preset
        def_res = client.post(f"/api/daily/presets/{DEFAULT_DAILY_PRESET_ID}/default")
        assert def_res.status_code == 200
        assert def_res.json()["default_preset_id"] == DEFAULT_DAILY_PRESET_ID

        del_res = client.delete("/api/daily/presets/my_fast_daily")
        assert del_res.status_code == 200
        assert len(del_res.json()["presets"]) == 1

        # Unknown preset_id returns 404 on start
        bad_start = client.post(
            "/api/tasks/start",
            json={"kind": "daily_routine", "preset_id": "nonexistent"},
        )
        assert bad_start.status_code == 404
