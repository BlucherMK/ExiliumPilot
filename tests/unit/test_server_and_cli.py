"""Unit tests for FastAPI server, LAN security guard, WebSocket hub, Vision ROI API, and CLI."""

from __future__ import annotations

import base64
import json
import os
import threading
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import cv2
import numpy as np
import pytest
import yaml
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect
from typer.testing import CliRunner

from exilium_pilot.core.events import EngineEvent, EventBus
from exilium_pilot.driver.mock import (
    MockScenario,
    MockState,
    MockTransition,
    ScenarioMockController,
)
from exilium_pilot.models.common import Rect, TaskOutcome
from exilium_pilot.models.config import AppConfig
from exilium_pilot.models.vision import OcrBox
from exilium_pilot.navigation.healer import DeterministicHealer
from exilium_pilot.navigation.page_graph import PageGraph
from exilium_pilot.navigation.schema import AnchorGroup, AnchorSpec, PageSpec
from exilium_pilot.tasks.base import BaseTask, TaskContext, TaskResult
from exilium_pilot.tasks.runner import TaskRunner
from exilium_pilot.vision.matcher import TemplateMatcher
from exilium_pilot.vision.ocr import LocalOcrEngine
from tests.fixtures.synthetic import draw_button, make_canvas


class _QuickDummyTask(BaseTask):
    """Minimal task for testing TaskRunner HTTP lifecycle endpoints."""

    def __init__(self, _req: Any, gate: threading.Event | None = None) -> None:
        self._gate = gate

    @property
    def name(self) -> str:
        return "quick_dummy"

    def run(self, ctx: TaskContext) -> TaskResult:
        ctx.emit("INFO", "dummy", "dummy task running")
        if self._gate is not None:
            while not self._gate.is_set():
                ctx.check_cancelled()
                self._gate.wait(0.02)
        return TaskResult(outcome=TaskOutcome.SUCCESS, summary="done", metrics={"runs": 1})


def _build_test_runtime(
    tmp_path: Path,
    *,
    task_gate: threading.Event | None = None,
) -> tuple[Any, EventBus, Path, Path]:
    from exilium_pilot.server.app import EngineRuntime

    assets_root = tmp_path / "assets"
    templates_dir = assets_root / "cn" / "templates"
    templates_dir.mkdir(parents=True, exist_ok=True)
    snapshot_dir = tmp_path / "snapshots"
    snapshot_dir.mkdir(parents=True, exist_ok=True)

    event_bus = EventBus()
    scenario = MockScenario(
        name="unit_test",
        initial_state="lobby",
        states={
            "lobby": MockState(
                id="lobby",
                transitions=[
                    MockTransition(
                        trigger="click",
                        rect=Rect(x=100, y=100, w=200, h=80),
                        next_state="supply_hub",
                    )
                ],
            ),
            "supply_hub": MockState(id="supply_hub"),
        },
    )
    frame = make_canvas((30, 40, 50))
    draw_button(frame, Rect(x=200, y=150, w=240, h=90), (40, 120, 200), "START")
    controller = ScenarioMockController(
        scenario,
        frame_provider=lambda _state, _counters: frame.copy(),
        event_bus=event_bus,
    )
    matcher = TemplateMatcher(templates_dir, event_bus=event_bus)
    ocr = LocalOcrEngine(
        backend=lambda _img: [
            OcrBox(text="战役推进", box=Rect(x=1420, y=140, w=180, h=40), confidence=0.96)
        ],
        event_bus=event_bus,
    )
    healer = DeterministicHealer(
        popups=[],
        matcher=matcher,
        ocr=ocr,
        controller=controller,
        snapshot_dir=snapshot_dir,
        event_bus=event_bus,
    )
    pages = [
        PageSpec(
            id="lobby",
            display_name="Lobby",
            priority=10,
            anchors=AnchorGroup(
                mode="all_of",
                items=[
                    AnchorSpec(
                        kind="ocr",
                        ocr_text="战役推进",
                        ocr_roi=Rect(x=1400, y=120, w=460, h=220),
                    )
                ],
            ),
        )
    ]
    page_graph = PageGraph(pages, matcher, ocr, controller, healer=healer, event_bus=event_bus)
    config = AppConfig()

    def _ctx_factory(stop_event: threading.Event) -> TaskContext:
        return TaskContext(
            controller=controller,
            matcher=matcher,
            ocr=ocr,
            page_graph=page_graph,
            healer=healer,
            safety=config.safety,
            event_bus=event_bus,
            stop_event=stop_event,
        )

    runner = TaskRunner(
        context_factory=_ctx_factory,
        event_bus=event_bus,
        task_builders={"supply": lambda req: _QuickDummyTask(req, gate=task_gate)},
    )
    runtime = EngineRuntime(
        config=config,
        controller=controller,
        matcher=matcher,
        ocr=ocr,
        page_graph=page_graph,
        healer=healer,
        runner=runner,
        event_bus=event_bus,
        assets_root=assets_root,
        snapshot_dir=snapshot_dir,
        mock_mode=True,
    )
    return runtime, event_bus, templates_dir, snapshot_dir


def test_loopback_allows_local_access_without_token(tmp_path: Path) -> None:
    from exilium_pilot.server.app import create_app
    from exilium_pilot.server.auth import ServerSecurityConfig, is_loopback_host

    assert is_loopback_host("127.0.0.1") is True
    assert is_loopback_host("::1") is True
    assert is_loopback_host("localhost") is True
    assert is_loopback_host("0.0.0.0") is False
    assert is_loopback_host("192.168.1.25") is False

    runtime, _, _, _ = _build_test_runtime(tmp_path)
    security, generated = ServerSecurityConfig.resolve("127.0.0.1")
    assert generated is False
    assert security.api_token is None

    app = create_app(runtime, security=security, web_dist_dir=tmp_path / "no_dist")
    with TestClient(app) as client:
        root = client.get("/")
        assert root.status_code == 200
        assert root.json()["name"] == "ExiliumPilot"

        status_resp = client.get("/api/status")
        assert status_resp.status_code == 200
        body = status_resp.json()
        assert body["mock_mode"] is True
        assert body["server"] == "cn"
        assert body["safety"]["forbid_collapse_pieces"] is True
        assert body["security"] == {
            "host": "127.0.0.1",
            "lan_readonly": False,
            "auth_required": False,
        }

        start_resp = client.post(
            "/api/tasks/start",
            json={"kind": "supply", "resource_type": "combat_report", "target_runs": 1},
        )
        assert start_resp.status_code == 200
        assert start_resp.json()["started"] is True
        runtime.runner.wait_until_idle(timeout=3.0)

        events_resp = client.get("/api/events")
        assert events_resp.status_code == 200
        assert len(events_resp.json()) >= 1


def test_non_loopback_requires_bearer_token_and_readonly_blocks_mutations(tmp_path: Path) -> None:
    from exilium_pilot.server.app import create_app
    from exilium_pilot.server.auth import ServerSecurityConfig

    # Auto-generates token when binding non-loopback without explicit token or readonly flag.
    auto_sec, auto_generated = ServerSecurityConfig.resolve("0.0.0.0")
    assert auto_generated is True
    assert auto_sec.api_token is not None
    assert len(auto_sec.api_token) >= 24

    # Explicit token mode rejects unauthenticated calls with 401 and accepts valid Bearer token.
    runtime, _, _, _ = _build_test_runtime(tmp_path)
    token_sec, generated = ServerSecurityConfig.resolve("0.0.0.0", api_token="secret")
    assert generated is False
    app_token = create_app(runtime, security=token_sec, web_dist_dir=tmp_path / "no_dist")

    with TestClient(app_token) as client:
        assert client.get("/api/status").status_code == 401
        assert (
            client.get("/api/status", headers={"Authorization": "Bearer wrong"}).status_code == 401
        )
        assert (
            client.post(
                "/api/tasks/start",
                json={"kind": "supply", "resource_type": "combat_report"},
            ).status_code
            == 401
        )

        headers = {"Authorization": "Bearer secret"}
        ok_status = client.get("/api/status", headers=headers)
        assert ok_status.status_code == 200
        assert ok_status.json()["security"]["auth_required"] is True

        ok_start = client.post(
            "/api/tasks/start",
            json={"kind": "supply", "resource_type": "combat_report", "target_runs": 1},
            headers=headers,
        )
        assert ok_start.status_code == 200
        runtime.runner.wait_until_idle(timeout=3.0)

    # LAN read-only mode allows GET/capture viewing and blocks all mutations with 403.
    ro_sec, ro_generated = ServerSecurityConfig.resolve("0.0.0.0", lan_readonly=True)
    assert ro_generated is False
    assert ro_sec.lan_readonly is True
    app_ro = create_app(runtime, security=ro_sec, web_dist_dir=tmp_path / "no_dist")

    with TestClient(app_ro) as client:
        assert client.get("/api/status").status_code == 200
        assert client.post("/api/vision/capture").status_code == 200

        assert (
            client.post(
                "/api/tasks/start",
                json={"kind": "supply", "resource_type": "combat_report"},
            ).status_code
            == 403
        )
        assert client.put("/api/config", json=AppConfig().model_dump(mode="json")).status_code == (
            403
        )
        assert (
            client.post(
                "/api/vision/templates",
                json={"name": "buttons/ok", "roi": {"x": 10, "y": 10, "w": 40, "h": 40}},
            ).status_code
            == 403
        )


def test_put_config_rejects_unlocking_immutable_safety_locks(tmp_path: Path) -> None:
    from exilium_pilot.server.app import create_app
    from exilium_pilot.server.auth import ServerSecurityConfig

    runtime, _, _, _ = _build_test_runtime(tmp_path)
    app = create_app(
        runtime,
        security=ServerSecurityConfig(host="127.0.0.1"),
        web_dist_dir=tmp_path / "no_dist",
    )

    with TestClient(app) as client:
        bad_collapse = AppConfig().model_dump(mode="json")
        bad_collapse["safety"]["forbid_collapse_pieces"] = False
        assert client.put("/api/config", json=bad_collapse).status_code == 422

        bad_core = AppConfig().model_dump(mode="json")
        bad_core["safety"]["forbid_neural_core"] = False
        assert client.put("/api/config", json=bad_core).status_code == 422

        bad_stamina = AppConfig().model_dump(mode="json")
        bad_stamina["safety"]["allow_stamina_refill"] = True
        assert client.put("/api/config", json=bad_stamina).status_code == 422

        valid = AppConfig().model_dump(mode="json")
        valid["safety"]["min_gold_reserve"] = 80_000
        valid["server"] = "global"
        ok = client.put("/api/config", json=valid)
        assert ok.status_code == 200
        assert ok.json()["safety"]["min_gold_reserve"] == 80_000
        assert ok.json()["server"] == "global"
        assert runtime.config.server == "global"


def test_vision_template_save_blocks_path_traversal(tmp_path: Path) -> None:
    from exilium_pilot.server.app import create_app
    from exilium_pilot.server.auth import ServerSecurityConfig

    runtime, _, templates_dir, snapshot_dir = _build_test_runtime(tmp_path)
    app = create_app(
        runtime,
        security=ServerSecurityConfig(host="127.0.0.1"),
        web_dist_dir=tmp_path / "no_dist",
    )

    # Create a snapshot folder to also check snapshot download traversal defense.
    snap = snapshot_dir / "snap_001"
    snap.mkdir()
    (snap / "state.json").write_text(json.dumps({"page_id": "lobby"}), encoding="utf-8")

    # Build a distinct synthetic image and pass as image_b64 to verify exact 1080p ROI crop.
    source_frame = make_canvas((12, 24, 36))
    roi = Rect(x=200, y=150, w=180, h=70)
    draw_button(source_frame, roi, (50, 160, 220), "GO")
    ok, png_buf = cv2.imencode(".png", source_frame)
    assert ok
    img_b64 = base64.b64encode(png_buf.tobytes()).decode("ascii")

    with TestClient(app) as client:
        for bad_name in (
            "../../evil",
            "/abs/path",
            r"C:\evil",
            "buttons/../escape",
            "",
            "has space/btn",
            "foo.jpg",
        ):
            resp = client.post(
                "/api/vision/templates",
                json={
                    "name": bad_name,
                    "roi": roi.model_dump(),
                    "image_b64": img_b64,
                },
            )
            assert resp.status_code == 400, (
                f"Expected 400 for name={bad_name!r}, got {resp.status_code}"
            )

        # Optional symlink escape check (skip if OS denies unprivileged symlinks).
        outside_dir = tmp_path / "outside"
        outside_dir.mkdir()
        link_dir = templates_dir / "escape_link"
        try:
            os.symlink(outside_dir, link_dir, target_is_directory=True)
        except OSError:
            pass
        else:
            symlink_resp = client.post(
                "/api/vision/templates",
                json={"name": "escape_link/pwn", "roi": roi.model_dump(), "image_b64": img_b64},
            )
            assert symlink_resp.status_code == 400
            assert not (outside_dir / "pwn.png").exists()

        # Valid save writes PNG inside templates_dir and returns parseable AnchorSpec YAML.
        saved_resp = client.post(
            "/api/vision/templates",
            json={
                "name": "buttons/start_battle",
                "roi": roi.model_dump(),
                "image_b64": img_b64,
                "threshold": 0.86,
            },
        )
        assert saved_resp.status_code == 200
        payload = saved_resp.json()
        assert payload["saved_path"] == "buttons/start_battle.png"
        assert payload["roi"] == roi.model_dump()

        target = templates_dir / "buttons" / "start_battle.png"
        assert target.is_file()
        cropped = cv2.imdecode(np.frombuffer(target.read_bytes(), dtype=np.uint8), cv2.IMREAD_COLOR)
        assert cropped is not None
        assert cropped.shape == (roi.h, roi.w, 3)
        expected = source_frame[roi.y : roi.y2, roi.x : roi.x2]
        assert np.array_equal(cropped, expected)

        parsed_anchor = AnchorSpec.model_validate(yaml.safe_load(payload["yaml_snippet"]))
        assert parsed_anchor.kind == "template"
        assert parsed_anchor.template is not None
        assert parsed_anchor.template.path == "buttons/start_battle.png"
        assert parsed_anchor.template.roi == roi
        assert parsed_anchor.template.threshold == pytest.approx(0.86)

        # Snapshot listing & traversal protection.
        snaps = client.get("/api/snapshots")
        assert snaps.status_code == 200
        assert snaps.json()[0]["id"] == "snap_001"
        assert snaps.json()[0]["state"] == {"page_id": "lobby"}
        assert client.get("/api/snapshots/snap_001/state.json").status_code == 200
        assert client.get("/api/snapshots/snap_001/C:evil").status_code == 400
        assert client.get("/api/snapshots/%2e%2e/secret.txt").status_code == 400


def test_websocket_stream_auth_and_event_delivery(tmp_path: Path) -> None:
    from exilium_pilot.server.app import create_app
    from exilium_pilot.server.auth import ServerSecurityConfig

    runtime, event_bus, _, _ = _build_test_runtime(tmp_path)
    app_local = create_app(
        runtime,
        security=ServerSecurityConfig(host="127.0.0.1"),
        web_dist_dir=tmp_path / "no_dist",
    )

    with TestClient(app_local) as client:
        with client.websocket_connect("/ws/stream") as ws:
            initial = ws.receive_json()
            assert initial["type"] == "status"
            event_bus.publish(
                EngineEvent(
                    timestamp=datetime.now(UTC),
                    level="INFO",
                    category="test.ws",
                    message="hello stream",
                    payload={"seq": 1},
                )
            )
            msg = ws.receive_json()
            assert msg["type"] == "event"
            assert msg["data"]["category"] == "test.ws"
            assert msg["data"]["message"] == "hello stream"

        # Allow disconnect cleanup task to settle and verify zero leaked subscribers.
        deadline = time.monotonic() + 1.0
        while event_bus.subscriber_count > 0 and time.monotonic() < deadline:
            time.sleep(0.01)
        assert event_bus.subscriber_count == 0

    app_auth = create_app(
        runtime,
        security=ServerSecurityConfig(host="0.0.0.0", api_token="secret"),
        web_dist_dir=tmp_path / "no_dist",
    )
    with TestClient(app_auth) as client:
        with pytest.raises(WebSocketDisconnect) as exc_info, client.websocket_connect("/ws/stream"):
            pass
        assert exc_info.value.code == 1008

        with client.websocket_connect("/ws/stream?token=secret") as ws:
            first = ws.receive_json()
            assert first["type"] == "status"

    app_ro = create_app(
        runtime,
        security=ServerSecurityConfig(host="0.0.0.0", lan_readonly=True),
        web_dist_dir=tmp_path / "no_dist",
    )
    with TestClient(app_ro) as client, client.websocket_connect("/ws/stream") as ws:
        assert ws.receive_json()["type"] == "status"
        ws.send_json({"type": "control", "command": "start"})
        err = ws.receive_json()
        assert err["type"] == "error"
        assert err["data"]["code"] == 403


def test_cli_verify_assets_and_replay_exit_zero() -> None:
    from exilium_pilot.cli import app as cli_app

    runner = CliRunner()
    verify_res = runner.invoke(cli_app, ["verify-assets", "--server", "cn", "--assets", "assets"])
    assert verify_res.exit_code == 0, verify_res.output

    replay_res = runner.invoke(
        cli_app,
        ["replay", "tests/fixtures/demo_scenario.yaml", "--assets", "assets"],
    )
    assert replay_res.exit_code == 0, replay_res.output
