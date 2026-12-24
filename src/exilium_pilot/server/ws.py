"""WebSocket stream hub forwarding EventBus telemetry and throttled debug frames."""

from __future__ import annotations

import asyncio
import base64
import json
import time
from collections.abc import Awaitable, Callable, Sequence
from typing import Any

import cv2
import numpy as np
from fastapi import WebSocket, WebSocketDisconnect

from exilium_pilot.core.events import EngineEvent, EventBus
from exilium_pilot.models.vision import DebugAnnotation
from exilium_pilot.vision.annotator import render_annotations

DEFAULT_FRAME_MIN_INTERVAL_SEC = 0.2


def encode_image_b64(frame: np.ndarray, *, ext: str = ".jpg", quality: int = 80) -> str:
    """Encode a BGR frame to a base64 string using JPEG (with quality) or PNG."""
    params = [cv2.IMWRITE_JPEG_QUALITY, quality] if ext.lower() in (".jpg", ".jpeg") else []
    ok, buf = cv2.imencode(ext, frame, params)
    if not ok:
        raise ValueError(f"Failed to encode image as {ext}.")
    return base64.b64encode(buf.tobytes()).decode("ascii")


def _render_and_encode_frame(
    frame: np.ndarray,
    annotations: Sequence[DebugAnnotation],
    quality: int = 80,
) -> str:
    annotated = render_annotations(frame, annotations)
    return encode_image_b64(annotated, ext=".jpg", quality=quality)


class WebSocketHub:
    """Tracks connected WebSocket viewers and fans out events, status, and <=5 FPS frames."""

    def __init__(self, min_interval_sec: float = DEFAULT_FRAME_MIN_INTERVAL_SEC) -> None:
        self.min_interval_sec = max(DEFAULT_FRAME_MIN_INTERVAL_SEC, min_interval_sec)
        self._clients: dict[WebSocket, asyncio.Lock] = {}
        self._last_frame_sent_at: float = 0.0

    @property
    def connection_count(self) -> int:
        """Return the number of currently active WebSocket clients."""
        return len(self._clients)

    async def connect(self, websocket: WebSocket) -> None:
        """Accept and register a WebSocket viewer."""
        await websocket.accept()
        self._clients[websocket] = asyncio.Lock()

    def disconnect(self, websocket: WebSocket) -> None:
        """Remove a WebSocket viewer from the active registry."""
        self._clients.pop(websocket, None)

    async def send_json_safe(self, websocket: WebSocket, payload: dict[str, Any]) -> bool:
        """Send JSON to one client under its per-connection lock, dropping broken peers."""
        lock = self._clients.get(websocket)
        if lock is None:
            return False
        try:
            async with lock:
                if websocket not in self._clients:
                    return False
                await websocket.send_json(payload)
            return True
        except Exception:  # noqa: BLE001 - isolate broken/disconnected peers
            self.disconnect(websocket)
            return False

    async def broadcast_json(self, payload: dict[str, Any]) -> None:
        """Broadcast a JSON payload to every connected viewer without failing peers."""
        for client in list(self._clients):
            await self.send_json_safe(client, payload)

    async def broadcast_event(self, event: EngineEvent) -> None:
        """Broadcast a structured ``EngineEvent`` frame."""
        await self.broadcast_json({"type": "event", "data": event.model_dump(mode="json")})

    async def broadcast_status(self, status_data: dict[str, Any]) -> None:
        """Broadcast an engine status snapshot."""
        await self.broadcast_json({"type": "status", "data": status_data})

    async def broadcast_frame(
        self,
        frame: np.ndarray,
        *,
        page_id: str,
        annotations: Sequence[DebugAnnotation] = (),
        force: bool = False,
        quality: int = 80,
    ) -> bool:
        """Broadcast an annotated JPEG-base64 frame throttled to ``<= 5 FPS``."""
        if not self._clients:
            return False
        now = time.monotonic()
        if not force and (now - self._last_frame_sent_at) < self.min_interval_sec:
            return False
        self._last_frame_sent_at = now
        image_b64 = await asyncio.to_thread(_render_and_encode_frame, frame, annotations, quality)
        await self.broadcast_json(
            {
                "type": "frame",
                "data": {
                    "image_b64": image_b64,
                    "page_id": page_id,
                    "annotations": [ann.model_dump(mode="json") for ann in annotations],
                },
            }
        )
        return True

    async def stream_client(
        self,
        websocket: WebSocket,
        event_bus: EventBus,
        *,
        status_provider: Callable[[], dict[str, Any]] | None = None,
        frame_provider: (
            Callable[[], tuple[np.ndarray | None, list[DebugAnnotation], str]] | None
        ) = None,
        is_readonly: bool = False,
        control_handler: Callable[[dict[str, Any]], Awaitable[dict[str, Any]]] | None = None,
    ) -> None:
        """Stream live events, status updates, and throttled frames until client disconnects."""
        subscribed = asyncio.Event()
        accepted = asyncio.Event()

        async def _forward_events() -> None:
            event_stream = event_bus.subscribe()
            try:
                asyncio.get_running_loop().call_soon(subscribed.set)
                async for event in event_stream:
                    await accepted.wait()
                    ok = await self.send_json_safe(
                        websocket,
                        {"type": "event", "data": event.model_dump(mode="json")},
                    )
                    if not ok:
                        return
            finally:
                aclose = getattr(event_stream, "aclose", None)
                if aclose is not None:
                    await aclose()

        async def _receive_loop() -> None:
            await accepted.wait()
            while True:
                try:
                    raw = await websocket.receive_text()
                except WebSocketDisconnect:
                    return
                try:
                    msg = json.loads(raw)
                except ValueError:
                    await self.send_json_safe(
                        websocket,
                        {"type": "error", "data": {"code": 400, "message": "Invalid JSON frame"}},
                    )
                    continue
                if not isinstance(msg, dict):
                    await self.send_json_safe(
                        websocket,
                        {
                            "type": "error",
                            "data": {"code": 400, "message": "Control frame must be a JSON object"},
                        },
                    )
                    continue
                if msg.get("type") == "ping":
                    await self.send_json_safe(websocket, {"type": "pong", "data": {}})
                    continue
                if is_readonly:
                    await self.send_json_safe(
                        websocket,
                        {
                            "type": "error",
                            "data": {
                                "code": 403,
                                "message": "Server is running in LAN read-only mode",
                            },
                        },
                    )
                    continue
                if control_handler is not None:
                    reply = await control_handler(msg)
                    await self.send_json_safe(websocket, reply)
                else:
                    await self.send_json_safe(
                        websocket,
                        {
                            "type": "error",
                            "data": {
                                "code": 400,
                                "message": "Unsupported WebSocket control command",
                            },
                        },
                    )

        async def _push_periodic(initial_status_json: str | None) -> None:
            await accepted.wait()
            last_status_json = initial_status_json
            last_frame: np.ndarray | None = None
            last_frame_at: float = 0.0

            def _prepare_frame(
                prev: np.ndarray | None,
            ) -> tuple[np.ndarray | None, dict[str, Any] | None]:
                assert frame_provider is not None
                frame, annotations, page_id = frame_provider()
                if frame is None:
                    return (prev, None)
                if prev is not None and frame.shape == prev.shape and np.array_equal(frame, prev):
                    return (prev, None)
                image_b64 = _render_and_encode_frame(frame, annotations, quality=80)
                return (
                    frame.copy(),
                    {
                        "type": "frame",
                        "data": {
                            "image_b64": image_b64,
                            "page_id": page_id,
                            "annotations": [ann.model_dump(mode="json") for ann in annotations],
                        },
                    },
                )

            while True:
                await asyncio.sleep(self.min_interval_sec)
                if status_provider is not None:
                    current_status = await asyncio.to_thread(status_provider)
                    encoded = json.dumps(current_status, sort_keys=True)
                    if encoded != last_status_json:
                        last_status_json = encoded
                        if not await self.send_json_safe(
                            websocket, {"type": "status", "data": current_status}
                        ):
                            return
                if frame_provider is not None:
                    now = time.monotonic()
                    if (now - last_frame_at) < self.min_interval_sec:
                        continue
                    last_frame, packet = await asyncio.to_thread(_prepare_frame, last_frame)
                    if packet is not None:
                        last_frame_at = now
                        if not await self.send_json_safe(websocket, packet):
                            return

        forward_task = asyncio.create_task(_forward_events())
        tasks: set[asyncio.Task[None]] = {forward_task}
        try:
            await subscribed.wait()
            await self.connect(websocket)
            initial_status_json: str | None = None
            if status_provider is not None:
                initial_status = await asyncio.to_thread(status_provider)
                initial_status_json = json.dumps(initial_status, sort_keys=True)
                ok = await self.send_json_safe(
                    websocket, {"type": "status", "data": initial_status}
                )
                if not ok:
                    return
            accepted.set()

            receive_task = asyncio.create_task(_receive_loop())
            tasks.add(receive_task)
            if status_provider is not None or frame_provider is not None:
                tasks.add(asyncio.create_task(_push_periodic(initial_status_json)))

            _, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for task in pending:
                task.cancel()
        finally:
            for task in tasks:
                if not task.done():
                    task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            self.disconnect(websocket)
