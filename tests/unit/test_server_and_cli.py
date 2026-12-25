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
from exilium_pilot.driver.hotkey import GlobalEmergencyStop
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
    emergency_stop: GlobalEmergencyStop | None = None,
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
        emergency_stop=emergency_stop,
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
        emergency_stop=emergency_stop,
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
        emergency_stop=emergency_stop,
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
        import httpx

        assert (
            client.get(
                "/api/status",
                headers=httpx.Headers([(b"authorization", b"Bearer caf\xe9")]),
            ).status_code
            == 401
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

    gate = threading.Event()
    runtime, _, _, _ = _build_test_runtime(tmp_path, task_gate=gate)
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

        # Missing target server asset pack returns 400 and does NOT mutate runtime config.
        missing_server = AppConfig().model_dump(mode="json")
        missing_server["server"] = "global"
        assert client.put("/api/config", json=missing_server).status_code == 400
        assert runtime.config.server == "cn"

        # Valid update propagates safety.dry_run directly to the live controller.
        valid = AppConfig().model_dump(mode="json")
        valid["safety"]["min_gold_reserve"] = 80_000
        valid["safety"]["dry_run"] = True
        ok = client.put("/api/config", json=valid)
        assert ok.status_code == 200
        assert ok.json()["safety"]["min_gold_reserve"] == 80_000
        assert ok.json()["safety"]["dry_run"] is True
        assert runtime.controller.is_dry_run is True

        valid["safety"]["dry_run"] = False
        assert client.put("/api/config", json=valid).status_code == 200
        assert runtime.controller.is_dry_run is False

        # Config update while a task is RUNNING is rejected with 409 Conflict.
        start_resp = client.post(
            "/api/tasks/start",
            json={"kind": "supply", "resource_type": "combat_report", "target_runs": 1},
        )
        assert start_resp.status_code == 200
        try:
            busy_resp = client.put("/api/config", json=valid)
            assert busy_resp.status_code == 409
        finally:
            gate.set()
            runtime.runner.wait_until_idle(timeout=3.0)

        # Valid global asset pack performs an atomic swap and clears the old matcher cache.
        global_pages = runtime.assets_root / "global" / "pages"
        global_pages.mkdir(parents=True)
        (runtime.assets_root / "global" / "manifest.yaml").write_text(
            "server: global\ncanonical_width: 1920\ncanonical_height: 1080\nocr_lang: en\n",
            encoding="utf-8",
        )
        (global_pages / "lobby.yaml").write_text(
            yaml.safe_dump(
                {
                    "pages": [
                        {
                            "id": "lobby",
                            "display_name": "Lobby",
                            "priority": 10,
                            "anchors": {
                                "mode": "all_of",
                                "items": [{"kind": "ocr", "ocr_text": "Campaign"}],
                            },
                        }
                    ]
                }
            ),
            encoding="utf-8",
        )
        old_matcher = runtime.matcher
        old_matcher._cache["dummy"] = np.zeros((1, 1, 3), dtype=np.uint8)
        valid["server"] = "global"
        switched = client.put("/api/config", json=valid)
        assert switched.status_code == 200
        assert runtime.config.server == "global"
        assert runtime.matcher is not old_matcher
        assert old_matcher._cache == {}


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
            "CON",
            "buttons/nul",
            "com1",
            "LPT9.png",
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

        oversized_resp = client.post(
            "/api/vision/templates",
            json={
                "name": "buttons/too_big",
                "roi": roi.model_dump(),
                "image_b64": "A" * 28_000_200,
            },
        )
        assert oversized_resp.status_code == 400

        # Snapshot listing & traversal protection.
        snaps = client.get("/api/snapshots")
        assert snaps.status_code == 200
        assert snaps.json()[0]["id"] == "snap_001"
        assert snaps.json()[0]["state"] == {"page_id": "lobby"}
        snap_file = client.get("/api/snapshots/snap_001/state.json")
        assert snap_file.status_code == 200
        assert snap_file.headers.get("x-content-type-options") == "nosniff"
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

        with (
            pytest.raises(WebSocketDisconnect) as exc_non_ascii,
            client.websocket_connect("/ws/stream?token=中文"),
        ):
            pass
        assert exc_non_ascii.value.code == 1008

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


def test_app_lifespan_starts_and_stops_emergency_stop(tmp_path: Path) -> None:
    from exilium_pilot.server.app import create_app
    from exilium_pilot.server.auth import ServerSecurityConfig

    polls = 0
    polled = threading.Event()

    def _fake_key_state(_vk: int) -> int:
        nonlocal polls
        polls += 1
        polled.set()
        return 0

    stop = GlobalEmergencyStop(poll_interval_sec=0.01, key_state_fn=_fake_key_state)
    runtime, _, _, _ = _build_test_runtime(tmp_path, emergency_stop=stop)
    app = create_app(
        runtime,
        security=ServerSecurityConfig(host="127.0.0.1"),
        web_dist_dir=tmp_path / "no_dist",
    )

    with TestClient(app):
        assert polled.wait(timeout=1.0), "Expected GlobalEmergencyStop polling to start in lifespan"
        assert stop._thread is not None and stop._thread.is_alive()

    assert stop._thread is None
    assert polls >= 1


@pytest.mark.asyncio
async def test_websocket_hub_serializes_concurrent_sends() -> None:
    import asyncio

    from exilium_pilot.server.ws import WebSocketHub

    active = 0
    max_active = 0

    class _FakeWebSocket:
        async def accept(self) -> None:
            return None

        async def send_json(self, _payload: dict[str, Any]) -> None:
            nonlocal active, max_active
            active += 1
            max_active = max(max_active, active)
            await asyncio.sleep(0.02)
            active -= 1

    hub = WebSocketHub()
    ws: Any = _FakeWebSocket()
    await hub.connect(ws)
    results = await asyncio.gather(
        hub.send_json_safe(ws, {"n": 1}),
        hub.send_json_safe(ws, {"n": 2}),
        hub.send_json_safe(ws, {"n": 3}),
    )
    assert results == [True, True, True]
    assert max_active == 1


def test_fastapi_serves_built_webui_without_hijacking_api(tmp_path: Path) -> None:
    from exilium_pilot.server.app import create_app
    from exilium_pilot.server.auth import ServerSecurityConfig

    real_dist = Path(__file__).resolve().parents[2] / "web" / "dist"
    if (real_dist / "index.html").is_file():
        dist_dir = real_dist
    else:
        dist_dir = tmp_path / "dist"
        (dist_dir / "assets").mkdir(parents=True, exist_ok=True)
        (dist_dir / "index.html").write_text(
            "<!doctype html><html><head><title>ExiliumPilot</title></head>"
            '<body><div id="root"></div></body></html>',
            encoding="utf-8",
        )
        (dist_dir / "assets" / "bundle.js").write_text("console.log('ok');", encoding="utf-8")

    runtime, _, _, _ = _build_test_runtime(tmp_path)
    app = create_app(
        runtime,
        security=ServerSecurityConfig(host="127.0.0.1"),
        web_dist_dir=dist_dir,
    )

    with TestClient(app) as client:
        root = client.get("/")
        assert root.status_code == 200
        assert "text/html" in root.headers["content-type"]
        assert '<div id="root"></div>' in root.text
        assert "ExiliumPilot" in root.text

        spa_route = client.get("/tasks")
        assert spa_route.status_code == 200
        assert "text/html" in spa_route.headers["content-type"]

        api_404 = client.get("/api/nonexistent")
        assert api_404.status_code == 404
        assert api_404.json() == {"detail": "Not Found"}

        ws_404 = client.get("/ws/nonexistent")
        assert ws_404.status_code == 404
        assert ws_404.json() == {"detail": "Not Found"}

        js_assets = sorted((dist_dir / "assets").glob("*.js"))
        assert js_assets, "Expected built JS bundle under dist/assets/"
        asset_resp = client.get(f"/assets/{js_assets[0].name}")
        assert asset_resp.status_code == 200
        assert "javascript" in asset_resp.headers["content-type"]

        traversal = client.get("/%2e%2e/pyproject.toml")
        assert traversal.status_code == 200
        assert "[project]" not in traversal.text
        assert '<div id="root"></div>' in traversal.text

        status_resp = client.get("/api/status")
        assert status_resp.status_code == 200
        assert status_resp.json()["server"] == "cn"


def test_stop_and_idle_emergency_stop_do_not_block_vision_capture(tmp_path: Path) -> None:
    from exilium_pilot.server.app import create_app
    from exilium_pilot.server.auth import ServerSecurityConfig

    gate = threading.Event()
    stop = GlobalEmergencyStop(key_state_fn=lambda _vk: 0)
    runtime, _, _, _ = _build_test_runtime(tmp_path, task_gate=gate, emergency_stop=stop)
    app = create_app(
        runtime,
        security=ServerSecurityConfig(host="127.0.0.1"),
        web_dist_dir=tmp_path / "no_dist",
    )

    with TestClient(app) as client:
        start_resp = client.post(
            "/api/tasks/start",
            json={"kind": "supply", "resource_type": "combat_report", "target_runs": 1},
        )
        assert start_resp.status_code == 200

        stop_resp = client.post("/api/tasks/stop")
        assert stop_resp.status_code == 200
        assert stop.is_triggered is False

        cap_after_stop = client.post("/api/vision/capture")
        assert cap_after_stop.status_code == 200

        # Simulate physical F10 pressed while idle; Vision Studio capture still succeeds.
        stop.trigger()
        assert stop.is_triggered is True
        cap_after_idle_latch = client.post("/api/vision/capture")
        assert cap_after_idle_latch.status_code == 200
        assert stop.is_triggered is False


def test_server_security_config_rejects_unauthenticated_lan_write() -> None:
    from pydantic import ValidationError

    from exilium_pilot.server.auth import ServerSecurityConfig

    with pytest.raises(ValidationError, match="api_token"):
        ServerSecurityConfig(host="0.0.0.0")
    with pytest.raises(ValidationError, match="api_token"):
        ServerSecurityConfig(host="192.168.1.50", api_token="   ", lan_readonly=False)
    assert ServerSecurityConfig(host="0.0.0.0", lan_readonly=True).lan_readonly is True
    assert ServerSecurityConfig(host="0.0.0.0", api_token="tok123").auth_required is True


def test_runtime_mode_hot_switch_respects_busy_and_readonly(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import exilium_pilot.server.app as app_module
    from exilium_pilot.server.app import create_app
    from exilium_pilot.server.auth import ServerSecurityConfig

    gate = threading.Event()
    runtime, _, _, _ = _build_test_runtime(tmp_path, task_gate=gate)
    runtime.assets_root = Path(__file__).resolve().parents[2] / "assets"

    # Stub Win32 controller builder so tests never touch live Windows handles.
    def _fake_win32_builder(cfg, es, bus):
        return ScenarioMockController(
            MockScenario(
                name="fake_live", initial_state="lobby", states={"lobby": MockState(id="lobby")}
            ),
            emergency_stop=es,
            dry_run=cfg.safety.dry_run,
            event_bus=bus,
        )

    monkeypatch.setattr(app_module, "_build_win32_controller", _fake_win32_builder)

    app = create_app(
        runtime,
        security=ServerSecurityConfig(host="127.0.0.1"),
        web_dist_dir=tmp_path / "no_dist",
    )
    with TestClient(app) as client:
        assert client.get("/api/status").json()["mock_mode"] is True

        # Switch mock -> live
        live_resp = client.post("/api/runtime/mode", json={"mock_mode": False})
        assert live_resp.status_code == 200
        assert live_resp.json()["mock_mode"] is False
        assert runtime.mock_mode is False

        # Idempotent same-mode switch
        same_resp = client.post("/api/runtime/mode", json={"mock_mode": False})
        assert same_resp.status_code == 200
        assert same_resp.json()["mock_mode"] is False

        # Start a blocking task and verify 409 conflict during RUNNING
        start_resp = client.post(
            "/api/tasks/start",
            json={"kind": "supply", "resource_type": "combat_report", "target_runs": 1},
        )
        assert start_resp.status_code == 200
        busy_resp = client.post("/api/runtime/mode", json={"mock_mode": True})
        assert busy_resp.status_code == 409
        assert runtime.mock_mode is False

        gate.set()
        runtime.runner.wait_until_idle(timeout=5.0)

        # Switch live -> mock while idle
        mock_resp = client.post("/api/runtime/mode", json={"mock_mode": True})
        assert mock_resp.status_code == 200
        assert mock_resp.json()["mock_mode"] is True
        assert any(
            ev.category == "runtime.mode_changed" for ev in runtime.event_bus.recent(limit=20)
        )

    # LAN read-only rejects mode switch with 403
    ro_app = create_app(
        runtime,
        security=ServerSecurityConfig(host="0.0.0.0", lan_readonly=True),
        web_dist_dir=tmp_path / "no_dist",
    )
    with TestClient(ro_app) as ro_client:
        ro_resp = ro_client.post("/api/runtime/mode", json={"mock_mode": False})
        assert ro_resp.status_code == 403


def test_desktop_launcher_starts_server_serves_ui_and_shuts_down_cleanly(tmp_path: Path) -> None:
    import urllib.request

    from exilium_pilot.desktop import launch_desktop_app

    dist_dir = tmp_path / "dist"
    dist_dir.mkdir(parents=True, exist_ok=True)
    (dist_dir / "index.html").write_text(
        "<html><body>ExiliumPilot Desktop</body></html>", encoding="utf-8"
    )

    observed: dict[str, object] = {}

    def _probe_window(title: str, url: str, width: int, height: int) -> None:
        observed["title"] = title
        observed["url"] = url
        observed["size"] = (width, height)
        with urllib.request.urlopen(url, timeout=3.0) as html_resp:
            observed["html_status"] = html_resp.status
            observed["html_body"] = html_resp.read().decode("utf-8")
        with urllib.request.urlopen(f"{url}api/status", timeout=3.0) as status_resp:
            observed["api_status"] = status_resp.status
            observed["api_payload"] = json.loads(status_resp.read().decode("utf-8"))

    assets_dir = Path(__file__).resolve().parents[2] / "assets"
    exit_code = launch_desktop_app(
        mock=True,
        width=1280,
        height=800,
        assets=assets_dir,
        web_dist=dist_dir,
        window_runner=_probe_window,
    )
    assert exit_code == 0
    assert observed["size"] == (1280, 800)
    assert observed["html_status"] == 200
    assert "ExiliumPilot Desktop" in str(observed["html_body"])
    assert observed["api_status"] == 200
    assert isinstance(observed["api_payload"], dict)
    assert observed["api_payload"]["mock_mode"] is True


def test_resolve_app_paths_frozen_and_dev(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from exilium_pilot.desktop import resolve_app_paths

    dev_paths = resolve_app_paths()
    assert (dev_paths.assets_root / "cn" / "manifest.yaml").is_file()

    fake_exe_dir = tmp_path / "release"
    fake_internal = fake_exe_dir / "_internal"
    (fake_exe_dir / "assets").mkdir(parents=True)
    (fake_internal / "web" / "dist").mkdir(parents=True)
    (fake_internal / "web" / "dist" / "index.html").write_text("<html></html>", encoding="utf-8")
    (fake_internal / "demo_scenario.yaml").write_text("name: demo\n", encoding="utf-8")

    monkeypatch.setattr("sys.frozen", True, raising=False)
    monkeypatch.setattr("sys._MEIPASS", str(fake_internal), raising=False)
    monkeypatch.setattr("sys.executable", str(fake_exe_dir / "ExiliumPilot.exe"))

    frozen_paths = resolve_app_paths()
    assert frozen_paths.base_dir == fake_exe_dir.resolve()
    assert frozen_paths.assets_root == (fake_exe_dir / "assets").resolve()
    assert frozen_paths.web_dist_dir == (fake_internal / "web" / "dist").resolve()
    assert frozen_paths.snapshot_dir == (fake_exe_dir / "data" / "snapshots").resolve()
    assert frozen_paths.demo_scenario == (fake_internal / "demo_scenario.yaml").resolve()
