"""Thread-safe async EventBus with bounded history ring buffer."""

from __future__ import annotations

import asyncio
import threading
from collections import deque
from collections.abc import AsyncIterator
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

EventLevel = Literal["DEBUG", "INFO", "WARNING", "ERROR"]


class EngineEvent(BaseModel):
    """Structured telemetry event emitted by engine components."""

    timestamp: datetime
    level: EventLevel
    category: str
    message: str
    payload: dict[str, Any] = Field(default_factory=dict)


_Subscriber = tuple[asyncio.AbstractEventLoop, asyncio.Queue[EngineEvent]]


def _enqueue_on_loop(queue: asyncio.Queue[EngineEvent], event: EngineEvent) -> None:
    if queue.full():
        try:
            queue.get_nowait()
        except asyncio.QueueEmpty:
            pass
    try:
        queue.put_nowait(event)
    except asyncio.QueueFull:
        pass


class EventBus:
    """Thread-safe publish/subscribe bus bridging sync worker threads and async consumers."""

    def __init__(self, max_history: int = 500) -> None:
        self._lock = threading.Lock()
        self._history: deque[EngineEvent] = deque(maxlen=max_history)
        self._subscribers: list[_Subscriber] = []

    @property
    def subscriber_count(self) -> int:
        """Return the current number of active subscribers."""
        with self._lock:
            return len(self._subscribers)

    def publish(self, event: EngineEvent) -> None:
        """Record an event and schedule delivery to all active async subscribers."""
        with self._lock:
            self._history.append(event)
            subscribers = list(self._subscribers)

        dead: list[_Subscriber] = []
        for subscriber in subscribers:
            loop, queue = subscriber
            if loop.is_closed():
                dead.append(subscriber)
                continue
            try:
                loop.call_soon_threadsafe(_enqueue_on_loop, queue, event)
            except RuntimeError:
                dead.append(subscriber)

        if dead:
            with self._lock:
                self._subscribers = [s for s in self._subscribers if s not in dead]

    def recent(self, limit: int = 50) -> list[EngineEvent]:
        """Return up to the latest ``limit`` events in chronological order."""
        if limit <= 0:
            return []
        with self._lock:
            return list(self._history)[-limit:]

    async def subscribe(self, max_queue_size: int = 200) -> AsyncIterator[EngineEvent]:
        """Yield published events until cancelled or closed, unsubscribing cleanly on exit."""
        loop = asyncio.get_running_loop()
        queue: asyncio.Queue[EngineEvent] = asyncio.Queue(maxsize=max_queue_size)
        subscriber: _Subscriber = (loop, queue)
        with self._lock:
            self._subscribers.append(subscriber)
        try:
            while True:
                yield await queue.get()
        finally:
            with self._lock:
                self._subscribers = [s for s in self._subscribers if s is not subscriber]
