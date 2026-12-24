"""Deterministic headless ScenarioMockController for offline simulation and testing."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

import cv2
import numpy as np
import yaml
from pydantic import BaseModel, Field

from exilium_pilot.core.events import EngineEvent, EventBus
from exilium_pilot.driver.base import Controller, WindowInfo
from exilium_pilot.driver.coords import CANONICAL_HEIGHT, CANONICAL_WIDTH, CoordinateMapper
from exilium_pilot.driver.hotkey import GlobalEmergencyStop
from exilium_pilot.models.common import Point, Rect

ActionKind = Literal["click", "long_press", "drag", "scroll", "press_key"]
TransitionTrigger = Literal["click", "press_key", "scroll", "drag"]


class RecordedAction(BaseModel):
    """Audit record of an action received by ScenarioMockController."""

    kind: ActionKind
    point: Point | None = None
    end_point: Point | None = None
    value: int | None = None
    state_before: str = ""
    state_after: str = ""


class MockTransition(BaseModel):
    """State transition rule triggered by a matching input action."""

    trigger: TransitionTrigger = "click"
    rect: Rect | None = None
    vk_code: int | None = None
    next_state: str
    counter_deltas: dict[str, int] = Field(default_factory=dict)


class MockState(BaseModel):
    """Single screen state in a mock scenario graph."""

    id: str
    frame_path: str | None = None
    transitions: list[MockTransition] = Field(default_factory=list)


class MockScenario(BaseModel):
    """Serializable deterministic scenario graph for headless testing."""

    name: str
    initial_state: str
    states: dict[str, MockState]
    counters: dict[str, int] = Field(default_factory=dict)

    @classmethod
    def from_yaml(cls, path: Path) -> MockScenario:
        """Load and validate a MockScenario definition from a YAML file."""
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
        return cls.model_validate(raw)


def _synthesize_state_frame(state: MockState, counters: dict[str, int]) -> np.ndarray:
    canvas = np.empty((CANONICAL_HEIGHT, CANONICAL_WIDTH, 3), dtype=np.uint8)
    canvas[:, :] = (24, 28, 34)
    cv2.rectangle(canvas, (16, 16), (CANONICAL_WIDTH - 17, CANONICAL_HEIGHT - 17), (64, 76, 92), 2)
    cv2.putText(
        canvas,
        f"STATE: {state.id}",
        (48, 88),
        cv2.FONT_HERSHEY_SIMPLEX,
        1.4,
        (220, 230, 245),
        2,
        cv2.LINE_AA,
    )
    if counters:
        summary = "  ".join(f"{k}={v}" for k, v in counters.items())
        cv2.putText(
            canvas,
            summary,
            (48, 136),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.9,
            (150, 200, 180),
            2,
            cv2.LINE_AA,
        )
    for trans in state.transitions:
        if trans.rect is not None:
            r = trans.rect
            cv2.rectangle(canvas, (r.x, r.y), (r.x2 - 1, r.y2 - 1), (70, 130, 180), 2)
            cv2.putText(
                canvas,
                f"-> {trans.next_state}",
                (r.x + 8, r.y + min(30, r.h - 6)),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.7,
                (200, 220, 240),
                1,
                cv2.LINE_AA,
            )
    return canvas


class ScenarioMockController(Controller):
    """Stateful mock Controller driving transitions over a MockScenario."""

    def __init__(
        self,
        scenario: MockScenario,
        frame_provider: Callable[[str, dict[str, int]], np.ndarray] | None = None,
        emergency_stop: GlobalEmergencyStop | None = None,
        dry_run: bool = False,
        event_bus: EventBus | None = None,
    ) -> None:
        if scenario.initial_state not in scenario.states:
            raise ValueError(
                f"Initial state {scenario.initial_state!r} not found in scenario {scenario.name!r}."
            )
        self.scenario = scenario
        self._frame_provider = frame_provider
        self._emergency_stop = emergency_stop or GlobalEmergencyStop()
        self._dry_run = dry_run
        self._event_bus = event_bus
        self._mapper = CoordinateMapper(CANONICAL_WIDTH, CANONICAL_HEIGHT)
        self.current_state: str = scenario.initial_state
        self.counters: dict[str, int] = dict(scenario.counters)
        self.actions: list[RecordedAction] = []

    @property
    def is_dry_run(self) -> bool:
        return self._dry_run

    def set_dry_run(self, dry_run: bool) -> None:
        self._dry_run = dry_run

    def capture(self) -> np.ndarray:
        self._emergency_stop.check_or_raise()
        state = self.scenario.states[self.current_state]
        if self._frame_provider is not None:
            raw = self._frame_provider(self.current_state, dict(self.counters))
        elif state.frame_path and Path(state.frame_path).is_file():
            loaded = cv2.imread(state.frame_path, cv2.IMREAD_COLOR)
            raw = loaded if loaded is not None else _synthesize_state_frame(state, self.counters)
        else:
            raw = _synthesize_state_frame(state, self.counters)
        return self._mapper.normalize_frame(raw)

    def _record_and_transition(
        self,
        kind: ActionKind,
        *,
        trigger: TransitionTrigger | None,
        pt: Point | None = None,
        end_pt: Point | None = None,
        value: int | None = None,
    ) -> None:
        self._emergency_stop.check_or_raise()
        state_before = self.current_state
        state_after = state_before

        if trigger is not None:
            for trans in self.scenario.states[state_before].transitions:
                if trans.trigger != trigger:
                    continue
                if trigger == "press_key":
                    if trans.vk_code is not None and trans.vk_code != value:
                        continue
                elif trans.rect is not None and (pt is None or not trans.rect.contains(pt)):
                    continue

                if not self._dry_run:
                    if trans.next_state not in self.scenario.states:
                        raise ValueError(
                            f"Transition target state {trans.next_state!r} not in scenario."
                        )
                    state_after = trans.next_state
                    self.current_state = state_after
                    for key, delta in trans.counter_deltas.items():
                        self.counters[key] = self.counters.get(key, 0) + delta
                break

        action = RecordedAction(
            kind=kind,
            point=pt,
            end_point=end_pt,
            value=value,
            state_before=state_before,
            state_after=state_after,
        )
        self.actions.append(action)

        if self._event_bus is not None:
            self._event_bus.publish(
                EngineEvent(
                    timestamp=datetime.now(UTC),
                    level="INFO",
                    category="mock_input",
                    message=f"mock {kind} ({state_before} -> {state_after})",
                    payload={**action.model_dump(), "dry_run": self._dry_run},
                )
            )

    def click(self, pt: Point, *, jitter_px: int = 4) -> None:
        del jitter_px
        self._record_and_transition("click", trigger="click", pt=pt)

    def long_press(self, pt: Point, duration_ms: int) -> None:
        self._record_and_transition("long_press", trigger=None, pt=pt, value=duration_ms)

    def drag(self, start: Point, end: Point, duration_ms: int = 450) -> None:
        self._record_and_transition("drag", trigger="drag", pt=start, end_pt=end, value=duration_ms)

    def scroll(self, pt: Point, delta: int) -> None:
        self._record_and_transition("scroll", trigger="scroll", pt=pt, value=delta)

    def press_key(self, vk_code: int) -> None:
        self._record_and_transition("press_key", trigger="press_key", value=vk_code)

    def get_window_info(self) -> WindowInfo:
        return WindowInfo(
            hwnd=0,
            title=f"Mock:{self.scenario.name}",
            client_width=CANONICAL_WIDTH,
            client_height=CANONICAL_HEIGHT,
            dpi_aware=True,
            elevated_mismatch=False,
            backend="mock",
        )

    def close(self) -> None:
        self._emergency_stop.stop()
