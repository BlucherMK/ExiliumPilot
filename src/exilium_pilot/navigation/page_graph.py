"""Declarative PageGraph router using Dijkstra shortest paths and redirect-loop breaking."""

from __future__ import annotations

import heapq
import threading
import time
from collections.abc import Callable, Sequence
from datetime import UTC, datetime

import numpy as np

from exilium_pilot.core.events import EngineEvent, EventBus, EventLevel
from exilium_pilot.driver.base import Controller
from exilium_pilot.models.common import EmergencyStopError, TaskOutcome
from exilium_pilot.models.vision import DebugAnnotation
from exilium_pilot.navigation.healer import (
    DeterministicHealer,
    HardGuardrailError,
    evaluate_anchor_group,
    execute_transition_action,
)
from exilium_pilot.navigation.schema import PageMatch, PageSpec, RecoveryAction, TransitionSpec
from exilium_pilot.vision.matcher import TemplateMatcher
from exilium_pilot.vision.ocr import LocalOcrEngine


def _has_ping_pong_cycle(history: Sequence[str]) -> bool:
    """Return True when the tail of ``history`` repeats a 2-page alternation ``>= 2`` times."""
    return (
        len(history) >= 4
        and history[-1] == history[-3]
        and history[-2] == history[-4]
        and history[-1] != history[-2]
    )


class PageGraph:
    """Global page detector and shortest-path navigator with cycle/retry recovery."""

    def __init__(
        self,
        pages: Sequence[PageSpec],
        matcher: TemplateMatcher,
        ocr: LocalOcrEngine,
        controller: Controller,
        healer: DeterministicHealer | None = None,
        event_bus: EventBus | None = None,
        step_sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        pages_by_id: dict[str, PageSpec] = {}
        for page in pages:
            if page.id in pages_by_id:
                raise ValueError(f"Duplicate page id in PageGraph: {page.id!r}")
            pages_by_id[page.id] = page

        self._pages_by_id = pages_by_id
        self._pages_sorted = sorted(pages, key=lambda p: p.priority, reverse=True)
        self._matcher = matcher
        self._ocr = ocr
        self._controller = controller
        self._healer = healer
        self._event_bus = event_bus
        self._step_sleep_fn = step_sleep_fn

    def _publish(
        self,
        level: EventLevel,
        category: str,
        message: str,
        payload: dict[str, object] | None = None,
    ) -> None:
        if self._event_bus is None:
            return
        self._event_bus.publish(
            EngineEvent(
                timestamp=datetime.now(UTC),
                level=level,
                category=category,
                message=message,
                payload=payload or {},
            )
        )

    def _invoke_healer(
        self,
        frame: np.ndarray,
        annotations: Sequence[DebugAnnotation],
        task_name: str,
    ) -> RecoveryAction | None:
        if self._healer is None:
            return None
        action = self._healer.try_recover(frame, task_name=task_name, annotations=annotations)
        if action == RecoveryAction.HARD_GUARDRAIL_ABORT:
            raise HardGuardrailError(
                f"{TaskOutcome.HARD_GUARDRAIL_COLLAPSE_PIECES.value}: "
                "aborting navigation due to forbidden currency/item popup"
            )
        return action

    def detect_page(self, frame: np.ndarray) -> PageMatch:
        """Identify the highest-``(priority, confidence)`` matching page for ``frame``."""
        best_rank: tuple[int, float] | None = None
        best_match: PageMatch | None = None
        all_annotations: list[DebugAnnotation] = []

        for page in self._pages_sorted:
            matched, confidence, page_anns = evaluate_anchor_group(
                frame, page.anchors, self._matcher, self._ocr
            )
            all_annotations.extend(page_anns)
            if not matched:
                continue
            rank = (page.priority, confidence)
            if best_rank is None or rank > best_rank:
                best_rank = rank
                best_match = PageMatch(
                    page_id=page.id,
                    confidence=confidence,
                    annotations=page_anns,
                )

        if best_match is not None:
            return best_match
        return PageMatch(page_id="UNKNOWN", confidence=0.0, annotations=all_annotations)

    def find_path(self, src: str, dst: str) -> list[TransitionSpec]:
        """Compute minimum-cost transition path from ``src`` to ``dst`` via Dijkstra."""
        if src not in self._pages_by_id:
            raise ValueError(f"Unknown source page: {src!r}")
        if dst not in self._pages_by_id:
            raise ValueError(f"Unknown destination page: {dst!r}")
        if src == dst:
            return []

        counter = 0
        heap: list[tuple[float, int, str, list[TransitionSpec]]] = [(0.0, counter, src, [])]
        best_cost: dict[str, float] = {src: 0.0}

        while heap:
            cost, _, node, path = heapq.heappop(heap)
            if cost > best_cost.get(node, float("inf")):
                continue
            if node == dst:
                return path
            for edge in self._pages_by_id[node].transitions:
                if edge.target not in self._pages_by_id:
                    continue
                next_cost = cost + edge.cost
                if next_cost < best_cost.get(edge.target, float("inf")):
                    best_cost[edge.target] = next_cost
                    counter += 1
                    heapq.heappush(heap, (next_cost, counter, edge.target, [*path, edge]))

        raise ValueError(f"No path from {src!r} to {dst!r}")

    def navigate_to(
        self,
        target_page_id: str,
        *,
        max_steps: int = 12,
        max_retries_per_step: int = 3,
        task_name: str = "navigation",
        stop_event: threading.Event | None = None,
    ) -> bool:
        """Navigate from the current captured frame to ``target_page_id``."""
        if target_page_id not in self._pages_by_id:
            raise ValueError(f"Unknown target page: {target_page_id!r}")

        history: list[str] = []
        edge_attempts: dict[tuple[str, str], int] = {}
        last_edge: tuple[str, str] | None = None

        for _ in range(max_steps):
            if stop_event is not None and stop_event.is_set():
                raise EmergencyStopError("Task stop requested during navigation.")
            frame = self._controller.capture()
            if self._healer is not None:
                self._healer.guard_no_danger_keyword(frame, task_name=task_name)
            match = self.detect_page(frame)
            current = match.page_id

            if current == target_page_id:
                if self._healer is not None:
                    self._healer.reset_failure_count()
                self._publish(
                    "INFO",
                    "navigation",
                    f"Reached target page {target_page_id!r}",
                    {"task_name": task_name, "target": target_page_id},
                )
                return True

            if current == "UNKNOWN":
                action = self._invoke_healer(frame, match.annotations, task_name)
                if action is None or action in (
                    RecoveryAction.PAUSED_WITH_SNAPSHOT,
                    RecoveryAction.NO_ACTION,
                ):
                    return False
                if action in (RecoveryAction.DISMISSED_POPUP, RecoveryAction.FALLBACK_NAV):
                    history.clear()
                continue

            if last_edge is not None:
                src_prev, dst_prev = last_edge
                if current == dst_prev:
                    edge_attempts.pop(last_edge, None)
                    last_edge = None
                elif current != src_prev:
                    last_edge = None

            if not history or history[-1] != current:
                history.append(current)

            if _has_ping_pong_cycle(history):
                self._publish(
                    "WARNING",
                    "navigation.cycle",
                    f"Detected ping-pong redirect cycle: {history[-4:]}",
                    {"task_name": task_name, "history": history[-4:]},
                )
                action = self._invoke_healer(frame, match.annotations, task_name)
                if action is None or action in (
                    RecoveryAction.PAUSED_WITH_SNAPSHOT,
                    RecoveryAction.NO_ACTION,
                ):
                    return False
                if action in (RecoveryAction.DISMISSED_POPUP, RecoveryAction.FALLBACK_NAV):
                    history.clear()
                continue

            try:
                path = self.find_path(current, target_page_id)
            except ValueError:
                action = self._invoke_healer(frame, match.annotations, task_name)
                if action is None or action in (
                    RecoveryAction.PAUSED_WITH_SNAPSHOT,
                    RecoveryAction.NO_ACTION,
                ):
                    return False
                if action in (RecoveryAction.DISMISSED_POPUP, RecoveryAction.FALLBACK_NAV):
                    history.clear()
                continue

            edge = path[0]
            edge_key = (current, edge.target)
            if edge_attempts.get(edge_key, 0) >= max_retries_per_step:
                self._publish(
                    "WARNING",
                    "navigation.retry",
                    f"Retry cap reached on {current!r} -> {edge.target!r}",
                    {"task_name": task_name, "edge": [current, edge.target]},
                )
                action = self._invoke_healer(frame, match.annotations, task_name)
                if action is None or action in (
                    RecoveryAction.PAUSED_WITH_SNAPSHOT,
                    RecoveryAction.NO_ACTION,
                ):
                    return False
                if action in (RecoveryAction.DISMISSED_POPUP, RecoveryAction.FALLBACK_NAV):
                    history.clear()
                if action == RecoveryAction.DISMISSED_POPUP:
                    edge_attempts[edge_key] = max(0, max_retries_per_step - 1)
                continue

            edge_attempts[edge_key] = edge_attempts.get(edge_key, 0) + 1
            last_edge = edge_key
            ok, _ = execute_transition_action(
                frame, edge.action, self._matcher, self._ocr, self._controller
            )
            if ok and edge.wait_ms > 0:
                wait_sec = edge.wait_ms / 1000.0
                if stop_event is not None and self._step_sleep_fn is time.sleep:
                    if stop_event.wait(wait_sec):
                        raise EmergencyStopError("Task stop requested during navigation.")
                else:
                    self._step_sleep_fn(wait_sec)

        if stop_event is not None and stop_event.is_set():
            raise EmergencyStopError("Task stop requested during navigation.")
        final_frame = self._controller.capture()
        if self._healer is not None:
            self._healer.guard_no_danger_keyword(final_frame, task_name=task_name)
        final_match = self.detect_page(final_frame)
        if final_match.page_id == target_page_id:
            if self._healer is not None:
                self._healer.reset_failure_count()
            self._publish(
                "INFO",
                "navigation",
                f"Reached target page {target_page_id!r}",
                {"task_name": task_name, "target": target_page_id},
            )
            return True
        return False
