"""Regression and unit tests for Stage C reliability fixes (Milestone 4.4.3.4).

Verifies:
1. Velocity-gated click suppression in ActionDispatcher (speed >= 700 px/s suppresses click).
2. Inter-trial departure guard allows target selection on departure or target arrival.
3. Pinch lock lookback extension in m4_calibrated preset (pinch_lock_history_s = 0.35s).
4. Stage C Run 2 Target 7 recovery (ballistic flick suppressed, on-target click at fid 422 succeeds).
5. Frozen M3 baseline bit-identical determinism preservation on session_20261019_185033.jsonl.
"""

import json
import math
from pathlib import Path
from typing import List, Tuple

import pytest

from aircontrol.control.backend import MouseButton
from aircontrol.control.coordinator import ControlCoordinator, ControlState
from aircontrol.control.dispatcher import ActionDispatcher
from aircontrol.control.filter import OneEuroFilter2D
from aircontrol.control.mapping import CoordinateMapper
from aircontrol.control.mock import MockActionBackend
from aircontrol.core.config import AppConfig
from aircontrol.evaluation.tasks import InteractionTaskRunner
from aircontrol.gestures.pinch import PinchDetector, PinchEvent
from aircontrol.recording.replay import DeterministicReplayer
from scripts.evaluate_ablation import make_synthetic_packet


def test_velocity_gated_click_suppression():
    """Verify that pinch down during fast movement (>= 700 px/s) does not dispatch click or report PINCH_CLICK."""
    backend = MockActionBackend(screen_size=(1920, 1080))
    coordinator = ControlCoordinator(backend=backend, initial_state=ControlState.ACTIVE_CONTROL)
    mapper = CoordinateMapper(screen_size=(1920, 1080))
    filt = OneEuroFilter2D(fc_min=0.5, beta=0.007, d_cutoff=1.0)
    pinch = PinchDetector(press_threshold=0.32, release_threshold=0.40)

    dispatcher = ActionDispatcher(
        backend=backend,
        coordinator=coordinator,
        mapper=mapper,
        pinch_detector=pinch,
        filter=filt,
        pre_pinch_stabilization_max_speed_px_s=700.0,
    )

    # Frame 0: initialize stationary
    p0 = make_synthetic_packet(0, anchor_x=0.2, anchor_y=0.5, pinch_dist=0.50)
    dispatcher.process_frame(p0, timestamp_s=0.0)

    # Frame 1: fast movement (delta x = 0.4 in 0.033s = ~23,000 px/s) with pinch down
    p1 = make_synthetic_packet(1, anchor_x=0.6, anchor_y=0.5, pinch_dist=0.20)
    ae1 = dispatcher.process_frame(p1, timestamp_s=0.033)

    # Click must be suppressed due to high speed
    assert ae1.gesture_name == "HOVER"
    assert not dispatcher._pinch_down_active
    assert not any(event[0] == "mouse_down" for event in backend.events)

    # Settle at new location for 0.6 seconds so speed drops to rest (< 100 px/s)
    for i in range(2, 20):
        p = make_synthetic_packet(i, anchor_x=0.6, anchor_y=0.5, pinch_dist=0.50)
        dispatcher.process_frame(p, timestamp_s=i * 0.033)

    # Now stationary pinch down (< 700 px/s)
    p_click = make_synthetic_packet(20, anchor_x=0.6, anchor_y=0.5, pinch_dist=0.20)
    ae_click = dispatcher.process_frame(p_click, timestamp_s=20 * 0.033)
    assert ae_click.gesture_name == "PINCH_CLICK"
    assert dispatcher._pinch_down_active
    assert any(event[0] == "mouse_down" for event in backend.events)


def test_inter_trial_departure_guard_at_target():
    """Verify that a cross-screen trial arms when cursor arrives on target or departs start."""
    runner = InteractionTaskRunner(task_mode="TARGET_ACQUISITION", validation_stage="STAGE_C")

    # Complete Trial 0 (Center target, movement_distance = 0)
    runner.step(1.0, (960, 540), True, "HOVER", False, False, True)
    runner.step(1.2, (960, 540), True, "PINCH_CLICK", True, True, False)
    assert runner.trials[0].outcome == "SUCCESS"

    # Trial 1 is now active (Center to Top-Left, movement_distance ~750 px)
    t2 = runner.current_trial
    assert t2 is not None
    assert t2.trial_index == 2
    sx, sy = t2.start_pos
    tx, ty = t2.target_pos

    # 1. Cursor stays within departure boundary of start (< 64 px)
    runner.step(1.25, (sx + 5, sy + 5), True, "HOVER", False, False, True)
    assert runner._has_departed_start is False
    assert runner._trial_armed is False

    # 2. Cursor moves away from start (> 64 px) and settles open-hand (>= 0.15s)
    runner.step(1.35, (sx - 70, sy), True, "HOVER", False, False, True)
    assert runner._has_departed_start is True
    runner.step(1.55, (sx - 150, sy), True, "HOVER", False, False, True)
    assert runner._trial_armed is True

    # 3. Cursor reaches target and clicks -> SUCCESS
    t_info, _ = runner.step(1.70, (tx, ty), True, "PINCH_CLICK", True, True, False)
    assert t_info["selection_outcome"] == "SUCCESS"
    assert t2.outcome == "SUCCESS"


def test_pinch_lock_history_window_in_calibrated_preset():
    """Verify that m4_calibrated preset configures extended lookback history for small target acquisition."""
    config = AppConfig.from_preset("m4_calibrated")
    assert config.gesture.pinch_lock_enabled is True
    assert config.gesture.pinch_lock_history_s == 0.35
    assert config.gesture.pinch_lock_radius_px == 30.0
    assert config.gesture.pinch_lock_timeout_s == 0.45


def test_frozen_m3_baseline_replay_bit_identical():
    """Verify bit-identical deterministic replay for frozen M3 baseline on physical recording."""
    session_path = Path("logs/session_20261019_185033.jsonl")
    if not session_path.is_file():
        pytest.skip(f"M3 physical session log {session_path} not found")

    replayer = DeterministicReplayer(preset="m3_pinch_aware")
    result = replayer.replay_session(session_path)

    assert result.is_deterministic, f"M3 replay failed determinism: {result.divergence_reasons}"
    assert result.cursor_match_rate == 1.0, f"Cursor match rate: {result.cursor_match_rate}"
    assert result.gesture_match_rate == 1.0, f"Gesture match rate: {result.gesture_match_rate}"


def test_stage_c_run2_trial7_recovery():
    """Verify that in Stage C Run 2, Target 7's ballistic in-flight flick is suppressed and the on-target click at fid 422 succeeds."""
    session_path = Path("logs/session_fullscreen_stageC_run1_01.jsonl")
    if not session_path.is_file():
        pytest.skip(f"Session log {session_path} not found")

    with open(session_path, "r", encoding="utf-8") as f:
        records = [json.loads(line) for line in f if line.strip()]

    frame_records = [r for r in records if "timestamps" in r]
    t7_frames = [r for r in frame_records if 400 <= r.get("frame_id", 0) <= 425]

    from aircontrol.evaluation.calibration import apply_calibration_to_mapper
    from scripts.evaluate_ablation import create_pipeline_for_preset
    from tests.test_stageB_reliability_fixes import _reconstruct_packet

    disp, coord, backend = create_pipeline_for_preset("m4_calibrated", screen_size=(1920, 1080), arm_control=True)
    calib_path = Path("configs/reachability_calibration_run3.json")
    if calib_path.is_file():
        calib_dict = json.loads(calib_path.read_text(encoding="utf-8"))
        apply_calibration_to_mapper(disp.mapper, calib_dict, allow_partial=True)

    clicks = []
    for r in t7_frames:
        fid = r["frame_id"]
        t = r["timestamps"]["infer_end_ns"] / 1e9
        pkt = _reconstruct_packet(r)
        ae = disp.process_frame(pkt, timestamp_s=t)
        if ae.gesture_name == "PINCH_CLICK":
            clicks.append((fid, ae.cursor_pos, ae.filter_speed))

    # Fid 410 was ballistic flick (speed > 1000 px/s): must NOT be in clicks
    assert not any(c[0] == 410 for c in clicks), "Fid 410 ballistic flick was not suppressed!"

    # Fid 422 was deliberate on-target click: must be present in clicks
    assert any(c[0] == 422 for c in clicks), "Fid 422 on-target click was not dispatched!"
    fid422_click = next(c for c in clicks if c[0] == 422)
    target_pos = (960, 880)
    target_radius = 32.0
    err = math.hypot(fid422_click[1][0] - target_pos[0], fid422_click[1][1] - target_pos[1])
    assert err <= target_radius, f"Click error {err:.2f}px exceeds target radius {target_radius}px"
