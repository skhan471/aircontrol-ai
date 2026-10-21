"""Unit and integration tests for Milestone 4 Step 3: Optional Dwell-Based Selection & Click Arbitration."""

from __future__ import annotations

from pathlib import Path
from typing import List, Optional
import numpy as np
import pytest

from aircontrol.control.backend import MouseButton
from aircontrol.control.coordinator import ControlCoordinator
from aircontrol.control.dispatcher import ActionDispatcher
from aircontrol.control.filter import OneEuroFilter2D
from aircontrol.control.mapping import CoordinateMapper
from aircontrol.control.mock import MockActionBackend
from aircontrol.core.config import AppConfig, DwellConfig
from aircontrol.core.types import (
    ControlState,
    HandLandmarks,
    LANDMARK_NAMES,
    LandmarkPacket,
    LandmarkPoint,
)
from aircontrol.gestures.dwell import DwellDetector, DwellEvent
from aircontrol.gestures.pinch import PinchDetector, PinchEvent
from aircontrol.gestures.scroll import ScrollDetector
from aircontrol.intent.classifier import RuleBasedIntentClassifier
from aircontrol.recording.replay import DeterministicReplayer
from aircontrol.recording.session import SessionRecorder


def _make_packet(
    frame_id: int,
    timestamp_s: float,
    anchor_norm_x: float = 0.50,
    anchor_norm_y: float = 0.50,
    pinch_norm_dist: float = 0.50,
    has_hand: bool = True,
) -> LandmarkPacket:
    """Create a synthetic LandmarkPacket with controllable anchor position and pinch distance."""
    ts_ns = int(round(timestamp_s * 1e9))
    hands: List[HandLandmarks] = []
    if has_hand:
        pts: List[LandmarkPoint] = []
        for idx in range(21):
            name = LANDMARK_NAMES[idx]
            x, y, z = anchor_norm_x, anchor_norm_y, 0.0
            if idx == 0:
                x, y = anchor_norm_x, anchor_norm_y + 0.15
            elif idx == 9:
                x, y = anchor_norm_x, anchor_norm_y
            elif idx == 4:
                x, y = anchor_norm_x - (pinch_norm_dist * 0.15) / 2.0, anchor_norm_y - 0.05
            elif idx == 8:
                x, y = anchor_norm_x + (pinch_norm_dist * 0.15) / 2.0, anchor_norm_y - 0.05
            pts.append(LandmarkPoint(index=idx, name=name, x=x, y=y, z=z))
        hands.append(HandLandmarks(handedness="Right", score=0.99, landmarks=pts, world_landmarks=None))

    return LandmarkPacket(
        frame_id=frame_id,
        t_capture_start_ns=ts_ns - 5_000_000,
        t_capture_end_ns=ts_ns - 2_000_000,
        t_infer_start_ns=ts_ns - 2_000_000,
        t_infer_end_ns=ts_ns,
        image=np.zeros((480, 640, 3), dtype=np.uint8),
        hands=hands,
        width=640,
        height=480,
    )


def _build_dispatcher(preset: str) -> tuple[ActionDispatcher, MockActionBackend, ControlCoordinator, AppConfig]:
    cfg = AppConfig.from_preset(preset)
    backend = MockActionBackend(screen_size=(1920, 1080))
    coordinator = ControlCoordinator(backend=backend, initial_state=ControlState.ACTIVE_CONTROL)
    mapper = CoordinateMapper(
        screen_size=backend.get_screen_size(),
        anchor=cfg.mapping.anchor,
        active_margin_x=cfg.mapping.active_margin_x,
        active_margin_y=cfg.mapping.active_margin_y,
        mirror_x=cfg.mapping.mirror_x,
        mirror_y=cfg.mapping.mirror_y,
    )
    pinch_det = PinchDetector(
        press_threshold=cfg.gesture.press_threshold,
        release_threshold=cfg.gesture.release_threshold,
        hysteresis_enabled=cfg.gesture.hysteresis_enabled,
        rearm_enabled=cfg.gesture.rearm_enabled,
    )
    scroll_det = ScrollDetector(threshold=cfg.gesture.scroll_threshold)
    filt = OneEuroFilter2D(
        fc_min=cfg.filters.fc_min,
        beta=cfg.filters.beta,
        d_cutoff=cfg.filters.d_cutoff,
        max_gap_s=cfg.filters.max_gap_s,
        pinch_stabilization=cfg.filters.pinch_stabilization,
    )
    intent_cls = RuleBasedIntentClassifier(config=cfg.intent) if cfg.intent.enabled else None
    dwell_det = DwellDetector(config=cfg.dwell) if cfg.dwell.enabled else None

    dispatcher = ActionDispatcher(
        backend=backend,
        coordinator=coordinator,
        mapper=mapper,
        pinch_detector=pinch_det,
        scroll_detector=scroll_det,
        filter=filt,
        latch_enabled=cfg.gesture.latch_enabled,
        latch_radius_px=cfg.gesture.latch_radius_px,
        latch_timeout_s=cfg.gesture.latch_timeout_s,
        intent_classifier=intent_cls,
        dwell_detector=dwell_det,
    )
    return dispatcher, backend, coordinator, cfg


@pytest.mark.parametrize("preset", ["m4_dwell", "m4_full"])
def test_successful_dwell_click(preset: str) -> None:
    """1. Holding stationary for dwell_duration_ms (800 ms) triggers exactly one left-click."""
    dispatcher, backend, _, _ = _build_dispatcher(preset)
    dwell_events = []
    progress_trace = []

    for i in range(30):  # 30 frames at 30 Hz = 966 ms
        t = 1.0 + i * (1.0 / 30.0)
        pkt = _make_packet(i, t, anchor_norm_x=0.50, anchor_norm_y=0.50)
        ev = dispatcher.process_frame(pkt, timestamp_s=t)
        progress_trace.append(ev.dwell_progress)
        if ev.gesture_name == "DWELL_CLICK":
            dwell_events.append(ev)

    assert len(dwell_events) == 1
    assert any(0.1 < p < 0.9 for p in progress_trace)
    click_events = [e for e in backend.events if e[0] == "click"]
    assert len(click_events) == 1
    assert not backend.is_button_down(MouseButton.LEFT)


def test_movement_cancellation_before_dwell_completes() -> None:
    """2. Moving beyond move_cancel_radius_px before 800 ms cancels pending dwell without clicking."""
    det = DwellDetector(DwellConfig(enabled=True, dwell_duration_ms=800.0, move_cancel_radius_px=22.0))
    r = det.update(timestamp_s=1.00, cursor_pos=(500, 500))
    assert r.event == DwellEvent.ACCUMULATING
    for i in range(1, 13):  # 12 steps * 33.3 ms = 400 ms
        r = det.update(timestamp_s=1.00 + i * (1.0 / 30.0), cursor_pos=(505, 500))
    assert r.event == DwellEvent.ACCUMULATING
    assert 0.45 <= r.progress <= 0.55

    # Excursion of 30 px (> 22 px) cancels dwell
    r2 = det.update(timestamp_s=1.45, cursor_pos=(530, 500))
    assert r2.event == DwellEvent.CANCELLED
    assert r2.progress == 0.0
    assert det.total_dwell_clicks == 0


def test_tracking_loss_cancellation() -> None:
    """3. Losing hand tracking during dwell resets progress to 0.0 and prevents click."""
    dispatcher, backend, _, _ = _build_dispatcher("m4_full")
    for i in range(15):  # 500 ms accumulation
        t = 1.0 + i * (1.0 / 30.0)
        ev = dispatcher.process_frame(_make_packet(i, t), timestamp_s=t)
    assert ev.dwell_progress > 0.4

    # Hand lost at 533 ms
    ev_lost = dispatcher.process_frame(_make_packet(15, 1.533, has_hand=False), timestamp_s=1.533)
    assert ev_lost.dwell_progress == 0.0
    assert ev_lost.gesture_name != "DWELL_CLICK"
    assert len([e for e in backend.events if e[0] == "click"]) == 0


def test_emergency_stop_during_dwell() -> None:
    """4. Emergency stop during dwell immediately cancels dwell and blocks dispatch."""
    dispatcher, backend, coordinator, _ = _build_dispatcher("m4_full")
    for i in range(15):
        t = 1.0 + i * (1.0 / 30.0)
        ev = dispatcher.process_frame(_make_packet(i, t), timestamp_s=t)
    assert ev.dwell_progress > 0.4

    coordinator.emergency_stop(trigger="test", reason="estop_during_dwell")
    assert dispatcher.dwell_detector is not None
    assert dispatcher.dwell_detector.progress == 0.0

    # Subsequent frame at >800 ms does not click
    ev_after = dispatcher.process_frame(_make_packet(25, 1.85), timestamp_s=1.85)
    assert ev_after.dwell_progress == 0.0
    assert ev_after.action_dispatched is False
    assert len([e for e in backend.events if e[0] == "click"]) == 0


def test_disarm_during_dwell() -> None:
    """5. Disarming control during dwell immediately cancels dwell and blocks dispatch."""
    dispatcher, backend, coordinator, _ = _build_dispatcher("m4_dwell")
    for i in range(15):
        t = 1.0 + i * (1.0 / 30.0)
        ev = dispatcher.process_frame(_make_packet(i, t), timestamp_s=t)
    assert ev.dwell_progress > 0.4

    coordinator.disarm_control(trigger="test", reason="disarm_during_dwell")
    assert dispatcher.dwell_detector is not None
    assert dispatcher.dwell_detector.progress == 0.0

    ev_after = dispatcher.process_frame(_make_packet(25, 1.85), timestamp_s=1.85)
    assert ev_after.dwell_progress == 0.0
    assert ev_after.action_dispatched is False
    assert len([e for e in backend.events if e[0] == "click"]) == 0


def test_repeated_stationary_hand_lockout() -> None:
    """6. Holding stationary for 5.0 seconds produces exactly 1 dwell click; cooldown expiry never re-triggers."""
    dispatcher, backend, _, _ = _build_dispatcher("m4_full")
    dwell_clicks = 0
    for i in range(150):  # 5.0 seconds at 30 Hz
        t = 1.0 + i * (1.0 / 30.0)
        ev = dispatcher.process_frame(_make_packet(i, t, anchor_norm_x=0.50, anchor_norm_y=0.50), timestamp_s=t)
        if ev.gesture_name == "DWELL_CLICK":
            dwell_clicks += 1

    assert dwell_clicks == 1
    assert len([e for e in backend.events if e[0] == "click"]) == 1


def test_rearming_after_sufficient_movement() -> None:
    """7. Moving beyond rearm_distance_px after a dwell click re-arms detector for a second dwell click."""
    det = DwellDetector(
        DwellConfig(
            enabled=True,
            dwell_duration_ms=800.0,
            move_cancel_radius_px=22.0,
            rearm_distance_px=45.0,
            cooldown_ms=250.0,
        )
    )
    # First dwell click at (500, 500) over 25 frames at 30 Hz
    r_click1 = None
    for i in range(26):
        t = 1.00 + i * (1.0 / 30.0)
        res = det.update(timestamp_s=t, cursor_pos=(500, 500))
        if res.event == DwellEvent.DWELL_CLICK:
            r_click1 = res
    assert r_click1 is not None
    assert r_click1.event == DwellEvent.DWELL_CLICK
    assert not det.is_rearmed

    # Small movement (20 px < 45 px) after cooldown does NOT rearm
    for i in range(10):
        t = 1.90 + i * (1.0 / 30.0)
        r_small = det.update(timestamp_s=t, cursor_pos=(520, 500))
    assert not r_small.is_rearmed
    assert r_small.progress == 0.0

    # Move to (560, 500) -> 60 px from (500, 500) (>= 45 px) rearms detector
    r_rearm = det.update(timestamp_s=2.30, cursor_pos=(560, 500))
    assert r_rearm.is_rearmed

    # Hold stationary at (560, 500) for > 800 ms -> second dwell click
    r_click2 = None
    for i in range(1, 28):
        t = 2.30 + i * (1.0 / 30.0)
        res = det.update(timestamp_s=t, cursor_pos=(560, 500))
        if res.event == DwellEvent.DWELL_CLICK:
            r_click2 = res
    assert r_click2 is not None
    assert r_click2.event == DwellEvent.DWELL_CLICK
    assert det.total_dwell_clicks == 2


def test_pinch_vs_dwell_simultaneous_arbitration() -> None:
    """8. Pinch onset takes priority over dwell, cancels pending dwell, and never dispatches two clicks."""
    dispatcher, backend, _, _ = _build_dispatcher("m4_full")

    # Accumulate dwell for ~766 ms (23 frames)
    for i in range(24):
        t = 1.0 + i * (1.0 / 30.0)
        ev = dispatcher.process_frame(_make_packet(i, t, pinch_norm_dist=0.50), timestamp_s=t)
    assert ev.dwell_progress > 0.85

    # On the exact frame when 800 ms elapses (i=24, t=1.80s), user performs a pinch (pinch_norm_dist=0.15)
    t_sim = 1.0 + 24 * (1.0 / 30.0)
    ev_sim = dispatcher.process_frame(_make_packet(24, t_sim, pinch_norm_dist=0.15), timestamp_s=t_sim)
    assert ev_sim.gesture_name == "PINCH_CLICK"
    assert ev_sim.dwell_progress == 0.0

    # Release pinch on next frame and hold stationary for another 1.0s at same position -> no extra dwell click
    for i in range(25, 60):
        t = 1.0 + i * (1.0 / 30.0)
        ev_post = dispatcher.process_frame(_make_packet(i, t, pinch_norm_dist=0.50), timestamp_s=t)
        assert ev_post.gesture_name != "DWELL_CLICK"

    down_events = [e for e in backend.events if e[0] == "mouse_down"]
    dwell_clicks = [e for e in backend.events if e[0] == "click"]
    assert len(down_events) == 1
    assert len(dwell_clicks) == 0


def test_camera_reconnection_resets_dwell() -> None:
    """9. Camera reconnection resets any pending dwell progress and anchor."""
    dispatcher, backend, _, _ = _build_dispatcher("m4_full")
    for i in range(15):
        t = 1.0 + i * (1.0 / 30.0)
        ev = dispatcher.process_frame(_make_packet(i, t), timestamp_s=t)
    assert ev.dwell_progress > 0.4

    dispatcher.reset_for_camera_reconnect()
    assert dispatcher.dwell_detector is not None
    assert dispatcher.dwell_detector.progress == 0.0
    assert dispatcher.dwell_detector.anchor_pos is None
    assert len([e for e in backend.events if e[0] == "click"]) == 0


def test_shutdown_during_dwell_releases_and_cancels() -> None:
    """10. Shutdown sequence disarms control, resets pending dwell, and releases all buttons."""
    dispatcher, backend, coordinator, _ = _build_dispatcher("m4_full")
    for i in range(15):
        t = 1.0 + i * (1.0 / 30.0)
        dispatcher.process_frame(_make_packet(i, t), timestamp_s=t)

    # Simulate shutdown steps
    coordinator.disarm_control(trigger="shutdown", reason="application_shutdown")
    dispatcher.reset_for_camera_reconnect()
    backend.release_all()

    assert coordinator.state == ControlState.DISABLED
    assert dispatcher.dwell_detector is not None
    assert dispatcher.dwell_detector.progress == 0.0
    assert not backend.is_button_down(MouseButton.LEFT)
    assert len([e for e in backend.events if e[0] == "click"]) == 0


@pytest.mark.parametrize("preset", ["m4_dwell", "m4_full"])
def test_strict_deterministic_replay_for_dwell_presets(tmp_path: Path, preset: str) -> None:
    """11. Recording and replaying an m4_dwell or m4_full session yields 100% deterministic match."""
    dispatcher, _, _, cfg = _build_dispatcher(preset)
    recorder = SessionRecorder(logs_dir=tmp_path, config=cfg)

    for i in range(45):
        t = 1.0 + i * (1.0 / 30.0)
        # Hold stationary for 30 frames (dwell click), then move to new position
        nx = 0.50 if i < 30 else 0.65
        pkt = _make_packet(i, t, anchor_norm_x=nx, anchor_norm_y=0.50)
        ev = dispatcher.process_frame(pkt, timestamp_s=t)
        recorder.record_frame(pkt, ev)
    recorder.close()

    replayer = DeterministicReplayer(preset=preset)
    summary = replayer.replay_session(recorder.session_file_path)
    assert summary.is_deterministic is True
    assert summary.gesture_match_rate == 1.0
    assert summary.cursor_match_rate == 1.0
    assert summary.intent_match_rate == 1.0
    assert any(c.replayed_gesture == "DWELL_CLICK" for c in summary.comparisons)
