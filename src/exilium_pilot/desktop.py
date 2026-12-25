"""Native Windows desktop App launcher for ExiliumPilot (pywebview + local FastAPI)."""

from __future__ import annotations

import argparse
import ctypes
import socket
import sys
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import uvicorn

from exilium_pilot.server.app import build_runtime, create_app
from exilium_pilot.server.auth import ServerSecurityConfig

WindowRunner = Callable[[str, str, int, int], None]


@dataclass(frozen=True)
class DesktopPaths:
    """Resolved filesystem paths working across source checkouts and frozen PyInstaller builds."""

    base_dir: Path
    assets_root: Path
    snapshot_dir: Path
    web_dist_dir: Path
    demo_scenario: Path | None


def _find_repo_root(start: Path) -> Path:
    for candidate in (start, *start.parents):
        if (candidate / "pyproject.toml").is_file() or (candidate / "assets").is_dir():
            return candidate
    return Path.cwd()


def resolve_app_paths(
    *,
    assets_override: Path | None = None,
    web_dist_override: Path | None = None,
) -> DesktopPaths:
    """Resolve user-writable and bundled read-only paths for dev and frozen executables."""
    is_frozen = bool(getattr(sys, "frozen", False))
    meipass_raw = getattr(sys, "_MEIPASS", None)
    meipass = Path(meipass_raw) if isinstance(meipass_raw, str) else None

    if is_frozen:
        base_dir = Path(sys.executable).resolve().parent
    else:
        base_dir = _find_repo_root(Path(__file__).resolve().parent)

    if assets_override is not None:
        assets_root = assets_override.resolve()
    elif (base_dir / "assets").is_dir():
        assets_root = base_dir / "assets"
    elif meipass is not None and (meipass / "assets").is_dir():
        assets_root = meipass / "assets"
    else:
        assets_root = base_dir / "assets"

    if web_dist_override is not None:
        web_dist_dir = web_dist_override.resolve()
    elif (base_dir / "web" / "dist" / "index.html").is_file():
        web_dist_dir = base_dir / "web" / "dist"
    elif meipass is not None and (meipass / "web" / "dist" / "index.html").is_file():
        web_dist_dir = meipass / "web" / "dist"
    else:
        web_dist_dir = base_dir / "web" / "dist"

    scenario_candidates = [
        base_dir / "assets" / "demo_scenario.yaml",
        base_dir / "tests" / "fixtures" / "demo_scenario.yaml",
    ]
    if meipass is not None:
        scenario_candidates.append(meipass / "demo_scenario.yaml")
    demo_scenario = next((p for p in scenario_candidates if p.is_file()), None)

    return DesktopPaths(
        base_dir=base_dir,
        assets_root=assets_root,
        snapshot_dir=base_dir / "data" / "snapshots",
        web_dist_dir=web_dist_dir,
        demo_scenario=demo_scenario,
    )


def find_free_port(host: str = "127.0.0.1") -> int:
    """Ask the OS for an unused local TCP port on ``host``."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind((host, 0))
        sock.listen(1)
        return int(sock.getsockname()[1])


def wait_for_server_ready(
    status_url: str,
    *,
    timeout_sec: float = 15.0,
    poll_interval_sec: float = 0.05,
    abort_check: Callable[[], bool] | None = None,
) -> bool:
    """Poll ``status_url`` until HTTP 200 arrives or ``timeout_sec`` expires."""
    deadline = time.monotonic() + timeout_sec
    while time.monotonic() < deadline:
        if abort_check is not None and abort_check():
            return False
        try:
            with urllib.request.urlopen(status_url, timeout=1.0) as resp:
                if resp.status == 200:
                    return True
        except (urllib.error.URLError, TimeoutError, OSError):
            pass
        time.sleep(poll_interval_sec)
    return False


class DesktopServerThread:
    """Runs Uvicorn in a daemon thread with clean lifespan shutdown on window close."""

    def __init__(self, app: object, *, host: str = "127.0.0.1", port: int) -> None:
        # log_config=None avoids uvicorn calling sys.stderr.isatty() under --windowed PyInstaller.
        self._config = uvicorn.Config(
            app=app,  # type: ignore[arg-type]
            host=host,
            port=port,
            log_level="warning",
            log_config=None,
            access_log=False,
        )
        self._server = uvicorn.Server(self._config)
        self._thread = threading.Thread(
            target=self._run,
            name="ExiliumPilotUvicorn",
            daemon=True,
        )
        self.error: BaseException | None = None

    def _run(self) -> None:
        try:
            self._server.run()
        except (OSError, RuntimeError, SystemExit) as exc:  # pragma: no cover
            self.error = exc

    def start(self) -> None:
        self._thread.start()

    @property
    def is_alive(self) -> bool:
        return self._thread.is_alive()

    def shutdown(self, timeout_sec: float = 5.0) -> None:
        self._server.should_exit = True
        if self._thread.is_alive():
            self._thread.join(timeout=timeout_sec)


def _show_error_dialog(title: str, message: str) -> None:
    if sys.platform == "win32":
        try:
            ctypes.windll.user32.MessageBoxW(0, message, title, 0x10)
            return
        except (AttributeError, OSError):
            if sys.stderr is not None:
                sys.stderr.write(f"{title}: {message}\n")
            return
    if sys.stderr is not None:
        sys.stderr.write(f"{title}: {message}\n")


def _default_window_runner(title: str, url: str, width: int, height: int) -> None:
    import webview

    webview.create_window(
        title=title,
        url=url,
        width=width,
        height=height,
        min_size=(1024, 680),
        background_color="#0c0f14",
    )
    if sys.platform == "win32":
        webview.start(gui="edgechromium")
    else:
        webview.start()


def launch_desktop_app(
    *,
    mock: bool = False,
    width: int = 1360,
    height: int = 860,
    assets: Path | None = None,
    web_dist: Path | None = None,
    window_runner: WindowRunner | None = None,
) -> int:
    """Start local FastAPI server and open ExiliumPilot inside a native desktop window."""
    paths = resolve_app_paths(assets_override=assets, web_dist_override=web_dist)
    if not (paths.web_dist_dir / "index.html").is_file():
        _show_error_dialog(
            "ExiliumPilot — Missing WebUI Bundle",
            f"WebUI static bundle was not found at:\n{paths.web_dist_dir}\n\n"
            "Please build the frontend first (`cd web && npm run build`).",
        )
        return 1

    host = "127.0.0.1"
    port = find_free_port(host)
    runtime = build_runtime(
        assets_root=paths.assets_root,
        snapshot_dir=paths.snapshot_dir,
        mock_mode=mock,
        scenario_path=paths.demo_scenario,
    )
    security = ServerSecurityConfig(host=host)
    fastapi_app = create_app(
        runtime,
        security=security,
        web_dist_dir=paths.web_dist_dir,
    )

    server_thread = DesktopServerThread(fastapi_app, host=host, port=port)
    server_thread.start()
    try:
        ready = wait_for_server_ready(
            f"http://{host}:{port}/api/status",
            timeout_sec=15.0,
            abort_check=lambda: not server_thread.is_alive,
        )
        if not ready:
            detail = (
                f"Server exited unexpectedly: {server_thread.error}"
                if server_thread.error is not None
                else "Timed out waiting for local ExiliumPilot backend to start."
            )
            _show_error_dialog("ExiliumPilot — Startup Error", detail)
            return 1

        runner = window_runner if window_runner is not None else _default_window_runner
        runner("ExiliumPilot — GF2 Tactical Console", f"http://{host}:{port}/", width, height)
        return 0
    finally:
        server_thread.shutdown()


def main(argv: list[str] | None = None) -> int:
    """Entry point for the ``exilium-app`` desktop GUI executable."""
    parser = argparse.ArgumentParser(
        prog="exilium-app",
        description="Launch ExiliumPilot as a native desktop application.",
    )
    parser.add_argument(
        "--mock",
        action="store_true",
        help="Start in offline mock demonstration mode.",
    )
    parser.add_argument("--width", type=int, default=1360, help="Initial window width.")
    parser.add_argument("--height", type=int, default=860, help="Initial window height.")
    parser.add_argument("--assets", type=Path, default=None, help="Override assets directory.")
    parser.add_argument("--web-dist", type=Path, default=None, help="Override web/dist directory.")
    parser.add_argument(
        "--smoke-test",
        action="store_true",
        help="Verify bundled server + WebUI HTTP 200 without opening a GUI window, then exit.",
    )
    args = parser.parse_args(argv)

    smoke_runner: WindowRunner | None = None
    if args.smoke_test:

        def _smoke(_title: str, url: str, _width: int, _height: int) -> None:
            with urllib.request.urlopen(url, timeout=5.0) as html_resp:
                if html_resp.status != 200:
                    raise RuntimeError(f"Unexpected WebUI HTTP status: {html_resp.status}")
            with urllib.request.urlopen(f"{url}api/status", timeout=5.0) as status_resp:
                if status_resp.status != 200:
                    raise RuntimeError(f"Unexpected API status: {status_resp.status}")

        smoke_runner = _smoke

    return launch_desktop_app(
        mock=args.mock,
        width=args.width,
        height=args.height,
        assets=args.assets,
        web_dist=args.web_dist,
        window_runner=smoke_runner,
    )


if __name__ == "__main__":
    raise SystemExit(main())
