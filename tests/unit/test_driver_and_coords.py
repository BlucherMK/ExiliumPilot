"""Unit tests for device abstraction layer, coordinate mapping, safety guards, and mock driver."""

from __future__ import annotations

import random
import time
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from exilium_pilot.core.events import EventBus
from exilium_pilot.driver.base import WindowInfo
from exilium_pilot.driver.coords import (
    CANONICAL_HEIGHT,
    CANONICAL_WIDTH,
    CoordinateMapper,
)
from exilium_pilot.driver.hotkey import GlobalEmergencyStop
from exilium_pilot.driver.mock import (
    MockScenario,
    MockState,
    MockTransition,
    RecordedAction,
    ScenarioMockController,
)
from exilium_pilot.driver.win32 import (
    ForegroundHumanizedInput,
    PostMessageInput,
    Win32Controller,
    apply_truncated_jitter,
    check_process_elevation,
    generate_bezier_path,
)
from exilium_pilot.models.common import (
    AspectRatioError,
    CaptureBlackFrameError,
    ElevationMismatchError,
    EmergencyStopError,
    ExiliumError,
    Point,
    Rect,
)
from tests.fixtures.synthetic import crop_template, draw_button, make_canvas


def test_coordinate_mapper_scales_16_9_and_rejects_non_16_9() -> None:
    mapper_720p = CoordinateMapper(1280, 720)
    mapper_720p.validate_aspect_ratio()
    assert mapper_720p.to_client(Point(x=960, y=540)) == Point(x=640, y=360)
    assert mapper_720p.to_canonical(Point(x=640, y=360)) == Point(x=960, y=540)
    assert mapper_720p.to_client(Point(x=1920, y=1080)) == Point(x=1279, y=719)

    raw_720p = np.full((720, 1280, 3), 42, dtype=np.uint8)
    norm_from_720p = mapper_720p.normalize_frame(raw_720p)
    assert norm_from_720p.shape == (CANONICAL_HEIGHT, CANONICAL_WIDTH, 3)
    assert norm_from_720p.dtype == np.uint8

    mapper_1440p = CoordinateMapper(2560, 1440)
    mapper_1440p.validate_aspect_ratio()
    assert mapper_1440p.to_client(Point(x=960, y=540)) == Point(x=1280, y=720)
    assert mapper_1440p.to_canonical(Point(x=1280, y=720)) == Point(x=960, y=540)

    raw_1440p = np.full((1440, 2560, 3), 84, dtype=np.uint8)
    norm_from_1440p = mapper_1440p.normalize_frame(raw_1440p)
    assert norm_from_1440p.shape == (CANONICAL_HEIGHT, CANONICAL_WIDTH, 3)
    assert norm_from_1440p.dtype == np.uint8

    # Exact canonical size returns an independent copy
    canonical = np.full((CANONICAL_HEIGHT, CANONICAL_WIDTH, 3), 10, dtype=np.uint8)
    copied = mapper_720p.normalize_frame(canonical)
    assert copied.shape == (CANONICAL_HEIGHT, CANONICAL_WIDTH, 3)
    assert copied is not canonical

    with pytest.raises(AspectRatioError):
        CoordinateMapper(1280, 1024).validate_aspect_ratio()

    with pytest.raises(AspectRatioError):
        CoordinateMapper(0, 720)

    with pytest.raises(AspectRatioError):
        CoordinateMapper(1280, -10)


def test_black_frame_detection_raises_capture_error() -> None:
    mapper = CoordinateMapper(CANONICAL_WIDTH, CANONICAL_HEIGHT)
    black_frame = np.zeros((CANONICAL_HEIGHT, CANONICAL_WIDTH, 3), dtype=np.uint8)
    with pytest.raises(CaptureBlackFrameError):
        mapper.normalize_frame(black_frame)

    empty_frame = np.zeros((0, 0, 3), dtype=np.uint8)
    with pytest.raises(CaptureBlackFrameError):
        mapper.normalize_frame(empty_frame)


def test_elevation_mismatch_guard_raises(event_bus: EventBus) -> None:
    assert (
        check_process_elevation(
            hwnd=1234,
            current_elevated_fn=lambda: False,
            target_elevated_fn=lambda _hwnd: True,
        )
        is True
    )
    assert (
        check_process_elevation(
            hwnd=1234,
            current_elevated_fn=lambda: True,
            target_elevated_fn=lambda _hwnd: True,
        )
        is False
    )
    assert (
        check_process_elevation(
            hwnd=1234,
            current_elevated_fn=lambda: False,
            target_elevated_fn=lambda _hwnd: False,
        )
        is False
    )

    sent_events: list[dict[str, Any]] = []
    driver = ForegroundHumanizedInput(
        hwnd=1234,
        event_bus=event_bus,
        dry_run=False,
        send_fn=sent_events.append,
        elevation_check_fn=lambda hwnd: check_process_elevation(
            hwnd,
            current_elevated_fn=lambda: False,
            target_elevated_fn=lambda _hwnd: True,
        ),
        sleep_fn=lambda _s: None,
    )
    with pytest.raises(ElevationMismatchError):
        driver.click(Point(x=500, y=500))
    assert sent_events == []

    # PostMessageInput also respects elevation guard
    posted: list[tuple[int, int, int, int]] = []
    bg_driver = PostMessageInput(
        hwnd=1234,
        event_bus=event_bus,
        dry_run=False,
        post_fn=lambda h, m, w, lp: posted.append((h, m, w, lp)),
        elevation_check_fn=lambda _hwnd: True,
        sleep_fn=lambda _s: None,
    )
    with pytest.raises(ElevationMismatchError):
        bg_driver.click(Point(x=500, y=500))
    assert posted == []


def test_humanized_bezier_path_and_dry_run(event_bus: EventBus) -> None:
    rng = random.Random(42)
    start = Point(x=100, y=200)
    end = Point(x=900, y=700)
    path = generate_bezier_path(start, end, steps=12, rng=rng)
    assert len(path) == 13
    assert path[0] == start
    assert path[-1] == end
    assert all(isinstance(p, Point) for p in path)
    # Interior points stay well within a reasonable bounding box around start/end
    assert all(0 <= p.x <= CANONICAL_WIDTH and 0 <= p.y <= CANONICAL_HEIGHT for p in path)

    jittered = apply_truncated_jitter(
        Point(x=2, y=1078),
        jitter_px=6,
        bounds=(CANONICAL_WIDTH, CANONICAL_HEIGHT),
        rng=random.Random(7),
    )
    assert 0 <= jittered.x < CANONICAL_WIDTH
    assert 0 <= jittered.y < CANONICAL_HEIGHT
    assert abs(jittered.x - 2) <= 6
    assert abs(jittered.y - 1078) <= 6

    sent_events: list[dict[str, Any]] = []
    driver = ForegroundHumanizedInput(
        hwnd=42,
        mapper=CoordinateMapper(1280, 720),
        event_bus=event_bus,
        dry_run=True,
        send_fn=sent_events.append,
        elevation_check_fn=lambda _hwnd: False,
        sleep_fn=lambda _s: None,
        rng=random.Random(99),
    )
    driver.click(Point(x=960, y=540), jitter_px=4)
    driver.drag(Point(x=200, y=300), Point(x=800, y=600), duration_ms=300)
    driver.long_press(Point(x=400, y=400), duration_ms=250)
    driver.scroll(Point(x=500, y=500), delta=-120)
    driver.press_key(0x20)

    assert sent_events == []
    events = event_bus.recent(10)
    assert len(events) >= 5
    assert any(
        e.payload.get("action") == "click" and e.payload.get("dry_run") is True for e in events
    )


def test_emergency_stop_interrupts_input_immediately(event_bus: EventBus) -> None:
    hotkey_state = {"pressed": False}

    def fake_key_state(_vk: int) -> int:
        return 0x8000 if hotkey_state["pressed"] else 0

    stop = GlobalEmergencyStop(vk_code=0x79, poll_interval_sec=0.01, key_state_fn=fake_key_state)
    stop.start()
    try:
        assert not stop.is_triggered
        stop.check_or_raise()

        hotkey_state["pressed"] = True
        deadline = time.monotonic() + 0.5
        while not stop.is_triggered and time.monotonic() < deadline:
            time.sleep(0.01)
        assert stop.is_triggered
    finally:
        stop.stop()

    sent_events: list[dict[str, Any]] = []
    driver = ForegroundHumanizedInput(
        hwnd=99,
        emergency_stop=stop,
        event_bus=event_bus,
        dry_run=False,
        send_fn=sent_events.append,
        elevation_check_fn=lambda _hwnd: False,
        is_iconic_fn=lambda _hwnd: False,
        foreground_hwnd_fn=lambda: 99,
        focus_window_fn=lambda _hwnd: None,
        sleep_fn=lambda _s: None,
    )
    with pytest.raises(EmergencyStopError):
        driver.click(Point(x=960, y=540))
    with pytest.raises(EmergencyStopError):
        driver.drag(Point(x=100, y=100), Point(x=400, y=400))
    assert sent_events == []

    # Also verify Win32Controller refuses actions when emergency stop is triggered
    class _DummyCapture:
        def grab(self) -> np.ndarray:
            return make_canvas()

        def get_window_info(self) -> WindowInfo:
            return WindowInfo(
                hwnd=99,
                title="Dummy",
                client_width=CANONICAL_WIDTH,
                client_height=CANONICAL_HEIGHT,
            )

    controller = Win32Controller(
        capture=_DummyCapture(),
        input_driver=driver,
        mapper=CoordinateMapper(CANONICAL_WIDTH, CANONICAL_HEIGHT),
        emergency_stop=stop,
        event_bus=event_bus,
        dry_run=False,
    )
    with pytest.raises(EmergencyStopError):
        controller.capture()
    with pytest.raises(EmergencyStopError):
        controller.click(Point(x=10, y=10))

    stop.reset()
    assert not stop.is_triggered
    stop.check_or_raise()


def test_scenario_mock_controller_state_transitions(tmp_path: Path, event_bus: EventBus) -> None:
    btn_rect = Rect(x=800, y=480, w=320, h=120)
    scenario = MockScenario(
        name="lobby_to_battle",
        initial_state="lobby",
        counters={"stamina": 100, "clears": 0},
        states={
            "lobby": MockState(
                id="lobby",
                transitions=[
                    MockTransition(
                        trigger="click",
                        rect=btn_rect,
                        next_state="battle",
                        counter_deltas={"stamina": -20},
                    )
                ],
            ),
            "battle": MockState(
                id="battle",
                transitions=[
                    MockTransition(
                        trigger="press_key",
                        vk_code=0x0D,
                        next_state="result",
                        counter_deltas={"clears": 1},
                    )
                ],
            ),
            "result": MockState(id="result"),
        },
    )

    def frame_provider(state_id: str, _counters: dict[str, int]) -> np.ndarray:
        canvas = make_canvas((20, 24, 30))
        if state_id == "lobby":
            draw_button(canvas, btn_rect, (40, 140, 220), label="START")
        return canvas

    mock = ScenarioMockController(
        scenario=scenario,
        frame_provider=frame_provider,
        event_bus=event_bus,
        dry_run=False,
    )
    frame = mock.capture()
    assert frame.shape == (CANONICAL_HEIGHT, CANONICAL_WIDTH, 3)
    tpl = crop_template(frame, btn_rect)
    assert tpl.shape == (btn_rect.h, btn_rect.w, 3)

    # Clicking outside transition rect does not advance state
    mock.click(Point(x=100, y=100))
    assert mock.current_state == "lobby"
    assert mock.counters["stamina"] == 100

    # Clicking inside transition rect advances state and updates counters
    mock.click(btn_rect.center)
    assert mock.current_state == "battle"
    assert mock.counters["stamina"] == 80
    assert isinstance(mock.actions[-1], RecordedAction)
    assert mock.actions[-1].kind == "click"
    assert mock.actions[-1].state_before == "lobby"
    assert mock.actions[-1].state_after == "battle"

    # Pressing Enter advances to result
    mock.press_key(0x0D)
    assert mock.current_state == "result"
    assert mock.counters["clears"] == 1

    # dry_run=True records action without mutating state or counters
    dry_mock = ScenarioMockController(scenario=scenario, dry_run=True, event_bus=event_bus)
    dry_frame = dry_mock.capture()
    assert dry_frame.shape == (CANONICAL_HEIGHT, CANONICAL_WIDTH, 3)
    dry_mock.click(btn_rect.center)
    assert dry_mock.current_state == "lobby"
    assert dry_mock.counters["stamina"] == 100
    assert len(dry_mock.actions) == 1
    assert dry_mock.actions[0].state_before == "lobby"
    assert dry_mock.actions[0].state_after == "lobby"

    # YAML round-trip check
    yaml_path = tmp_path / "scenario.yaml"
    import yaml

    yaml_path.write_text(yaml.safe_dump(scenario.model_dump()), encoding="utf-8")
    loaded = MockScenario.from_yaml(yaml_path)
    assert loaded.name == "lobby_to_battle"
    assert loaded.states["lobby"].transitions[0].rect == btn_rect


def test_mid_drag_emergency_stop_releases_at_last_sent_waypoint(event_bus: EventBus) -> None:
    mapper = CoordinateMapper(1280, 720)
    start = Point(x=150, y=200)
    end = Point(x=1500, y=900)
    end_client = mapper.to_client(end)

    # ForegroundHumanizedInput: trigger emergency stop during the 3rd drag move sleep
    fg_stop = GlobalEmergencyStop()
    fg_events: list[dict[str, Any]] = []
    fg_drag_moves = 0

    def fg_sleep(_sec: float) -> None:
        nonlocal fg_drag_moves
        if any(e["kind"] == "mouse_down" for e in fg_events):
            fg_drag_moves += 1
            if fg_drag_moves == 3:
                fg_stop.trigger()

    fg_driver = ForegroundHumanizedInput(
        hwnd=77,
        mapper=mapper,
        emergency_stop=fg_stop,
        event_bus=event_bus,
        dry_run=False,
        send_fn=fg_events.append,
        elevation_check_fn=lambda _hwnd: False,
        is_iconic_fn=lambda _hwnd: False,
        foreground_hwnd_fn=lambda: 77,
        focus_window_fn=lambda _hwnd: None,
        sleep_fn=fg_sleep,
        rng=random.Random(11),
    )
    with pytest.raises(EmergencyStopError):
        fg_driver.drag(start, end, duration_ms=360)

    fg_moves = [e for e in fg_events if e["kind"] == "move"]
    fg_ups = [e for e in fg_events if e["kind"] == "mouse_up"]
    assert len(fg_ups) == 1
    assert (fg_ups[0]["x"], fg_ups[0]["y"]) == (fg_moves[-1]["x"], fg_moves[-1]["y"])
    assert (fg_ups[0]["x"], fg_ups[0]["y"]) != (end_client.x, end_client.y)

    # PostMessageInput: same guarantee for WM_LBUTTONUP
    bg_stop = GlobalEmergencyStop()
    bg_msgs: list[tuple[int, int, int, int]] = []
    bg_drag_moves = 0

    def bg_sleep(_sec: float) -> None:
        nonlocal bg_drag_moves
        if any(m == 0x0201 for _, m, _, _ in bg_msgs):
            bg_drag_moves += 1
            if bg_drag_moves == 3:
                bg_stop.trigger()

    bg_driver = PostMessageInput(
        hwnd=77,
        mapper=mapper,
        emergency_stop=bg_stop,
        event_bus=event_bus,
        dry_run=False,
        post_fn=lambda h, m, w, lp: bg_msgs.append((h, m, w, lp)),
        elevation_check_fn=lambda _hwnd: False,
        sleep_fn=bg_sleep,
        rng=random.Random(11),
    )
    with pytest.raises(EmergencyStopError):
        bg_driver.drag(start, end, duration_ms=360)

    bg_moves = [lp for _, m, _, lp in bg_msgs if m == 0x0200]
    bg_ups = [lp for _, m, _, lp in bg_msgs if m == 0x0202]
    end_lp = ((end_client.y & 0xFFFF) << 16) | (end_client.x & 0xFFFF)
    assert len(bg_ups) == 1
    assert bg_ups[0] == bg_moves[-1]
    assert bg_ups[0] != end_lp


def test_win32_controller_rejects_mismatched_dry_run(event_bus: EventBus) -> None:
    class _DummyCapture:
        def grab(self) -> np.ndarray:
            return make_canvas()

        def get_window_info(self) -> WindowInfo:
            return WindowInfo(
                hwnd=1,
                title="Dummy",
                client_width=CANONICAL_WIDTH,
                client_height=CANONICAL_HEIGHT,
            )

    mapper = CoordinateMapper(CANONICAL_WIDTH, CANONICAL_HEIGHT)
    dry_driver = ForegroundHumanizedInput(
        hwnd=1,
        event_bus=event_bus,
        dry_run=True,
        send_fn=lambda _e: None,
        elevation_check_fn=lambda _hwnd: False,
        sleep_fn=lambda _s: None,
    )
    live_driver = ForegroundHumanizedInput(
        hwnd=1,
        event_bus=event_bus,
        dry_run=False,
        send_fn=lambda _e: None,
        elevation_check_fn=lambda _hwnd: False,
        sleep_fn=lambda _s: None,
    )

    with pytest.raises(ValueError, match="dry_run"):
        Win32Controller(_DummyCapture(), dry_driver, mapper, dry_run=False)
    with pytest.raises(ValueError, match="dry_run"):
        Win32Controller(_DummyCapture(), live_driver, mapper, dry_run=True)

    derived = Win32Controller(_DummyCapture(), dry_driver, mapper)
    assert derived.is_dry_run is True


def test_post_message_scroll_screen_coords_and_stop_cleanup(event_bus: EventBus) -> None:
    stop = GlobalEmergencyStop()
    msgs: list[tuple[int, int, int, int]] = []
    screen_calls: list[tuple[int, int, int]] = []

    def fake_client_to_screen(hwnd: int, x: int, y: int) -> tuple[int, int]:
        screen_calls.append((hwnd, x, y))
        return x + 120, y + 60

    def trigger_during_sleep(_sec: float) -> None:
        stop.trigger()

    bg = PostMessageInput(
        hwnd=55,
        mapper=CoordinateMapper(1280, 720),
        emergency_stop=stop,
        event_bus=event_bus,
        dry_run=False,
        post_fn=lambda h, m, w, lp: msgs.append((h, m, w, lp)),
        elevation_check_fn=lambda _hwnd: False,
        client_to_screen_fn=fake_client_to_screen,
        sleep_fn=trigger_during_sleep,
        rng=random.Random(3),
    )

    # scroll() must pack screen coordinates (ClientToScreen) into WM_MOUSEWHEEL lParam
    bg.scroll(Point(x=960, y=540), delta=-120)
    assert screen_calls == [(55, 640, 360)]
    wheel_msgs = [(w, lp) for _, m, w, lp in msgs if m == 0x020A]
    assert len(wheel_msgs) == 1
    expected_lp = ((420 & 0xFFFF) << 16) | (760 & 0xFFFF)
    assert wheel_msgs[0][1] == expected_lp
    assert wheel_msgs[0][0] == ((-120 & 0xFFFF) << 16)

    # click() posts WM_LBUTTONUP in finally even when stopped mid-hold
    msgs.clear()
    with pytest.raises(EmergencyStopError):
        bg.click(Point(x=960, y=540), jitter_px=0)
    assert [m for _, m, _, _ in msgs] == [0x0200, 0x0201, 0x0202]

    # press_key() posts WM_KEYUP in finally even when stopped mid-hold
    stop.reset()
    msgs.clear()
    with pytest.raises(EmergencyStopError):
        bg.press_key(0x20)
    assert [m for _, m, _, _ in msgs] == [0x0100, 0x0101]

    # dry_run=True scroll() must not call client_to_screen_fn or post_fn
    stop.reset()
    dry_screen_calls: list[tuple[int, int, int]] = []
    dry_msgs: list[tuple[int, int, int, int]] = []
    dry_bg = PostMessageInput(
        hwnd=55,
        mapper=CoordinateMapper(1280, 720),
        emergency_stop=stop,
        event_bus=event_bus,
        dry_run=True,
        post_fn=lambda h, m, w, lp: dry_msgs.append((h, m, w, lp)),
        elevation_check_fn=lambda _hwnd: False,
        client_to_screen_fn=lambda h, x, y: dry_screen_calls.append((h, x, y)) or (x, y),
        sleep_fn=lambda _s: None,
    )
    dry_bg.scroll(Point(x=960, y=540), delta=-120)
    assert dry_screen_calls == []
    assert dry_msgs == []


def test_input_guards_refuse_hwnd_zero_minimized_and_focus_before_send(
    event_bus: EventBus,
) -> None:
    elev_calls: list[int] = []
    sent: list[dict[str, Any]] = []
    posted: list[tuple[int, int, int, int]] = []

    fg_unbound = ForegroundHumanizedInput(
        hwnd=0,
        event_bus=event_bus,
        dry_run=False,
        send_fn=sent.append,
        elevation_check_fn=lambda h: elev_calls.append(h) or False,
        sleep_fn=lambda _s: None,
    )
    with pytest.raises(ExiliumError, match="hwnd=0"):
        fg_unbound.click(Point(x=100, y=100))
    assert elev_calls == []
    assert sent == []

    bg_unbound = PostMessageInput(
        hwnd=0,
        event_bus=event_bus,
        dry_run=False,
        post_fn=lambda h, m, w, lp: posted.append((h, m, w, lp)),
        elevation_check_fn=lambda h: elev_calls.append(h) or False,
        sleep_fn=lambda _s: None,
    )
    with pytest.raises(ExiliumError, match="hwnd=0"):
        bg_unbound.click(Point(x=100, y=100))
    assert elev_calls == []
    assert posted == []

    fg_min = ForegroundHumanizedInput(
        hwnd=123,
        event_bus=event_bus,
        dry_run=False,
        send_fn=sent.append,
        elevation_check_fn=lambda _h: False,
        is_iconic_fn=lambda _h: True,
        foreground_hwnd_fn=lambda: 123,
        focus_window_fn=lambda _h: None,
        sleep_fn=lambda _s: None,
    )
    with pytest.raises(ExiliumError, match="minimized"):
        fg_min.click(Point(x=100, y=100))
    assert sent == []

    order: list[str] = []
    sleeps: list[float] = []
    fg_focus = ForegroundHumanizedInput(
        hwnd=123,
        event_bus=event_bus,
        dry_run=False,
        send_fn=lambda ev: (order.append(f"send:{ev['kind']}"), sent.append(ev)),
        elevation_check_fn=lambda _h: False,
        is_iconic_fn=lambda _h: False,
        foreground_hwnd_fn=lambda: 999,
        focus_window_fn=lambda h: order.append(f"focus:{h}"),
        sleep_fn=lambda sec: sleeps.append(sec),
        rng=random.Random(1),
    )
    fg_focus.click(Point(x=100, y=100), jitter_px=0)
    assert order[0] == "focus:123"
    assert order[1] == "send:move"
    assert sleeps[0] == pytest.approx(0.08)

    # Verify Win32Controller._refresh_window_binding() rebinds hwnd and mapper on resize/relaunch.
    class _DynamicCapture:
        def __init__(self) -> None:
            self.info = WindowInfo(
                hwnd=456,
                title="GF2",
                client_width=1280,
                client_height=720,
                dpi_aware=True,
                backend="print_window",
            )

        def grab(self) -> np.ndarray:
            return np.full((720, 1280, 3), 25, dtype=np.uint8)

        def get_window_info(self) -> WindowInfo:
            return self.info

    cap = _DynamicCapture()
    rebound_driver = ForegroundHumanizedInput(
        hwnd=0,
        mapper=CoordinateMapper(CANONICAL_WIDTH, CANONICAL_HEIGHT),
        event_bus=event_bus,
        dry_run=True,
        send_fn=lambda _e: None,
        elevation_check_fn=lambda _h: False,
        sleep_fn=lambda _s: None,
    )
    ctrl = Win32Controller(
        cap,
        rebound_driver,
        CoordinateMapper(CANONICAL_WIDTH, CANONICAL_HEIGHT),
        event_bus=event_bus,
        dry_run=True,
    )
    frame = ctrl.capture()
    assert frame.shape == (CANONICAL_HEIGHT, CANONICAL_WIDTH, 3)
    assert rebound_driver.hwnd == 456
    assert rebound_driver._mapper.client_width == 1280
    assert rebound_driver._mapper.client_height == 720
