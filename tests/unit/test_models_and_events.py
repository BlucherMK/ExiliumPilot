"""Unit tests for core Pydantic models, exception hierarchy, and async EventBus."""

from __future__ import annotations

import asyncio
import threading
from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from exilium_pilot.core.events import EngineEvent, EventBus
from exilium_pilot.models import (
    AppConfig,
    AspectRatioError,
    AssetValidationError,
    CaptureBlackFrameError,
    DebugAnnotation,
    DollGoalStatus,
    DollProgressionConfig,
    ElevationMismatchError,
    EmergencyStopError,
    ExiliumError,
    HsvRange,
    MatchResult,
    OcrBox,
    OcrResult,
    Point,
    Rect,
    SafetyPolicy,
    SupplyStageConfig,
    TaskOutcome,
    TaskRequestAdapter,
    TaskStatus,
    TemplateSpec,
)


def test_safety_policy_immutable_hard_locks() -> None:
    policy = SafetyPolicy()
    assert policy.forbid_collapse_pieces is True
    assert policy.forbid_neural_core is True
    assert policy.allow_stamina_refill is False
    assert policy.min_gold_reserve == 50_000
    assert policy.allow_auto_farm is True
    assert policy.max_farm_cycles_per_goal == 10
    assert policy.stamina_floor == 0
    assert policy.dry_run is False

    with pytest.raises(ValidationError):
        SafetyPolicy(forbid_collapse_pieces=False)  # type: ignore[arg-type]

    with pytest.raises(ValidationError):
        SafetyPolicy(forbid_neural_core=False)  # type: ignore[arg-type]

    with pytest.raises(ValidationError):
        SafetyPolicy(allow_stamina_refill=True)  # type: ignore[arg-type]

    with pytest.raises(ValidationError):
        SafetyPolicy(unexpected_override=True)  # type: ignore[call-arg]

    with pytest.raises(ValidationError):
        policy.forbid_collapse_pieces = False  # type: ignore[misc]

    with pytest.raises(ValidationError):
        policy.forbid_neural_core = False  # type: ignore[misc]

    with pytest.raises(ValidationError):
        policy.allow_stamina_refill = True  # type: ignore[misc]


def test_rect_geometry_helpers() -> None:
    rect = Rect(x=10, y=20, w=100, h=50)
    assert rect.x2 == 110
    assert rect.y2 == 70
    assert rect.center == Point(x=60, y=45)
    assert rect.as_tuple() == (10, 20, 100, 50)

    assert rect.contains(Point(x=10, y=20)) is True
    assert rect.contains(Point(x=60, y=45)) is True
    assert rect.contains(Point(x=109, y=69)) is True
    assert rect.contains(Point(x=110, y=45)) is False
    assert rect.contains(Point(x=60, y=70)) is False
    assert rect.contains(Point(x=9, y=20)) is False

    with pytest.raises(ValidationError):
        rect.x = 0  # type: ignore[misc]

    with pytest.raises(ValidationError):
        Rect(x=0, y=0, w=0, h=10)

    with pytest.raises(ValidationError):
        Rect(x=0, y=0, w=10, h=-5)


def test_exception_hierarchy_and_enums() -> None:
    for exc_cls in (
        AspectRatioError,
        CaptureBlackFrameError,
        ElevationMismatchError,
        EmergencyStopError,
        AssetValidationError,
    ):
        assert issubclass(exc_cls, ExiliumError)
        assert issubclass(exc_cls, Exception)

    assert {s.value for s in TaskStatus} == {
        "IDLE",
        "RUNNING",
        "PAUSED_NEEDS_INTERVENTION",
        "STOPPING",
        "ERROR",
    }
    assert {o.value for o in TaskOutcome} == {
        "SUCCESS",
        "STAMINA_EXHAUSTED",
        "EMERGENCY_STOP",
        "HARD_GUARDRAIL_COLLAPSE_PIECES",
        "HEALER_PAUSED",
        "PARTIAL_BLOCKED",
        "FAILED",
    }
    assert {s.value for s in DollGoalStatus} == {
        "PENDING",
        "IN_PROGRESS",
        "DONE",
        "SKIPPED",
        "BLOCKED",
    }


def test_config_and_vision_models_defaults_and_bounds() -> None:
    cfg = AppConfig()
    assert cfg.server == "cn"
    assert cfg.capture.backend == "print_window"
    assert cfg.capture.window_title_pattern == "少女前线2"
    assert cfg.input.driver == "foreground_humanized"
    assert cfg.input.emergency_stop_vk == 0x79
    assert cfg.input.jitter_px == 4

    hsv = HsvRange(h_min=0, h_max=179, s_min=0, s_max=255, v_min=0, v_max=255)
    tpl = TemplateSpec(name="start_btn", path="assets/start.png", hsv_range=hsv)
    assert tpl.threshold == pytest.approx(0.82)
    assert tpl.roi is None

    box = Rect(x=100, y=200, w=40, h=20)
    match = MatchResult(matched=True, score=0.95, box=box, template_name="start_btn")
    assert match.hsv_passed is True
    assert match.elapsed_ms == 0.0

    ocr = OcrResult(boxes=[OcrBox(text="出击", box=box, confidence=0.99)], elapsed_ms=12.5)
    assert ocr.boxes[0].text == "出击"

    annotation = DebugAnnotation(kind="roi", label="hud", roi=box)
    assert annotation.matched is True

    with pytest.raises(ValidationError):
        HsvRange(h_min=0, h_max=180, s_min=0, s_max=255, v_min=0, v_max=255)


def test_task_request_discriminated_union() -> None:
    supply = TaskRequestAdapter.validate_python(
        {"kind": "supply", "resource_type": "combat_report"}
    )
    assert isinstance(supply, SupplyStageConfig)
    assert supply.stage_tier == "highest"
    assert supply.run_mode == "sweep_preferred"
    assert supply.target_runs == 3
    assert supply.entry_mode == "supply_hub"
    assert supply.sub_category is None

    progression = TaskRequestAdapter.validate_python(
        {
            "kind": "doll_progression",
            "goals": [{"doll_name": "可露凯", "target_level": 60}],
        }
    )
    assert isinstance(progression, DollProgressionConfig)
    assert progression.batch_runs == 3
    assert progression.goals[0].doll_name == "可露凯"
    assert progression.goals[0].target_level == 60
    assert progression.goals[0].allow_breakthrough is True

    with pytest.raises(ValidationError):
        TaskRequestAdapter.validate_python({"kind": "unknown_kind"})

    with pytest.raises(ValidationError):
        TaskRequestAdapter.validate_python({"kind": "doll_progression", "goals": []})


async def test_event_bus_ring_buffer_and_pubsub() -> None:
    bus = EventBus(max_history=3)
    received: list[EngineEvent] = []
    ready = asyncio.Event()

    async def consumer() -> None:
        ready.set()
        async for event in bus.subscribe():
            received.append(event)
            if len(received) == 5:
                break

    task = asyncio.create_task(consumer())
    await ready.wait()
    await asyncio.sleep(0)

    def make_event(idx: int) -> EngineEvent:
        return EngineEvent(
            timestamp=datetime.now(UTC),
            level="INFO",
            category="test",
            message=f"event-{idx}",
            payload={"index": idx},
        )

    # Publish 2 from the event loop thread and 3 from a background worker thread.
    bus.publish(make_event(1))
    bus.publish(make_event(2))

    def worker() -> None:
        for idx in (3, 4, 5):
            bus.publish(make_event(idx))

    thread = threading.Thread(target=worker)
    thread.start()
    thread.join(timeout=5)
    assert not thread.is_alive()

    await asyncio.wait_for(task, timeout=5)

    assert [e.message for e in received] == [f"event-{i}" for i in range(1, 6)]
    assert [e.message for e in bus.recent(limit=10)] == ["event-3", "event-4", "event-5"]
    assert [e.message for e in bus.recent(limit=2)] == ["event-4", "event-5"]
    assert bus.recent(limit=0) == []


async def test_event_bus_unsubscribe_on_cancel(event_bus: EventBus) -> None:
    started = asyncio.Event()

    async def consumer() -> None:
        started.set()
        async for _ in event_bus.subscribe():
            pass

    task = asyncio.create_task(consumer())
    await started.wait()
    await asyncio.sleep(0)
    assert event_bus.subscriber_count == 1

    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert event_bus.subscriber_count == 0

    event_bus.publish(
        EngineEvent(
            timestamp=datetime.now(UTC),
            level="WARNING",
            category="cleanup",
            message="after-cancel",
        )
    )
    assert len(event_bus.recent(limit=5)) == 1
