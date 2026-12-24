"""Task execution contracts, context, and shared helpers."""

from __future__ import annotations

import threading
import time
from abc import ABC, abstractmethod
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import numpy as np
from pydantic import BaseModel, Field

from exilium_pilot.core.events import EngineEvent, EventBus, EventLevel
from exilium_pilot.driver.base import Controller
from exilium_pilot.models.common import EmergencyStopError, TaskOutcome
from exilium_pilot.models.config import SafetyPolicy
from exilium_pilot.models.vision import DebugAnnotation, MatchResult, TemplateSpec
from exilium_pilot.navigation.healer import DeterministicHealer
from exilium_pilot.navigation.page_graph import PageGraph
from exilium_pilot.vision.matcher import TemplateMatcher
from exilium_pilot.vision.ocr import LocalOcrEngine


class TaskResult(BaseModel):
    """Terminal result returned by a task execution."""

    outcome: TaskOutcome
    summary: str
    metrics: dict[str, Any] = Field(default_factory=dict)


@dataclass
class TaskContext:
    """Runtime dependencies and safety helpers injected into every task run."""

    controller: Controller
    matcher: TemplateMatcher
    ocr: LocalOcrEngine
    page_graph: PageGraph
    healer: DeterministicHealer
    safety: SafetyPolicy
    event_bus: EventBus
    stop_event: threading.Event
    sleep_fn: Callable[[float], None] = time.sleep
    update_frame_callback: Callable[[np.ndarray, list[DebugAnnotation], str], None] | None = None
    update_progress_callback: Callable[[dict[str, Any]], None] | None = None

    def check_cancelled(self) -> None:
        """Raise ``EmergencyStopError`` immediately if cancellation was requested."""
        if self.stop_event.is_set():
            raise EmergencyStopError("Task cancelled via stop signal.")

    def emit(self, level: EventLevel, category: str, message: str, **payload: Any) -> None:
        """Publish a structured telemetry event on the shared event bus."""
        self.event_bus.publish(
            EngineEvent(
                timestamp=datetime.now(UTC),
                level=level,
                category=category,
                message=message,
                payload=payload,
            )
        )

    def guard_no_collapse_pieces(self, frame: np.ndarray, *, task_name: str = "unknown") -> None:
        """Abort via ``DeterministicHealer.guard_no_danger_keyword`` if danger text is visible."""
        self.healer.guard_no_danger_keyword(frame, task_name=task_name)

    def publish_frame(
        self,
        frame: np.ndarray,
        annotations: list[DebugAnnotation] | None = None,
        page_id: str = "UNKNOWN",
    ) -> None:
        """Push the latest captured frame and annotations to the runner snapshot callback."""
        if self.update_frame_callback is not None:
            self.update_frame_callback(
                frame,
                list(annotations) if annotations is not None else [],
                page_id,
            )

    def update_progress(self, progress: dict[str, Any]) -> None:
        """Push structured live task progress to the runner status snapshot."""
        if self.update_progress_callback is not None:
            self.update_progress_callback(dict(progress))


def try_match_template(
    frame: np.ndarray,
    matcher: TemplateMatcher,
    spec: TemplateSpec,
) -> MatchResult | None:
    """Match ``spec`` on ``frame``, returning ``None`` only when its PNG file is missing."""
    try:
        return matcher.match(frame, spec)
    except FileNotFoundError:
        return None


class BaseTask(ABC):
    """Abstract base class for synchronous automation tasks run by ``TaskRunner``."""

    @property
    @abstractmethod
    def name(self) -> str:
        """Stable human-readable identifier for logs, telemetry, and status snapshots."""

    @abstractmethod
    def run(self, ctx: TaskContext) -> TaskResult:
        """Execute the task synchronously inside a dedicated worker thread."""
