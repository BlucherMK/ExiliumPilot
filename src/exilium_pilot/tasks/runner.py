"""Thread-safe background task runner with status and debug frame snapshots."""

from __future__ import annotations

import copy
import threading
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

import numpy as np
from pydantic import BaseModel, Field

from exilium_pilot.core.events import EngineEvent, EventBus, EventLevel
from exilium_pilot.driver.hotkey import GlobalEmergencyStop
from exilium_pilot.models.common import EmergencyStopError, TaskOutcome, TaskStatus
from exilium_pilot.models.tasks import TaskRequest
from exilium_pilot.models.vision import DebugAnnotation
from exilium_pilot.navigation.healer import HardGuardrailError
from exilium_pilot.tasks.base import BaseTask, TaskContext, TaskResult
from exilium_pilot.tasks.daily import DailyRoutineTask
from exilium_pilot.tasks.doll_planner import DollProgressionPlanner
from exilium_pilot.tasks.supply import SupplyStageTask


class TaskStatusSnapshot(BaseModel):
    """Point-in-time snapshot of runner lifecycle state for API and WebSocket polling."""

    status: TaskStatus
    current_task: str | None = None
    current_page: str = "UNKNOWN"
    last_result: TaskResult | None = None
    started_at: datetime | None = None
    error_message: str | None = None
    progress: dict[str, Any] = Field(default_factory=dict)


class TaskRunner:
    """Executes one synchronous ``BaseTask`` at a time on a daemon worker thread."""

    def __init__(
        self,
        context_factory: Callable[[threading.Event], TaskContext],
        event_bus: EventBus,
        emergency_stop: GlobalEmergencyStop | None = None,
        task_builders: dict[str, Callable[[Any], BaseTask]] | None = None,
    ) -> None:
        self._context_factory = context_factory
        self._event_bus = event_bus
        self._emergency_stop = emergency_stop
        self._builders: dict[str, Callable[[Any], BaseTask]] = {
            "supply": SupplyStageTask,
            "doll_progression": DollProgressionPlanner,
            "daily_routine": DailyRoutineTask,
        }
        if task_builders:
            self._builders.update(task_builders)

        self._lock = threading.Lock()
        self._status: TaskStatus = TaskStatus.IDLE
        self._current_task: str | None = None
        self._current_page: str = "UNKNOWN"
        self._last_result: TaskResult | None = None
        self._last_request: TaskRequest | None = None
        self._started_at: datetime | None = None
        self._error_message: str | None = None
        self._stop_event: threading.Event | None = None
        self._thread: threading.Thread | None = None
        self._idle_event = threading.Event()
        self._idle_event.set()
        self._latest_frame: np.ndarray | None = None
        self._latest_annotations: list[DebugAnnotation] = []
        self._progress: dict[str, Any] = {}

    def _emit(
        self,
        level: EventLevel,
        category: str,
        message: str,
        **payload: Any,
    ) -> None:
        self._event_bus.publish(
            EngineEvent(
                timestamp=datetime.now(UTC),
                level=level,
                category=category,
                message=message,
                payload=payload,
            )
        )

    def register_builder(self, kind: str, builder: Callable[[Any], BaseTask]) -> None:
        """Register or override a task factory for a discriminated ``TaskRequest.kind``."""
        with self._lock:
            self._builders[kind] = builder

    def _store_frame(
        self,
        frame: np.ndarray,
        annotations: list[DebugAnnotation],
        page_id: str,
    ) -> None:
        frame_copy = frame.copy()
        ann_copy = list(annotations)
        with self._lock:
            self._latest_frame = frame_copy
            self._latest_annotations = ann_copy
            self._current_page = page_id

    def _store_progress(self, progress: dict[str, Any]) -> None:
        snapshot = copy.deepcopy(progress)
        with self._lock:
            self._progress = snapshot

    def _start_locked(self, request: TaskRequest) -> str:
        builder = self._builders.get(request.kind)
        if builder is None:
            raise ValueError(f"No task builder registered for kind {request.kind!r}.")
        task = builder(request)
        stop_event = threading.Event()

        if self._emergency_stop is not None:
            self._emergency_stop.reset()

        self._status = TaskStatus.RUNNING
        self._current_task = task.name
        self._last_request = request
        self._last_result = None
        self._started_at = datetime.now(UTC)
        self._error_message = None
        self._progress = {}
        self._stop_event = stop_event
        self._idle_event.clear()

        thread = threading.Thread(
            target=self._run_worker,
            args=(task, stop_event),
            name=f"exilium-task-{task.name}",
            daemon=True,
        )
        self._thread = thread
        thread.start()
        return task.name

    def start(self, request: TaskRequest) -> None:
        """Start ``request`` on a new daemon worker thread; reject concurrent runs."""
        with self._lock:
            if self._status in (TaskStatus.RUNNING, TaskStatus.STOPPING):
                raise RuntimeError(f"TaskRunner is already {self._status.value}.")
            task_name = self._start_locked(request)
        self._emit("INFO", "runner.started", f"Started task {task_name!r}.", task_name=task_name)

    def stop(self, wait_timeout_sec: float = 5.0) -> None:
        """Signal cooperative cancellation + emergency stop and wait for worker exit."""
        with self._lock:
            thread = self._thread
            stop_event = self._stop_event
            if thread is None or stop_event is None:
                return
            stop_event.set()
            if self._emergency_stop is not None:
                self._emergency_stop.trigger()
            if self._status == TaskStatus.RUNNING:
                self._status = TaskStatus.STOPPING

        if thread is not threading.current_thread():
            thread.join(timeout=wait_timeout_sec)

        timed_out = thread.is_alive()
        with self._lock:
            if timed_out:
                pass
            elif self._stop_event is stop_event:
                if self._status == TaskStatus.STOPPING:
                    self._status = TaskStatus.IDLE
                    self._current_task = None
                    self._thread = None
                    self._idle_event.set()
                if self._emergency_stop is not None and self._status in (
                    TaskStatus.IDLE,
                    TaskStatus.PAUSED_NEEDS_INTERVENTION,
                ):
                    self._emergency_stop.reset()

        if timed_out:
            self._emit(
                "WARNING",
                "runner.stop_timeout",
                f"Worker thread did not exit within {wait_timeout_sec:.1f}s.",
            )
        else:
            self._emit("INFO", "runner.stopped", "Task runner stopped cleanly.")

    def resume(self) -> None:
        """Re-launch the last task request from its idempotent top-level start after pause."""
        with self._lock:
            if self._status != TaskStatus.PAUSED_NEEDS_INTERVENTION:
                raise RuntimeError(f"Cannot resume when status is {self._status.value}.")
            if self._last_request is None:
                raise RuntimeError("No previous task request to resume.")
            task_name = self._start_locked(self._last_request)
        self._emit("INFO", "runner.resumed", f"Resumed task {task_name!r}.", task_name=task_name)

    def get_status_snapshot(self) -> TaskStatusSnapshot:
        """Return an atomic status snapshot suitable for FastAPI and WebSocket telemetry."""
        with self._lock:
            return TaskStatusSnapshot(
                status=self._status,
                current_task=self._current_task,
                current_page=self._current_page,
                last_result=self._last_result,
                started_at=self._started_at,
                error_message=self._error_message,
                progress=copy.deepcopy(self._progress),
            )

    def get_latest_frame(self) -> tuple[np.ndarray | None, list[DebugAnnotation], str]:
        """Return a thread-safe copy of the latest frame, annotations, and detected page id."""
        with self._lock:
            frame_ref = self._latest_frame
            annotations = list(self._latest_annotations)
            page_id = self._current_page
        return (frame_ref.copy() if frame_ref is not None else None, annotations, page_id)

    def wait_until_idle(self, timeout: float | None = None) -> TaskResult | None:
        """Block until the active worker finishes (or ``timeout`` expires) and return result."""
        finished = self._idle_event.wait(timeout=timeout)
        if not finished:
            return None
        with self._lock:
            return self._last_result

    def _run_worker(self, task: BaseTask, stop_event: threading.Event) -> None:
        result: TaskResult
        error_message: str | None = None
        unhandled_error = False

        try:
            ctx = self._context_factory(stop_event)
            existing_cb = ctx.update_frame_callback
            existing_progress_cb = ctx.update_progress_callback

            def _on_frame(
                frame: np.ndarray,
                annotations: list[DebugAnnotation],
                page_id: str,
            ) -> None:
                self._store_frame(frame, annotations, page_id)
                if existing_cb is not None:
                    existing_cb(frame, annotations, page_id)

            def _on_progress(progress: dict[str, Any]) -> None:
                self._store_progress(progress)
                if existing_progress_cb is not None:
                    existing_progress_cb(progress)

            ctx.update_frame_callback = _on_frame
            ctx.update_progress_callback = _on_progress
            result = task.run(ctx)
        except EmergencyStopError as exc:
            result = TaskResult(
                outcome=TaskOutcome.EMERGENCY_STOP,
                summary=str(exc) or "Emergency stop triggered.",
            )
        except HardGuardrailError as exc:
            result = TaskResult(
                outcome=TaskOutcome.HARD_GUARDRAIL_COLLAPSE_PIECES,
                summary=str(exc),
            )
        except Exception as exc:  # noqa: BLE001 - isolate worker crashes into ERROR status
            unhandled_error = True
            error_message = str(exc) or type(exc).__name__
            result = TaskResult(outcome=TaskOutcome.FAILED, summary=error_message)
            self._emit(
                "ERROR",
                "runner.error",
                f"Unhandled exception in task {task.name!r}: {error_message}",
                task_name=task.name,
                error=error_message,
            )

        if unhandled_error:
            next_status = TaskStatus.ERROR
        elif stop_event.is_set():
            next_status = TaskStatus.IDLE
        elif result.outcome in (
            TaskOutcome.HEALER_PAUSED,
            TaskOutcome.HARD_GUARDRAIL_COLLAPSE_PIECES,
        ):
            next_status = TaskStatus.PAUSED_NEEDS_INTERVENTION
        else:
            next_status = TaskStatus.IDLE

        with self._lock:
            if self._stop_event is stop_event:
                self._last_result = result
                self._error_message = error_message
                self._status = next_status
                self._current_task = None
                self._thread = None
                if self._emergency_stop is not None and next_status in (
                    TaskStatus.IDLE,
                    TaskStatus.PAUSED_NEEDS_INTERVENTION,
                ):
                    self._emergency_stop.reset()
                self._idle_event.set()

        self._emit(
            "INFO" if not unhandled_error else "ERROR",
            "runner.finished",
            f"Task {task.name!r} finished with outcome={result.outcome.value}.",
            task_name=task.name,
            outcome=result.outcome.value,
            status=next_status.value,
            metrics=result.metrics,
        )
