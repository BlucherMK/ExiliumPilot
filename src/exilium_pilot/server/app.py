"""FastAPI application factory, REST endpoints, static UI mount, and runtime builder."""

from __future__ import annotations

import base64
import json
import os
import re
import tempfile
import threading
import time
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import cv2
import numpy as np
import yaml
from fastapi import Depends, FastAPI, HTTPException, Query, WebSocket, status
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from exilium_pilot.core.events import EngineEvent, EventBus
from exilium_pilot.driver.base import CaptureBackend, Controller, InputDriver, WindowInfo
from exilium_pilot.driver.coords import CANONICAL_HEIGHT, CANONICAL_WIDTH, CoordinateMapper
from exilium_pilot.driver.hotkey import GlobalEmergencyStop
from exilium_pilot.driver.mock import MockScenario, MockState, ScenarioMockController
from exilium_pilot.driver.win32 import (
    BitBltCapture,
    ForegroundHumanizedInput,
    PostMessageInput,
    PrintWindowCapture,
    Win32Controller,
    enable_per_monitor_dpi_awareness,
    get_dpi_aware_state,
)
from exilium_pilot.models.common import ExiliumError, Rect, TaskStatus
from exilium_pilot.models.config import AppConfig
from exilium_pilot.models.tasks import (
    DailyRoutineConfig,
    DailyRoutinePreset,
    DailyStepConfig,
    TaskRequest,
)
from exilium_pilot.models.vision import OcrBox
from exilium_pilot.navigation.assets import AssetLoader
from exilium_pilot.navigation.healer import DeterministicHealer
from exilium_pilot.navigation.page_graph import PageGraph
from exilium_pilot.navigation.schema import PageMatch
from exilium_pilot.server.auth import (
    ServerSecurityConfig,
    verify_read_access,
    verify_write_access,
    verify_ws_access,
)
from exilium_pilot.server.ws import WebSocketHub, encode_image_b64
from exilium_pilot.tasks.base import TaskContext
from exilium_pilot.tasks.daily_presets import DailyPresetStore
from exilium_pilot.tasks.runner import TaskRunner
from exilium_pilot.vision.annotator import render_annotations
from exilium_pilot.vision.matcher import TemplateMatcher
from exilium_pilot.vision.ocr import LocalOcrEngine

_VALID_TEMPLATE_SEGMENT_RE = re.compile(r"^[A-Za-z0-9_-]+$")
_DATA_URL_PREFIX_RE = re.compile(r"^data:image/[A-Za-z0-9.+-]+;base64,", re.IGNORECASE)
_WINDOWS_RESERVED_STEMS = frozenset(
    {
        "CON",
        "PRN",
        "AUX",
        "NUL",
        *(f"COM{i}" for i in range(1, 10)),
        *(f"LPT{i}" for i in range(1, 10)),
    }
)
_MAX_IMAGE_B64_CHARS = 28_000_000
_MAX_IMAGE_BYTES = 20 * 1024 * 1024
_WINDOW_INFO_CACHE_TTL_SEC = 1.5


class TemplateSaveRequest(BaseModel):
    """Payload for saving a cropped ROI template PNG under ``assets/<server>/templates/``."""

    name: str
    roi: Rect
    image_b64: str | None = None
    threshold: float = Field(default=0.82, ge=0.0, le=1.0)


class RuntimeModeRequest(BaseModel):
    """Payload for switching between live Win32 mode and offline mock mode while idle."""

    mock_mode: bool


class DailyPresetSaveRequest(BaseModel):
    """Payload for creating or updating a customizable daily routine preset."""

    name: str = Field(min_length=1, max_length=80)
    description: str = Field(default="", max_length=240)
    continue_on_step_error: bool = True
    steps: list[DailyStepConfig] = Field(min_length=1)
    set_as_default: bool = False


@dataclass
class EngineRuntime:
    """Shared engine dependencies exposed via FastAPI REST and WebSocket endpoints."""

    config: AppConfig
    controller: Controller
    matcher: TemplateMatcher
    ocr: LocalOcrEngine
    page_graph: PageGraph
    healer: DeterministicHealer
    runner: TaskRunner
    event_bus: EventBus
    assets_root: Path
    snapshot_dir: Path
    preset_store: DailyPresetStore = field(default_factory=DailyPresetStore)
    mock_mode: bool = False
    emergency_stop: GlobalEmergencyStop | None = None
    scenario_path: Path | None = None
    _lock: threading.Lock = field(default_factory=threading.Lock, init=False, repr=False)
    _cached_window_info: tuple[float, WindowInfo] | None = field(
        default=None, init=False, repr=False
    )

    @property
    def templates_dir(self) -> Path:
        """Return ``assets/<server>/templates`` for the active server region."""
        return self.assets_root / self.config.server / "templates"


def _build_win32_controller(
    config: AppConfig,
    emergency_stop: GlobalEmergencyStop,
    event_bus: EventBus,
) -> Win32Controller:
    dpi_aware = enable_per_monitor_dpi_awareness()
    capture: CaptureBackend
    if config.capture.backend == "bitblt":
        capture = BitBltCapture(
            title_pattern=config.capture.window_title_pattern,
            dpi_aware=dpi_aware,
        )
    else:
        capture = PrintWindowCapture(
            title_pattern=config.capture.window_title_pattern,
            dpi_aware=dpi_aware,
        )

    try:
        win_info = capture.get_window_info()
        cw = win_info.client_width if win_info.client_width > 0 else CANONICAL_WIDTH
        ch = win_info.client_height if win_info.client_height > 0 else CANONICAL_HEIGHT
        hwnd = win_info.hwnd
    except (ExiliumError, RuntimeError, OSError):
        cw, ch, hwnd = CANONICAL_WIDTH, CANONICAL_HEIGHT, 0

    mapper = CoordinateMapper(cw, ch, aspect_mode=config.capture.aspect_mode)
    input_driver: InputDriver
    if config.input.driver == "post_message":
        input_driver = PostMessageInput(
            hwnd=hwnd,
            mapper=mapper,
            emergency_stop=emergency_stop,
            event_bus=event_bus,
            dry_run=config.safety.dry_run,
        )
    else:
        input_driver = ForegroundHumanizedInput(
            hwnd=hwnd,
            mapper=mapper,
            emergency_stop=emergency_stop,
            event_bus=event_bus,
            dry_run=config.safety.dry_run,
        )
    return Win32Controller(
        capture=capture,
        input_driver=input_driver,
        mapper=mapper,
        emergency_stop=emergency_stop,
        event_bus=event_bus,
        dry_run=config.safety.dry_run,
    )


def _build_mock_controller(
    *,
    config: AppConfig,
    emergency_stop: GlobalEmergencyStop,
    event_bus: EventBus,
    scenario: MockScenario | None = None,
    scenario_path: Path | None = None,
) -> ScenarioMockController:
    if scenario is not None:
        loaded_scenario = scenario
    elif scenario_path is not None and scenario_path.is_file():
        loaded_scenario = MockScenario.from_yaml(scenario_path)
    else:
        loaded_scenario = MockScenario(
            name="default",
            initial_state="lobby",
            states={"lobby": MockState(id="lobby")},
        )
    return ScenarioMockController(
        loaded_scenario,
        emergency_stop=emergency_stop,
        dry_run=config.safety.dry_run,
        event_bus=event_bus,
    )


def build_runtime(
    *,
    config: AppConfig | None = None,
    assets_root: Path = Path("assets"),
    snapshot_dir: Path = Path("data/snapshots"),
    mock_mode: bool = False,
    scenario_path: Path | None = None,
    scenario: MockScenario | None = None,
    event_bus: EventBus | None = None,
    ocr_backend: Callable[[np.ndarray], list[OcrBox]] | None = None,
) -> EngineRuntime:
    """Assemble an ``EngineRuntime`` wired to either ``ScenarioMockController`` or Win32."""
    cfg = config if config is not None else AppConfig()
    bus = event_bus if event_bus is not None else EventBus()
    emergency_stop = GlobalEmergencyStop(vk_code=cfg.input.emergency_stop_vk)

    loader = AssetLoader(assets_root, server=cfg.server)
    manifest = loader.load_manifest()
    pages = loader.load_pages()
    popups = loader.load_popups()

    use_mock = mock_mode or cfg.capture.backend == "mock"
    controller: Controller
    if use_mock:
        if scenario is None and scenario_path is not None and not scenario_path.is_file():
            raise FileNotFoundError(f"Mock scenario YAML not found: {scenario_path}")
        controller = _build_mock_controller(
            config=cfg,
            emergency_stop=emergency_stop,
            event_bus=bus,
            scenario=scenario,
            scenario_path=scenario_path,
        )
    else:
        controller = _build_win32_controller(cfg, emergency_stop, bus)

    matcher = TemplateMatcher(loader.templates_dir, event_bus=bus)
    ocr = LocalOcrEngine(backend=ocr_backend, event_bus=bus)
    healer = DeterministicHealer(
        popups=popups,
        matcher=matcher,
        ocr=ocr,
        controller=controller,
        snapshot_dir=snapshot_dir,
        event_bus=bus,
        danger_keywords=manifest.danger_keywords,
    )
    page_graph = PageGraph(
        pages=pages,
        matcher=matcher,
        ocr=ocr,
        controller=controller,
        healer=healer,
        event_bus=bus,
    )

    runtime_holder: list[EngineRuntime] = []

    def _context_factory(stop_event: threading.Event) -> TaskContext:
        rt = runtime_holder[0]
        with rt._lock:
            return TaskContext(
                controller=rt.controller,
                matcher=rt.matcher,
                ocr=rt.ocr,
                page_graph=rt.page_graph,
                healer=rt.healer,
                safety=rt.config.safety,
                event_bus=rt.event_bus,
                stop_event=stop_event,
            )

    runner = TaskRunner(
        context_factory=_context_factory,
        event_bus=bus,
        emergency_stop=emergency_stop,
    )
    snapshot_path = Path(snapshot_dir)
    preset_store = DailyPresetStore(store_path=snapshot_path.parent / "daily_presets.json")
    runtime = EngineRuntime(
        config=cfg,
        controller=controller,
        matcher=matcher,
        ocr=ocr,
        page_graph=page_graph,
        healer=healer,
        runner=runner,
        event_bus=bus,
        assets_root=Path(assets_root),
        snapshot_dir=snapshot_path,
        preset_store=preset_store,
        mock_mode=use_mock,
        emergency_stop=emergency_stop,
        scenario_path=Path(scenario_path) if scenario_path is not None else None,
    )
    runtime_holder.append(runtime)
    return runtime


def _safe_window_info(runtime: EngineRuntime) -> WindowInfo:
    if not runtime.mock_mode:
        now = time.monotonic()
        with runtime._lock:
            cached = runtime._cached_window_info
            controller = runtime.controller
            backend_name = runtime.config.capture.backend
        if cached is not None and (now - cached[0]) < _WINDOW_INFO_CACHE_TTL_SEC:
            return cached[1]
        try:
            info = controller.get_window_info()
        except (ExiliumError, RuntimeError, OSError) as exc:
            info = WindowInfo(
                hwnd=0,
                title=f"Unavailable: {exc}",
                client_width=0,
                client_height=0,
                dpi_aware=get_dpi_aware_state(),
                elevated_mismatch=False,
                backend=backend_name,
            )
        with runtime._lock:
            if runtime.controller is controller:
                runtime._cached_window_info = (now, info)
        return info

    try:
        return runtime.controller.get_window_info()
    except (ExiliumError, RuntimeError, OSError) as exc:
        return WindowInfo(
            hwnd=0,
            title=f"Unavailable: {exc}",
            client_width=0,
            client_height=0,
            dpi_aware=get_dpi_aware_state(),
            elevated_mismatch=False,
            backend=runtime.config.capture.backend,
        )


def _capture_canonical_frame(runtime: EngineRuntime) -> np.ndarray:
    with runtime._lock:
        snap = runtime.runner.get_status_snapshot()
        if snap.status in (TaskStatus.RUNNING, TaskStatus.STOPPING):
            latest_frame, _, _ = runtime.runner.get_latest_frame()
            if latest_frame is not None:
                return latest_frame
        elif (
            snap.status == TaskStatus.IDLE
            and runtime.emergency_stop is not None
            and runtime.emergency_stop.is_triggered
        ):
            runtime.emergency_stop.reset()
        controller = runtime.controller
    try:
        return controller.capture()
    except (ExiliumError, RuntimeError, OSError) as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Frame capture failed: {exc}",
        ) from exc


def _safe_detect_page(runtime: EngineRuntime, frame: np.ndarray) -> PageMatch:
    try:
        return runtime.page_graph.detect_page(frame)
    except FileNotFoundError as exc:
        runtime.event_bus.publish(
            EngineEvent(
                timestamp=datetime.now(UTC),
                level="WARNING",
                category="vision.template_missing",
                message=f"Template missing during page detection: {exc}",
            )
        )
        return PageMatch(page_id="UNKNOWN", confidence=0.0, annotations=[])


def _validate_and_resolve_template_path(templates_dir: Path, raw_name: str) -> tuple[str, Path]:
    if not raw_name or raw_name.strip() != raw_name:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Template name must be non-empty without surrounding whitespace.",
        )
    if "\x00" in raw_name or ":" in raw_name or "\\" in raw_name or raw_name.startswith("/"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Template name contains forbidden path characters.",
        )

    trimmed = raw_name.removesuffix(".png")
    segments = trimmed.split("/")
    if not segments or any(
        not seg or seg in (".", "..") or not _VALID_TEMPLATE_SEGMENT_RE.match(seg)
        for seg in segments
    ):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                "Template name segments must match [A-Za-z0-9_-]+ separated by '/' "
                "with optional '.png' suffix."
            ),
        )
    if any(seg.upper() in _WINDOWS_RESERVED_STEMS for seg in segments):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Template name cannot use a reserved Windows device name.",
        )

    rel_posix = "/".join(segments) + ".png"
    templates_root = templates_dir.resolve()
    candidate = templates_dir.joinpath(*segments).with_suffix(".png")

    # Reject any existing symlink along the target path that escapes templates_root.
    probe = templates_dir
    for part in (*segments[:-1], f"{segments[-1]}.png"):
        probe = probe / part
        if probe.exists() or probe.is_symlink():
            resolved_probe = probe.resolve()
            if not resolved_probe.is_relative_to(templates_root):
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Template path escapes templates directory via symlink.",
                )

    resolved_target = candidate.resolve()
    if resolved_target == templates_root or not resolved_target.is_relative_to(templates_root):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Template path escapes templates directory.",
        )
    return rel_posix, resolved_target


def _decode_b64_canonical_frame(image_b64: str) -> np.ndarray:
    if len(image_b64) > _MAX_IMAGE_B64_CHARS + 128:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Image payload exceeds maximum allowed size.",
        )
    cleaned = _DATA_URL_PREFIX_RE.sub("", image_b64.strip())
    if len(cleaned) > _MAX_IMAGE_B64_CHARS:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Image payload exceeds maximum allowed size.",
        )
    try:
        raw_bytes = base64.b64decode(cleaned, validate=True)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid base64 image payload.",
        ) from exc
    if len(raw_bytes) > _MAX_IMAGE_BYTES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Decoded image exceeds maximum allowed size (20 MB).",
        )

    buf = np.frombuffer(raw_bytes, dtype=np.uint8)
    decoded = cv2.imdecode(buf, cv2.IMREAD_COLOR)
    if decoded is None or decoded.size == 0 or decoded.ndim != 3 or decoded.shape[2] != 3:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Failed to decode BGR image from base64 payload.",
        )
    h, w = decoded.shape[:2]
    if h == CANONICAL_HEIGHT and w == CANONICAL_WIDTH:
        return decoded
    interp = cv2.INTER_AREA if (w * h) > (CANONICAL_WIDTH * CANONICAL_HEIGHT) else cv2.INTER_LINEAR
    return np.asarray(
        cv2.resize(decoded, (CANONICAL_WIDTH, CANONICAL_HEIGHT), interpolation=interp)
    )


def _validate_single_segment(segment: str, label: str) -> None:
    if (
        not segment
        or segment in (".", "..")
        or "\x00" in segment
        or ":" in segment
        or "/" in segment
        or "\\" in segment
        or Path(segment).name != segment
    ):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Invalid {label} path segment.",
        )


def _status_payload(runtime: EngineRuntime, security: ServerSecurityConfig) -> dict[str, Any]:
    return {
        "window": _safe_window_info(runtime).model_dump(mode="json"),
        "task": runtime.runner.get_status_snapshot().model_dump(mode="json"),
        "safety": runtime.config.safety.model_dump(mode="json"),
        "server": runtime.config.server,
        "mock_mode": runtime.mock_mode,
        "security": security.public_summary(),
    }


def _prepare_server_assets(
    runtime: EngineRuntime,
    new_config: AppConfig,
    controller: Controller,
) -> tuple[TemplateMatcher, DeterministicHealer, PageGraph]:
    loader = AssetLoader(runtime.assets_root, server=new_config.server)
    if not (loader.server_dir / "manifest.yaml").is_file():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Asset pack not found for server {new_config.server!r}.",
        )
    errors = loader.validate_asset_pack(require_templates=False)
    if errors:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Invalid asset pack for server {new_config.server!r}: {'; '.join(errors)}",
        )
    manifest = loader.load_manifest()
    pages = loader.load_pages()
    popups = loader.load_popups()
    new_matcher = TemplateMatcher(loader.templates_dir, event_bus=runtime.event_bus)
    new_healer = DeterministicHealer(
        popups=popups,
        matcher=new_matcher,
        ocr=runtime.ocr,
        controller=controller,
        snapshot_dir=runtime.snapshot_dir,
        event_bus=runtime.event_bus,
        danger_keywords=manifest.danger_keywords,
    )
    new_page_graph = PageGraph(
        pages=pages,
        matcher=new_matcher,
        ocr=runtime.ocr,
        controller=controller,
        healer=new_healer,
        event_bus=runtime.event_bus,
    )
    return new_matcher, new_healer, new_page_graph


def create_app(
    runtime: EngineRuntime,
    security: ServerSecurityConfig | None = None,
    web_dist_dir: Path | None = None,
) -> FastAPI:
    """Create and configure the FastAPI app serving REST, WebSocket, and optional static UI."""
    sec = security if security is not None else ServerSecurityConfig()
    hub = WebSocketHub()
    dist_dir = web_dist_dir if web_dist_dir is not None else Path("web/dist")

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        if runtime.emergency_stop is not None:
            runtime.emergency_stop.start()
        try:
            yield
        finally:
            try:
                runtime.runner.stop()
            finally:
                try:
                    if runtime.emergency_stop is not None:
                        runtime.emergency_stop.stop()
                finally:
                    runtime.controller.close()

    app = FastAPI(title="ExiliumPilot", version="0.1.0", lifespan=lifespan)
    app.state.runtime = runtime
    app.state.security = sec
    app.state.ws_hub = hub

    @app.get("/api/status", dependencies=[Depends(verify_read_access)])
    def get_status() -> dict[str, Any]:
        return _status_payload(runtime, sec)

    @app.get("/api/config", dependencies=[Depends(verify_read_access)])
    def get_config() -> dict[str, Any]:
        return runtime.config.model_dump(mode="json")

    @app.put("/api/config", dependencies=[Depends(verify_write_access)])
    def update_config(new_config: AppConfig) -> dict[str, Any]:
        with runtime._lock:
            runner_status = runtime.runner.get_status_snapshot().status
            if runner_status in (TaskStatus.RUNNING, TaskStatus.STOPPING):
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=f"Cannot update config while task runner is {runner_status.value}.",
                )

            old_config = runtime.config
            old_matcher = runtime.matcher
            server_changed = new_config.server != old_config.server
            driver_changed = (
                new_config.capture != old_config.capture or new_config.input != old_config.input
            )

            next_controller = runtime.controller
            rebuilt_controller = False
            if driver_changed and not runtime.mock_mode:
                if new_config.capture.backend == "mock" or new_config.input.driver == "mock":
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail=(
                            "Cannot switch a live Win32 runtime to mock mode; "
                            "restart server with --mock."
                        ),
                    )
                es = runtime.emergency_stop or GlobalEmergencyStop(
                    vk_code=new_config.input.emergency_stop_vk
                )
                next_controller = _build_win32_controller(new_config, es, runtime.event_bus)
                rebuilt_controller = True

            # Build and validate replacement assets/graph before mutating any runtime state.
            next_matcher = runtime.matcher
            next_healer = runtime.healer
            next_page_graph = runtime.page_graph
            if server_changed or rebuilt_controller:
                next_matcher, next_healer, next_page_graph = _prepare_server_assets(
                    runtime, new_config, next_controller
                )

            # Atomic commit onto runtime.
            next_controller.set_dry_run(new_config.safety.dry_run)
            if runtime.emergency_stop is not None:
                runtime.emergency_stop.vk_code = new_config.input.emergency_stop_vk
            runtime.controller = next_controller
            runtime.matcher = next_matcher
            runtime.healer = next_healer
            runtime.page_graph = next_page_graph
            runtime.config = new_config
            if rebuilt_controller:
                runtime._cached_window_info = None
            if server_changed:
                old_matcher.clear_cache()

        return runtime.config.model_dump(mode="json")

    @app.post("/api/runtime/mode", dependencies=[Depends(verify_write_access)])
    def set_runtime_mode(req: RuntimeModeRequest) -> dict[str, Any]:
        unchanged = False
        with runtime._lock:
            runner_status = runtime.runner.get_status_snapshot().status
            if runner_status in (TaskStatus.RUNNING, TaskStatus.STOPPING):
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=f"Cannot switch runtime mode while task runner is {runner_status.value}.",
                )
            if req.mock_mode == runtime.mock_mode:
                unchanged = True
            else:
                es = runtime.emergency_stop or GlobalEmergencyStop(
                    vk_code=runtime.config.input.emergency_stop_vk
                )
                if runtime.emergency_stop is None:
                    runtime.emergency_stop = es

                next_controller: Controller
                if req.mock_mode:
                    next_controller = _build_mock_controller(
                        config=runtime.config,
                        emergency_stop=es,
                        event_bus=runtime.event_bus,
                        scenario_path=runtime.scenario_path,
                    )
                else:
                    next_controller = _build_win32_controller(
                        runtime.config,
                        es,
                        runtime.event_bus,
                    )

                next_matcher, next_healer, next_page_graph = _prepare_server_assets(
                    runtime, runtime.config, next_controller
                )
                next_controller.set_dry_run(runtime.config.safety.dry_run)
                runtime.controller = next_controller
                runtime.matcher = next_matcher
                runtime.healer = next_healer
                runtime.page_graph = next_page_graph
                runtime.mock_mode = req.mock_mode
                runtime._cached_window_info = None

        if unchanged:
            return _status_payload(runtime, sec)

        mode_label = "MOCK" if req.mock_mode else "LIVE_WIN32"
        runtime.event_bus.publish(
            EngineEvent(
                timestamp=datetime.now(UTC),
                level="INFO",
                category="runtime.mode_changed",
                message=f"Switched runtime mode to {mode_label}.",
                payload={"mock_mode": req.mock_mode},
            )
        )
        return _status_payload(runtime, sec)

    @app.get("/api/daily/presets", dependencies=[Depends(verify_read_access)])
    def list_daily_presets() -> dict[str, Any]:
        return runtime.preset_store.list_presets().model_dump(mode="json")

    @app.put("/api/daily/presets/{preset_id}", dependencies=[Depends(verify_write_access)])
    def upsert_daily_preset(preset_id: str, req: DailyPresetSaveRequest) -> dict[str, Any]:
        if not _VALID_TEMPLATE_SEGMENT_RE.match(preset_id):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Preset ID must match [A-Za-z0-9_-]+.",
            )
        preset = DailyRoutinePreset(
            id=preset_id,
            name=req.name,
            description=req.description,
            continue_on_step_error=req.continue_on_step_error,
            steps=req.steps,
        )
        updated = runtime.preset_store.upsert_preset(preset, set_as_default=req.set_as_default)
        return updated.model_dump(mode="json")

    @app.delete("/api/daily/presets/{preset_id}", dependencies=[Depends(verify_write_access)])
    def delete_daily_preset(preset_id: str) -> dict[str, Any]:
        try:
            updated = runtime.preset_store.delete_preset(preset_id)
        except KeyError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
        return updated.model_dump(mode="json")

    @app.post("/api/daily/presets/{preset_id}/default", dependencies=[Depends(verify_write_access)])
    def set_default_daily_preset(preset_id: str) -> dict[str, Any]:
        try:
            updated = runtime.preset_store.set_default(preset_id)
        except KeyError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        return updated.model_dump(mode="json")

    @app.post("/api/tasks/start", dependencies=[Depends(verify_write_access)])
    def start_task(task_request: TaskRequest) -> dict[str, Any]:
        resolved_req: TaskRequest = task_request
        if isinstance(task_request, DailyRoutineConfig):
            try:
                resolved_req = runtime.preset_store.resolve_request(task_request)
            except KeyError as exc:
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        with runtime._lock:
            try:
                runtime.runner.start(resolved_req)
            except RuntimeError as exc:
                raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
            snapshot = runtime.runner.get_status_snapshot().model_dump(mode="json")
        return {"started": True, "status": snapshot}

    @app.post("/api/tasks/stop", dependencies=[Depends(verify_write_access)])
    def stop_task() -> dict[str, Any]:
        runtime.runner.stop()
        return {
            "stopped": True,
            "status": runtime.runner.get_status_snapshot().model_dump(mode="json"),
        }

    @app.post("/api/tasks/resume", dependencies=[Depends(verify_write_access)])
    def resume_task() -> dict[str, Any]:
        with runtime._lock:
            try:
                runtime.runner.resume()
            except RuntimeError as exc:
                raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
            snapshot = runtime.runner.get_status_snapshot().model_dump(mode="json")
        return {"resumed": True, "status": snapshot}

    @app.post("/api/vision/capture", dependencies=[Depends(verify_read_access)])
    def capture_vision() -> dict[str, Any]:
        frame = _capture_canonical_frame(runtime)
        match = _safe_detect_page(runtime, frame)
        annotated = render_annotations(frame, match.annotations)
        return {
            "page_id": match.page_id,
            "confidence": match.confidence,
            "width": CANONICAL_WIDTH,
            "height": CANONICAL_HEIGHT,
            "annotations": [ann.model_dump(mode="json") for ann in match.annotations],
            "image_b64": encode_image_b64(annotated, ext=".jpg", quality=85),
            "raw_image_b64": encode_image_b64(frame, ext=".png"),
        }

    @app.post("/api/vision/templates", dependencies=[Depends(verify_write_access)])
    def save_vision_template(req: TemplateSaveRequest) -> dict[str, Any]:
        with runtime._lock:
            templates_dir = runtime.templates_dir
        rel_posix, target = _validate_and_resolve_template_path(templates_dir, req.name)

        roi = req.roi
        if roi.x < 0 or roi.y < 0 or roi.x2 > CANONICAL_WIDTH or roi.y2 > CANONICAL_HEIGHT:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=(
                    f"ROI {roi.as_tuple()} is out of canonical bounds "
                    f"({CANONICAL_WIDTH}x{CANONICAL_HEIGHT})."
                ),
            )

        frame = (
            _decode_b64_canonical_frame(req.image_b64)
            if req.image_b64 is not None
            else _capture_canonical_frame(runtime)
        )
        crop = frame[roi.y : roi.y2, roi.x : roi.x2]
        ok, encoded = cv2.imencode(".png", crop)
        if not ok:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Failed to encode cropped template PNG.",
            )

        templates_root = templates_dir.resolve()
        target.parent.mkdir(parents=True, exist_ok=True)
        final_target = target.resolve()
        if not final_target.is_relative_to(templates_root):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Template target escapes templates directory.",
            )
        tmp_path: str | None = None
        try:
            with tempfile.NamedTemporaryFile(
                dir=final_target.parent,
                prefix=".tmp_",
                suffix=".png",
                delete=False,
            ) as tmp_file:
                tmp_path = tmp_file.name
                tmp_file.write(encoded.tobytes())
            os.replace(tmp_path, final_target)
            tmp_path = None
        finally:
            if tmp_path is not None:
                try:
                    os.unlink(tmp_path)
                except OSError:
                    pass
        with runtime._lock:
            runtime.matcher.clear_cache()

        stem = rel_posix.removesuffix(".png").replace("/", "_")
        snippet_data = {
            "kind": "template",
            "template": {
                "name": stem,
                "path": rel_posix,
                "roi": {"x": roi.x, "y": roi.y, "w": roi.w, "h": roi.h},
                "threshold": req.threshold,
            },
        }
        yaml_snippet = yaml.safe_dump(snippet_data, allow_unicode=True, sort_keys=False)
        return {
            "saved_path": rel_posix,
            "roi": roi.model_dump(),
            "yaml_snippet": yaml_snippet,
        }

    @app.get("/api/snapshots", dependencies=[Depends(verify_read_access)])
    def list_snapshots() -> list[dict[str, Any]]:
        snap_root = runtime.snapshot_dir
        if not snap_root.is_dir():
            return []
        resolved_root = snap_root.resolve()
        dirs: list[tuple[float, str, Path]] = []
        for entry in snap_root.iterdir():
            if not entry.is_dir():
                continue
            resolved_entry = entry.resolve()
            if not resolved_entry.is_relative_to(resolved_root):
                continue
            dirs.append((entry.stat().st_mtime, entry.name, resolved_entry))
        dirs.sort(key=lambda item: (item[0], item[1]), reverse=True)

        results: list[dict[str, Any]] = []
        for _, dir_name, dir_path in dirs:
            files = sorted(
                f.name
                for f in dir_path.iterdir()
                if f.is_file() and f.resolve().is_relative_to(dir_path)
            )
            state_obj: dict[str, Any] | None = None
            state_path = dir_path / "state.json"
            if state_path.is_file() and state_path.resolve().is_relative_to(dir_path):
                try:
                    loaded = json.loads(state_path.read_text(encoding="utf-8"))
                    if isinstance(loaded, dict):
                        state_obj = loaded
                except (OSError, ValueError):
                    state_obj = None
            results.append({"id": dir_name, "files": files, "state": state_obj})
        return results

    @app.get("/api/snapshots/{snapshot_id}/{filename}", dependencies=[Depends(verify_read_access)])
    def get_snapshot_file(snapshot_id: str, filename: str) -> FileResponse:
        _validate_single_segment(snapshot_id, "snapshot_id")
        _validate_single_segment(filename, "filename")
        snap_root = runtime.snapshot_dir.resolve()
        dir_target = (runtime.snapshot_dir / snapshot_id).resolve()
        if dir_target == snap_root or not dir_target.is_relative_to(snap_root):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Snapshot directory escapes snapshot root.",
            )
        file_target = (dir_target / filename).resolve()
        if file_target.parent != dir_target or not file_target.is_relative_to(snap_root):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Snapshot file path escapes snapshot directory.",
            )
        if not file_target.is_file():
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Snapshot not found.")
        return FileResponse(file_target, headers={"X-Content-Type-Options": "nosniff"})

    @app.get("/api/events", dependencies=[Depends(verify_read_access)])
    def get_events(limit: int = Query(default=100, ge=1, le=500)) -> list[dict[str, Any]]:
        return [ev.model_dump(mode="json") for ev in runtime.event_bus.recent(limit=limit)]

    @app.websocket("/ws/stream")
    async def ws_stream(websocket: WebSocket) -> None:
        if not await verify_ws_access(websocket):
            return
        await hub.stream_client(
            websocket,
            runtime.event_bus,
            status_provider=lambda: _status_payload(runtime, sec),
            frame_provider=runtime.runner.get_latest_frame,
            is_readonly=sec.lan_readonly,
        )

    index_file = dist_dir / "index.html"
    if index_file.is_file():
        resolved_dist = dist_dir.resolve()
        assets_dir = resolved_dist / "assets"
        if assets_dir.is_dir():
            app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="static-assets")

        @app.get("/{full_path:path}", include_in_schema=False, response_model=None)
        def serve_spa(full_path: str) -> FileResponse | JSONResponse:
            if full_path.startswith(("api/", "ws/")) or full_path in ("api", "ws"):
                return JSONResponse(status_code=404, content={"detail": "Not Found"})
            if full_path:
                candidate = (resolved_dist / full_path).resolve()
                if candidate.is_relative_to(resolved_dist) and candidate.is_file():
                    return FileResponse(candidate)
            return FileResponse(index_file)
    else:

        @app.get("/")
        def root_api_only() -> dict[str, str]:
            return {"name": "ExiliumPilot", "status": "api_only", "docs": "/docs"}

    return app
