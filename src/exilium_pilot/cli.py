"""Typer CLI entry point for ExiliumPilot."""

from __future__ import annotations

import json
from collections import deque
from pathlib import Path
from typing import Annotated

import typer
import uvicorn
import yaml
from pydantic import ValidationError

from exilium_pilot.driver.mock import MockScenario, ScenarioMockController
from exilium_pilot.models.common import AssetValidationError, ServerRegion, TaskOutcome
from exilium_pilot.models.config import AppConfig, SafetyPolicy
from exilium_pilot.models.tasks import DailyRoutineConfig, TaskRequestAdapter
from exilium_pilot.navigation.assets import AssetLoader
from exilium_pilot.navigation.page_graph import PageGraph
from exilium_pilot.server.app import build_runtime, create_app
from exilium_pilot.server.auth import ServerSecurityConfig
from exilium_pilot.vision.matcher import TemplateMatcher
from exilium_pilot.vision.ocr import LocalOcrEngine

app = typer.Typer(name="exilium", help="ExiliumPilot CLI")

_OK_OUTCOMES = {
    TaskOutcome.SUCCESS,
    TaskOutcome.PARTIAL_BLOCKED,
    TaskOutcome.STAMINA_EXHAUSTED,
}


def _parse_server(server: str) -> ServerRegion:
    if server == "cn":
        return "cn"
    if server == "global":
        return "global"
    typer.echo(
        f"Error: unsupported server region {server!r} (expected 'cn' or 'global').", err=True
    )
    raise typer.Exit(code=1)


@app.command()
def serve(
    host: Annotated[str, typer.Option("--host", help="Bind host address.")] = "127.0.0.1",
    port: Annotated[int, typer.Option("--port", help="Bind TCP port.")] = 8765,
    mock: Annotated[bool, typer.Option("--mock", help="Run with ScenarioMockController.")] = False,
    scenario: Annotated[
        Path | None,
        typer.Option("--scenario", help="Mock scenario YAML path (used with --mock)."),
    ] = None,
    assets: Annotated[Path, typer.Option("--assets", help="Assets root directory.")] = Path(
        "assets"
    ),
    api_token: Annotated[
        str | None,
        typer.Option("--api-token", help="Bearer token for non-loopback access."),
    ] = None,
    lan_readonly: Annotated[
        bool,
        typer.Option("--lan-readonly", help="Allow LAN viewing only; block all mutations."),
    ] = False,
) -> None:
    """Start the FastAPI control server, WebSocket telemetry stream, and optional WebUI."""
    security, generated = ServerSecurityConfig.resolve(
        host=host,
        api_token=api_token,
        lan_readonly=lan_readonly,
    )
    if generated:
        typer.echo(
            f"[SECURITY] Non-loopback bind {host!r} has no --api-token or --lan-readonly.\n"
            f"[SECURITY] Auto-generated Bearer token: {security.api_token}"
        )
    elif security.lan_readonly and not security.is_loopback:
        typer.echo(f"[SECURITY] Non-loopback bind {host!r} running in LAN READ-ONLY mode.")

    runtime = build_runtime(
        assets_root=assets,
        mock_mode=mock,
        scenario_path=scenario,
    )
    fastapi_app = create_app(runtime, security=security)
    uvicorn.run(fastapi_app, host=host, port=port)


@app.command()
def run(
    config_yaml: Annotated[Path, typer.Argument(help="Path to TaskRequest YAML file.")],
    dry_run: Annotated[
        bool, typer.Option("--dry-run", help="Suppress real input actions.")
    ] = False,
    mock: Annotated[
        bool, typer.Option("--mock", help="Run against ScenarioMockController.")
    ] = False,
    scenario: Annotated[
        Path | None,
        typer.Option("--scenario", help="Mock scenario YAML path (used with --mock)."),
    ] = None,
    assets: Annotated[Path, typer.Option("--assets", help="Assets root directory.")] = Path(
        "assets"
    ),
) -> None:
    """Execute a single TaskRequest YAML to completion and print a structured summary."""
    if not config_yaml.is_file():
        typer.echo(f"Error: task config file not found: {config_yaml}", err=True)
        raise typer.Exit(code=1)

    try:
        raw = yaml.safe_load(config_yaml.read_text(encoding="utf-8"))
        task_req = TaskRequestAdapter.validate_python(raw)
    except (OSError, yaml.YAMLError, ValidationError) as exc:
        typer.echo(f"Error: invalid task YAML {config_yaml}: {exc}", err=True)
        raise typer.Exit(code=1) from exc

    cfg = AppConfig(safety=SafetyPolicy(dry_run=dry_run))
    runtime = build_runtime(
        config=cfg,
        assets_root=assets,
        mock_mode=mock,
        scenario_path=scenario,
    )
    if runtime.emergency_stop is not None:
        runtime.emergency_stop.start()
    try:
        runtime.runner.start(task_req)
        result = runtime.runner.wait_until_idle()
    finally:
        runtime.runner.stop()
        if runtime.emergency_stop is not None:
            runtime.emergency_stop.stop()
        runtime.controller.close()
    if result is None:
        typer.echo("Error: task finished without a result.", err=True)
        raise typer.Exit(code=1)

    typer.echo(json.dumps(result.model_dump(mode="json"), ensure_ascii=False, indent=2))
    if result.outcome not in _OK_OUTCOMES:
        raise typer.Exit(code=1)


@app.command("daily")
def run_daily(
    preset: Annotated[
        str | None,
        typer.Option("--preset", help="Preset ID to run (defaults to the active default preset)."),
    ] = None,
    dry_run: Annotated[
        bool, typer.Option("--dry-run", help="Suppress real input actions.")
    ] = False,
    mock: Annotated[
        bool, typer.Option("--mock", help="Run against ScenarioMockController.")
    ] = False,
    scenario: Annotated[
        Path | None,
        typer.Option("--scenario", help="Mock scenario YAML path (used with --mock)."),
    ] = None,
    assets: Annotated[Path, typer.Option("--assets", help="Assets root directory.")] = Path(
        "assets"
    ),
) -> None:
    """Run the default or named customizable daily routine preset."""
    cfg = AppConfig(safety=SafetyPolicy(dry_run=dry_run))
    runtime = build_runtime(
        config=cfg,
        assets_root=assets,
        mock_mode=mock,
        scenario_path=scenario,
    )
    try:
        req = runtime.preset_store.resolve_request(DailyRoutineConfig(preset_id=preset))
    except KeyError as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(code=1) from exc

    if runtime.emergency_stop is not None:
        runtime.emergency_stop.start()
    try:
        runtime.runner.start(req)
        result = runtime.runner.wait_until_idle()
    finally:
        runtime.runner.stop()
        if runtime.emergency_stop is not None:
            runtime.emergency_stop.stop()
        runtime.controller.close()
    if result is None:
        typer.echo("Error: daily routine finished without a result.", err=True)
        raise typer.Exit(code=1)

    typer.echo(json.dumps(result.model_dump(mode="json"), ensure_ascii=False, indent=2))
    if result.outcome not in _OK_OUTCOMES:
        raise typer.Exit(code=1)


@app.command("verify-assets")
def verify_assets(
    server: Annotated[str, typer.Option("--server", help="Server region (cn/global).")] = "cn",
    assets: Annotated[Path, typer.Option("--assets", help="Assets root directory.")] = Path(
        "assets"
    ),
    strict: Annotated[
        bool,
        typer.Option("--strict", help="Require every referenced template PNG file to exist."),
    ] = False,
) -> None:
    """Validate manifest, pages, popups, transitions, and optional template files."""
    region = _parse_server(server)
    loader = AssetLoader(assets, server=region)
    errors = loader.validate_asset_pack(require_templates=strict)
    if errors:
        typer.echo(f"Asset validation FAILED ({len(errors)} error(s)):", err=True)
        for err in errors:
            typer.echo(f"  - {err}", err=True)
        raise typer.Exit(code=1)

    manifest = loader.load_manifest()
    pages = loader.load_pages()
    popups = loader.load_popups()
    typer.echo(
        f"Asset validation OK: server={manifest.server} pages={len(pages)} "
        f"popups={len(popups)} strict={strict}"
    )


@app.command()
def replay(
    scenario_yaml: Annotated[Path, typer.Argument(help="Path to MockScenario YAML file.")],
    assets: Annotated[Path, typer.Option("--assets", help="Assets root directory.")] = Path(
        "assets"
    ),
) -> None:
    """Deterministically traverse a MockScenario YAML and report visited states & detected pages."""
    if not scenario_yaml.is_file():
        typer.echo(f"Error: scenario YAML not found: {scenario_yaml}", err=True)
        raise typer.Exit(code=1)

    try:
        scenario = MockScenario.from_yaml(scenario_yaml)
    except (OSError, yaml.YAMLError, ValidationError) as exc:
        typer.echo(f"Error: invalid scenario YAML {scenario_yaml}: {exc}", err=True)
        raise typer.Exit(code=1) from exc

    errors: list[str] = []
    if scenario.initial_state not in scenario.states:
        errors.append(f"Initial state {scenario.initial_state!r} not defined in scenario.")
    for state_id, state in scenario.states.items():
        if state.id != state_id:
            errors.append(f"State key {state_id!r} mismatches state.id {state.id!r}.")
        for trans in state.transitions:
            if trans.next_state not in scenario.states:
                errors.append(
                    f"State {state_id!r} transition targets unknown state {trans.next_state!r}."
                )
    if errors:
        typer.echo("Scenario validation FAILED:", err=True)
        for err in errors:
            typer.echo(f"  - {err}", err=True)
        raise typer.Exit(code=1)

    loader = AssetLoader(assets, server="cn")
    try:
        pages = loader.load_pages()
    except AssetValidationError as exc:
        typer.echo(f"Error: failed to load asset pages from {assets}: {exc}", err=True)
        raise typer.Exit(code=1) from exc

    controller = ScenarioMockController(scenario)
    matcher = TemplateMatcher(loader.templates_dir)
    real_ocr = LocalOcrEngine()
    noop_ocr = LocalOcrEngine(backend=lambda _img: [])
    page_graph = PageGraph(pages, matcher, real_ocr, controller)
    synthetic_page_graph = PageGraph(pages, matcher, noop_ocr, controller)

    visited: list[tuple[str, str, float, str | None]] = []
    seen: set[str] = {scenario.initial_state}
    queue: deque[str] = deque([scenario.initial_state])
    missing_templates: set[str] = set()

    while queue:
        state_id = queue.popleft()
        controller.current_state = state_id
        frame = controller.capture()
        state_spec = scenario.states[state_id]
        has_real_frame = bool(state_spec.frame_path and Path(state_spec.frame_path).is_file())
        active_graph = page_graph if has_real_frame else synthetic_page_graph
        note: str | None = None
        match = active_graph.detect_page(frame)
        page_id, conf = match.page_id, match.confidence
        missing_anns = [
            ann.label
            for ann in match.annotations
            if ann.kind == "template" and ann.text == "missing_template"
        ]
        if missing_anns:
            missing_templates.update(missing_anns)
            if page_id == "UNKNOWN":
                note = "missing_template"
        visited.append((state_id, page_id, conf, note))

        for trans in scenario.states[state_id].transitions:
            controller.current_state = state_id
            if trans.trigger == "click" and trans.rect is not None:
                controller.click(trans.rect.center)
            elif trans.trigger == "press_key" and trans.vk_code is not None:
                controller.press_key(trans.vk_code)
            elif trans.trigger == "drag" and trans.rect is not None:
                controller.drag(trans.rect.center, trans.rect.center)
            elif trans.trigger == "scroll" and trans.rect is not None:
                controller.scroll(trans.rect.center, -120)
            if trans.next_state not in seen:
                seen.add(trans.next_state)
                queue.append(trans.next_state)

    typer.echo(
        f"Replay OK: scenario={scenario.name!r} visited={len(visited)}/{len(scenario.states)}"
    )
    for state_id, page_id, conf, note in visited:
        suffix = f" ({note})" if note else ""
        typer.echo(f"  - state={state_id} -> detected_page={page_id} conf={conf:.2f}{suffix}")
    if missing_templates:
        typer.echo(
            f"Note: {len(missing_templates)} template reference(s) missing; "
            "capture PNGs via Vision Studio or run verify-assets --strict."
        )
    typer.echo(f"Final counters: {controller.counters}")


@app.command("app")
def launch_app(
    mock: Annotated[
        bool, typer.Option("--mock", help="Start desktop App in offline mock mode.")
    ] = False,
    width: Annotated[int, typer.Option("--width", help="Initial window width.")] = 1360,
    height: Annotated[int, typer.Option("--height", help="Initial window height.")] = 860,
    assets: Annotated[
        Path | None, typer.Option("--assets", help="Override assets directory.")
    ] = None,
) -> None:
    """Launch ExiliumPilot inside a native desktop App window (no browser needed)."""
    from exilium_pilot.desktop import launch_desktop_app

    code = launch_desktop_app(mock=mock, width=width, height=height, assets=assets)
    if code != 0:
        raise typer.Exit(code=code)


if __name__ == "__main__":
    app()
