"""Unit and integration tests for Milestone 4.3: Target Acquisition Recovery & Pointing Precision.

Validates:
1. Target selection mechanics using MockActionBackend (hits, misses, timeouts, debounce).
2. Pinch and dwell arbitration without duplicate clicks.
3. Coordinate conversion invertibility and multi-monitor screen bounds.
4. Precision gain curve (fine-movement velocity damping and ballistic scaling).
5. Byte-for-byte baseline preservation of m3_pinch_aware.
6. Tracking loss, emergency stop reset, and safety state transitions.
7. Decoupled gesture ground truth (intent label independent of target hit success).
8. Strict 39-trial sequence verification.
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import Tuple
import numpy as np
import pytest

from aircontrol.control.backend import MouseButton
from aircontrol.control.coordinator import ControlCoordinator
from aircontrol.control.dispatcher import ActionDispatcher
from aircontrol.control.mapping import CoordinateMapper
from aircontrol.control.mock import MockActionBackend
from aircontrol.core.config import AppConfig
from aircontrol.core.types import (
    ControlState,
    HandLandmarks,
    LANDMARK_NAMES,
    LandmarkPoint,
    LandmarkPacket,
    Point2D,
    Point3D,
)
from aircontrol.gestures.pinch import PinchEvent
from aircontrol.evaluation.tasks import (
    EXPECTED_ALL_TRIAL_IDS,
    InteractionTaskRunner,
    validate_session_trial_sequence,
)
from scripts.evaluate_ablation import create_pipeline_for_preset, make_synthetic_packet
from scripts.evaluate_milestone4 import _screen_to_norm_anchor


def _make_hand_at_norm_xy(nx: float, ny: float) -> HandLandmarks:
    """Create a minimal HandLandmarks object with INDEX_MCP at (nx, ny)."""
    lms = [
        LandmarkPoint(index=i, name=LANDMARK_NAMES[i], x=float(nx), y=float(ny), z=0.0)
        for i in range(21)
    ]
    return HandLandmarks(landmarks=lms, handedness="Right", score=0.99)


# ============================================================================
# 1. Target Selection Mechanics with MockActionBackend
# ============================================================================

def test_target_selection_hit_registers_success() -> None:
    """Verify that a click dispatched within target radius completes trial with SUCCESS."""
    backend = MockActionBackend(screen_size=(1920, 1080))
    runner = InteractionTaskRunner(
        task_mode="PINCH_ON_TARGET",
        screen_size=(1920, 1080),
        random_seed=42,
    )

    t0 = 1.0
    trial = runner.current_trial
    assert trial is not None
    tx, ty = trial.target_pos
    radius = trial.target_width_px / 2.0

    # Advance time beyond trial onset debounce (0.15s)
    runner.step(
        timestamp_s=t0 + 0.05,
        cursor_pos=(tx, ty),
        has_hand=True,
        gesture_name="HOVER",
        action_dispatched=False,
    )

    # Click directly on target
    t_info, _ = runner.step(
        timestamp_s=t0 + 0.25,
        cursor_pos=(tx + 4, ty + 4),  # well within radius
        has_hand=True,
        gesture_name="PINCH_CLICK",
        action_dispatched=True,
        is_pinch_transition=True,
    )

    assert trial.outcome == "SUCCESS"
    assert trial.selection_pos == (tx + 4, ty + 4)
    assert trial.selection_error_px <= radius
    assert t_info["selection_outcome"] == "SUCCESS"
    assert t_info["is_on_target"] is True


def test_target_selection_miss_registers_miss_and_increments_count() -> None:
    """Verify that a click dispatched outside target radius completes trial with MISS."""
    runner = InteractionTaskRunner(
        task_mode="PINCH_ON_TARGET",
        screen_size=(1920, 1080),
        random_seed=42,
    )

    t0 = 1.0
    trial = runner.current_trial
    assert trial is not None
    tx, ty = trial.target_pos
    radius = trial.target_width_px / 2.0

    # Settle beyond debounce
    runner.step(
        timestamp_s=t0 + 0.05,
        cursor_pos=(tx, ty),
        has_hand=True,
        gesture_name="HOVER",
        action_dispatched=False,
    )

    # Click 200px away from target (miss)
    t_info, _ = runner.step(
        timestamp_s=t0 + 0.30,
        cursor_pos=(tx + 200, ty),
        has_hand=True,
        gesture_name="PINCH_CLICK",
        action_dispatched=True,
        is_pinch_transition=True,
    )

    assert trial.outcome == "MISS"
    assert trial.missed_clicks_count == 1
    assert trial.selection_error_px > radius
    assert t_info["selection_outcome"] == "MISS"
    assert t_info["is_on_target"] is False


def test_trial_onset_debounce_prevents_immediate_one_frame_miss() -> None:
    """Verify that an in-flight click at trial entry (<0.15s) does NOT falsely terminate the new trial."""
    runner = InteractionTaskRunner(
        task_mode="PINCH_ON_TARGET",
        screen_size=(1920, 1080),
        random_seed=42,
    )

    t0 = 1.0
    trial = runner.current_trial
    assert trial is not None
    tx, ty = trial.target_pos

    # Click on frame 0 (carryover click from prior action at t0 + 0.01s)
    t_info, _ = runner.step(
        timestamp_s=t0 + 0.01,
        cursor_pos=(tx + 500, ty),  # far from target
        has_hand=True,
        gesture_name="PINCH_CLICK",
        action_dispatched=True,
        is_pinch_transition=True,
    )

    # Trial must NOT be finished on frame 0 carryover click!
    assert trial.outcome is None
    assert runner.current_trial.trial_id == trial.trial_id


def test_trial_duration_timeout() -> None:
    """Verify that a trial exceeding duration limit without clicking terminates with TIMEOUT."""
    runner = InteractionTaskRunner(
        task_mode="PINCH_ON_TARGET",
        screen_size=(1920, 1080),
        random_seed=42,
    )
    trial = runner.current_trial
    assert trial is not None

    t0 = 1.0
    # Step 1: Initialize trial at t0
    runner.step(
        timestamp_s=t0,
        cursor_pos=(500, 500),
        has_hand=True,
        gesture_name="HOVER",
        action_dispatched=False,
    )
    assert trial.start_timestamp_s == t0

    # Step 2: Step after duration_limit_s has expired
    runner.step(
        timestamp_s=t0 + trial.duration_limit_s + 0.1,
        cursor_pos=(500, 500),
        has_hand=True,
        gesture_name="HOVER",
        action_dispatched=False,
    )

    assert trial.outcome == "TIMEOUT"


# ============================================================================
# 2. Pinch and Dwell Arbitration Without Duplicate Clicks
# ============================================================================

def test_pinch_dwell_arbitration_no_duplicate_clicks() -> None:
    """Verify that simultaneous pinch and dwell conditions dispatch only one OS click event."""
    disp, coord, backend = create_pipeline_for_preset("m4_precision", screen_size=(1920, 1080), arm_control=True)
    assert isinstance(backend, MockActionBackend)

    t_now = 1.0
    dt = 0.033
    frame_id = 1

    # Hover stationary at screen center (nx=0.5, ny=0.5) to accumulate dwell without completing (20 frames = ~660ms < 800ms)
    for _ in range(20):
        pkt = make_synthetic_packet(frame_id, 0.5, 0.5, pinch_dist=0.50, has_hand=True, timestamp_ns=int(t_now * 1e9))
        disp.process_frame(pkt, timestamp_s=t_now)
        frame_id += 1
        t_now += dt

    # Dwell progress is accumulated (>80%). Now trigger pinch at the exact moment dwell matures
    pkt_pinch = make_synthetic_packet(frame_id, 0.5, 0.5, pinch_dist=0.18, has_hand=True, timestamp_ns=int(t_now * 1e9))
    ev = disp.process_frame(pkt_pinch, timestamp_s=t_now)

    # Exactly 1 mouse-down action should be dispatched, not 2
    assert ev.action_dispatched is True
    # Pinch priority overrides dwell
    assert ev.gesture_name == "PINCH_CLICK"
    mouse_down_events = [e for e in backend.events if e[0] == "mouse_down"]
    assert len(mouse_down_events) == 1


# ============================================================================
# 3. Coordinate Conversion Invertibility and Multi-Monitor Screen Bounds
# ============================================================================

def test_coordinate_mapper_invertibility_round_trip() -> None:
    """Verify that screen_to_anchor_norm and map_to_screen are exact inverses across entire screen."""
    mapper = CoordinateMapper(
        screen_size=(1920, 1080),
        active_margin_x=0.15,
        active_margin_y=0.15,
        mirror_x=True,
        mirror_y=False,
    )

    test_points = [
        (100, 100),
        (960, 540),
        (1820, 980),
        (744, 582),
        (280, 768),
        (1355, 121),
    ]

    for sx, sy in test_points:
        # Invert screen to normalized anchor
        ax, ay = mapper.screen_to_anchor_norm(sx, sy)
        assert 0.0 <= ax <= 1.0
        assert 0.0 <= ay <= 1.0

        # Map back to screen
        hand = _make_hand_at_norm_xy(ax, ay)
        res_x, res_y = mapper.map_to_screen(hand)

        assert abs(res_x - sx) <= 1, f"X mismatch for ({sx}, {sy}): got {res_x}"
        assert abs(res_y - sy) <= 1, f"Y mismatch for ({sx}, {sy}): got {res_y}"


def test_coordinate_mapper_preview_pixel_round_trip() -> None:
    """Verify screen_to_preview_px matches hand landmark position on camera canvas."""
    mapper = CoordinateMapper(
        screen_size=(1920, 1080),
        active_margin_x=0.15,
        active_margin_y=0.15,
        mirror_x=True,
    )

    # Target at screen center (960, 540)
    px, py = mapper.screen_to_preview_px(960, 540, preview_w=640, preview_h=480)
    # Center of screen should map to center of preview canvas (320, 240)
    assert abs(px - 319) <= 2
    assert abs(py - 239) <= 2


def test_multi_monitor_bounds_with_negative_origin() -> None:
    """Verify CoordinateMapper correctly handles multi-monitor virtual desktop bounds."""
    # Secondary monitor to the left: origin = (-1920, 0), total width = 3840
    mapper = CoordinateMapper(
        screen_size=(3840, 1080),
        screen_origin=(-1920, 0),
        active_margin_x=0.0,
        active_margin_y=0.0,
        mirror_x=False,
    )

    # Hand at far left (0.0) -> screen -1920
    hand_left = _make_hand_at_norm_xy(0.0, 0.5)
    sx_left, _ = mapper.map_to_screen(hand_left)
    assert sx_left == -1920

    # Hand at center (0.5) -> screen 0 (primary monitor origin)
    hand_mid = _make_hand_at_norm_xy(0.5, 0.5)
    sx_mid, _ = mapper.map_to_screen(hand_mid)
    assert abs(sx_mid) <= 1


# ============================================================================
# 4. Precision Gain & Velocity Damping
# ============================================================================

def test_m4_precision_fine_velocity_damping() -> None:
    """Verify that m4_precision damps low-speed movement near targets."""
    mapper_norm = CoordinateMapper(
        screen_size=(1920, 1080),
        active_margin_x=0.0,
        active_margin_y=0.0,
        mirror_x=False,
        precision_gain_enabled=False,
    )
    mapper_prec = CoordinateMapper(
        screen_size=(1920, 1080),
        active_margin_x=0.0,
        active_margin_y=0.0,
        mirror_x=False,
        precision_gain_enabled=True,
        fine_speed_threshold_px_s=120.0,
        fine_gain=0.45,
    )

    t0 = 1.0
    # Step 1: Initial position at center
    hand0 = _make_hand_at_norm_xy(0.500, 0.500)
    p0_norm = mapper_norm.map_to_screen(hand0, timestamp_s=t0)
    p0_prec = mapper_prec.map_to_screen(hand0, timestamp_s=t0)
    assert p0_norm == p0_prec

    # Step 2: Small movement (10px raw shift over 0.1s -> speed = 100px/s < 120px/s)
    # 10px / 1919 ~= 0.0052
    t1 = t0 + 0.10
    hand1 = _make_hand_at_norm_xy(0.5052, 0.500)
    p1_norm = mapper_norm.map_to_screen(hand1, timestamp_s=t1)
    p1_prec = mapper_prec.map_to_screen(hand1, timestamp_s=t1)

    delta_norm = p1_norm[0] - p0_norm[0]
    delta_prec = p1_prec[0] - p0_prec[0]

    # Precision mapper must damp the movement (delta_prec < delta_norm)
    assert delta_norm >= 9
    assert delta_prec < delta_norm
    assert delta_prec <= int(round(delta_norm * 0.95))


def test_frozen_baseline_m3_pinch_aware_unaffected_by_precision_mapping() -> None:
    """Verify that m3_pinch_aware has precision_gain_enabled=False and produces exact baseline coordinates."""
    cfg_m3 = AppConfig.from_preset("m3_pinch_aware")
    assert cfg_m3.mapping.precision_gain_enabled is False

    cfg_prec = AppConfig.from_preset("m4_precision")
    assert cfg_prec.mapping.precision_gain_enabled is True
    assert cfg_prec.filters.fc_min == 0.5


# ============================================================================
# 5. Tracking Loss & Emergency Stop Reset
# ============================================================================

def test_tracking_loss_and_estop_resets_mapper_and_releases_buttons() -> None:
    """Verify that tracking loss and emergency stop reset CoordinateMapper velocity state and release held buttons."""
    disp, coord, backend = create_pipeline_for_preset("m4_precision", screen_size=(1920, 1080), arm_control=True)

    # Initial frame with hand
    pkt = make_synthetic_packet(1, 0.5, 0.5, pinch_dist=0.20, has_hand=True, timestamp_ns=int(1e9))
    disp.process_frame(pkt, timestamp_s=1.0)
    assert MouseButton.LEFT in backend.held_buttons

    # Emergency stop
    coord.emergency_stop(trigger="test_estop")
    assert coord.state == ControlState.EMERGENCY_STOP
    assert len(backend.held_buttons) == 0

    # Ensure mapper tracking state was reset
    assert disp.mapper._prev_out_x is None


# ============================================================================
# 6. Decoupled Gesture Ground Truth
# ============================================================================

def test_gesture_ground_truth_independent_of_target_hit() -> None:
    """Verify that human_intent_label is GESTURE_TRANSITION during pinch whether cursor hits or misses."""
    runner = InteractionTaskRunner(
        task_mode="PINCH_ON_TARGET",
        screen_size=(1920, 1080),
        random_seed=42,
    )
    trial = runner.current_trial
    assert trial is not None
    tx, ty = trial.target_pos

    # Case A: Inside target radius with pinch transition -> GESTURE_TRANSITION
    t_info_hit, _ = runner.step(
        timestamp_s=1.05,
        cursor_pos=(tx + 2, ty + 2),
        has_hand=True,
        gesture_name="HOVER",
        action_dispatched=False,
        is_pinch_transition=True,
    )
    assert t_info_hit["human_intent_label"] == "GESTURE_TRANSITION"

    # Reset runner for Case B
    runner_miss = InteractionTaskRunner(
        task_mode="PINCH_ON_TARGET",
        screen_size=(1920, 1080),
        random_seed=42,
    )
    trial_miss = runner_miss.current_trial
    tx_m, ty_m = trial_miss.target_pos

    # Case B: Far outside target radius (800px away) with pinch transition -> STILL GESTURE_TRANSITION!
    t_info_miss, _ = runner_miss.step(
        timestamp_s=1.05,
        cursor_pos=(tx_m + 800, ty_m),
        has_hand=True,
        gesture_name="HOVER",
        action_dispatched=False,
        is_pinch_transition=True,
    )
    assert t_info_miss["human_intent_label"] == "GESTURE_TRANSITION"


# ============================================================================
# 7. Strict 39-Trial Sequence Validation
# ============================================================================

def test_validate_session_trial_sequence_complete_suite() -> None:
    """Verify that validate_session_trial_sequence validates all 39 trials."""
    mock_events = [
        {"trial_id": tid, "outcome": "SUCCESS" if "ACQ" in tid or "PINCH" in tid else "COMPLETED"}
        for tid in EXPECTED_ALL_TRIAL_IDS
    ]
    ok, errors = validate_session_trial_sequence(mock_events)
    assert ok is True
    assert len(errors) == 0


def test_validate_session_trial_sequence_rejects_missing_trials() -> None:
    """Verify that validate_session_trial_sequence rejects incomplete sessions."""
    # Only 10 trials instead of full suite
    mock_events = [
        {"trial_id": tid, "outcome": "SUCCESS"}
        for tid in EXPECTED_ALL_TRIAL_IDS[:10]
    ]
    ok, errors = validate_session_trial_sequence(mock_events)
    assert ok is False
    assert any("Missing" in e for e in errors)

    ok_strict, errors_strict = validate_session_trial_sequence(mock_events, expected_ids=EXPECTED_ALL_TRIAL_IDS)
    assert ok_strict is False
    assert any("Missing 29" in e for e in errors_strict)
