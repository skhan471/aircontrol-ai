"""Milestone 4.4: Tests for pinch-onset coordinate locking, stationary jitter audit, and pointing recovery."""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any, Dict, List
import numpy as np
import pytest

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
    Point3D,
)
from aircontrol.evaluation.tasks import (
    InteractionTaskRunner,
    calculate_stationary_jitter_audit,
)
from aircontrol.gestures.dwell import DwellDetector
from aircontrol.gestures.pinch import PinchDetector, PinchEvent
from aircontrol.recording.replay import DeterministicReplayer
from scripts.evaluate_ablation import create_pipeline_for_preset, make_synthetic_packet


def _make_hand_at_norm_xy(
    nx: float,
    ny: float,
    pinch_dist: float = 0.50,
) -> HandLandmarks:
    """Create a HandLandmarks object with INDEX_MCP at (nx, ny) and specified pinch distance."""
    lms = [
        LandmarkPoint(index=i, name=LANDMARK_NAMES[i], x=float(nx), y=float(ny), z=0.0)
        for i in range(21)
    ]
    # Set thumb tip (4) and index tip (8) separation to control pinch distance
    lms[4] = LandmarkPoint(index=4, name="THUMB_TIP", x=float(nx - pinch_dist * 0.1), y=float(ny), z=0.0)
    lms[8] = LandmarkPoint(index=8, name="INDEX_TIP", x=float(nx + pinch_dist * 0.1), y=float(ny), z=0.0)
    lms[0] = LandmarkPoint(index=0, name="WRIST", x=float(nx), y=float(ny + 0.2), z=0.0)
    lms[9] = LandmarkPoint(index=9, name="MIDDLE_MCP", x=float(nx), y=float(ny), z=0.0)

    world_lms = [
        Point3D(x=float(p.x * 0.2), y=float(p.y * 0.2), z=0.0)
        for p in lms
    ]
    world_lms[0] = Point3D(x=0.0, y=0.04, z=0.0)
    world_lms[9] = Point3D(x=0.0, y=0.0, z=0.0)
    world_lms[4] = Point3D(x=-float(pinch_dist * 0.02), y=0.0, z=0.0)
    world_lms[8] = Point3D(x=float(pinch_dist * 0.02), y=0.0, z=0.0)

    return HandLandmarks(
        landmarks=lms,
        world_landmarks=world_lms,
        handedness="Right",
        score=0.99,
    )


# ============================================================================
# 1. Pinch-Onset Coordinate Capture Tests
# ============================================================================

def test_pinch_onset_coordinate_capture() -> None:
    """Verify that on PINCH_DOWN, m4_pinch_lock captures the pre-pinch coordinate, not the deflected position."""
    disp, coord, backend = create_pipeline_for_preset("m4_pinch_lock", screen_size=(1920, 1080), arm_control=True)
    assert isinstance(backend, MockActionBackend)
    assert disp.pinch_lock_enabled is True

    # 1. Hover steadily at center (0.50, 0.50) for 10 frames with open hand (pinch_dist = 0.45)
    t_now = 1.0
    dt = 0.033
    fid = 1

    pre_pinch_positions = []
    for _ in range(10):
        pkt = make_synthetic_packet(fid, 0.50, 0.50, pinch_dist=0.45, has_hand=True, timestamp_ns=int(t_now * 1e9))
        ev = disp.process_frame(pkt, timestamp_s=t_now)
        pre_pinch_positions.append(ev.cursor_pos)
        fid += 1
        t_now += dt

    stable_pre_pos = pre_pinch_positions[-1]

    # 2. Simulate finger curl: hand drifts right/down by ~40 px
    # Frame 11: closing transition (pinch_dist = 0.28 -> norm_dist = 0.373 >= 0.35, pre-pinch hover frame)
    pkt_curl1 = make_synthetic_packet(fid, 0.515, 0.512, pinch_dist=0.28, has_hand=True, timestamp_ns=int(t_now * 1e9))
    disp.process_frame(pkt_curl1, timestamp_s=t_now)
    fid += 1
    t_now += dt

    # Frame 12: PINCH_DOWN triggers (pinch_dist = 0.15 -> norm_dist = 0.20 <= 0.28)
    pkt_down = make_synthetic_packet(fid, 0.535, 0.528, pinch_dist=0.15, has_hand=True, timestamp_ns=int(t_now * 1e9))
    ev_down = disp.process_frame(pkt_down, timestamp_s=t_now)

    # In m4_pinch_lock, cursor_pos on PINCH_DOWN must be locked to pre-pinch coordinate!
    assert ev_down.pinch_event == PinchEvent.PINCH_DOWN
    assert ev_down.gesture_name == "PINCH_CLICK"
    assert ev_down.action_dispatched is True

    disp_pos = ev_down.cursor_pos
    deflected_smooth = ev_down.filtered_screen_pos

    dist_to_pre = math.hypot(disp_pos[0] - stable_pre_pos[0], disp_pos[1] - stable_pre_pos[1])
    dist_to_deflected = math.hypot(disp_pos[0] - deflected_smooth[0], disp_pos[1] - deflected_smooth[1])

    assert dist_to_pre < 10.0, f"Locked pos {disp_pos} should match pre-pinch pos {stable_pre_pos}"
    assert dist_to_deflected > 15.0, f"Locked pos {disp_pos} must NOT be the deflected pos {deflected_smooth}"

    # Verify OS action backend received mouse_down at locked coordinate
    mouse_down_events = [e for e in backend.events if e[0] == "mouse_down"]
    assert len(mouse_down_events) == 1
    cursor_move_events = [e for e in backend.events if e[0] == "move"]
    last_move = cursor_move_events[-1]
    assert last_move[1] == disp_pos[0] and last_move[2] == disp_pos[1]


# ============================================================================
# 2. Selection-Coordinate Stability and Dragging Semantics
# ============================================================================

def test_selection_coordinate_stability_and_drag_breakout() -> None:
    """Verify coordinate lock remains stable during small twitches but releases into drag upon deliberate motion."""
    disp, coord, backend = create_pipeline_for_preset("m4_pinch_lock", screen_size=(1920, 1080), arm_control=True)

    t_now = 1.0
    dt = 0.033
    fid = 1

    # Hover at (0.50, 0.50)
    for _ in range(8):
        pkt = make_synthetic_packet(fid, 0.50, 0.50, pinch_dist=0.45, has_hand=True, timestamp_ns=int(t_now * 1e9))
        disp.process_frame(pkt, timestamp_s=t_now)
        fid += 1
        t_now += dt

    # Trigger PINCH_DOWN (pinch_dist = 0.15 -> norm_dist = 0.20 <= 0.28)
    pkt_down = make_synthetic_packet(fid, 0.50, 0.50, pinch_dist=0.15, has_hand=True, timestamp_ns=int(t_now * 1e9))
    ev_down = disp.process_frame(pkt_down, timestamp_s=t_now)
    assert ev_down.pinch_event == PinchEvent.PINCH_DOWN
    locked_pos = ev_down.cursor_pos
    fid += 1
    t_now += dt

    # Hold pinch with small micro-tremor (within 15px deadzone, elapsed < 0.25s)
    for _ in range(4):
        pkt_hold = make_synthetic_packet(fid, 0.504, 0.503, pinch_dist=0.15, has_hand=True, timestamp_ns=int(t_now * 1e9))
        ev_hold = disp.process_frame(pkt_hold, timestamp_s=t_now)
        assert ev_hold.pinch_event == PinchEvent.PINCH_HOLD
        assert ev_hold.gesture_name == "PINCH_LATCH"
        assert ev_hold.cursor_pos == locked_pos  # Strictly locked!
        fid += 1
        t_now += dt

    # Now make a large deliberate movement: move anchor to (0.65, 0.65) (> 100px away)
    pkt_drag = make_synthetic_packet(fid, 0.65, 0.65, pinch_dist=0.15, has_hand=True, timestamp_ns=int(t_now * 1e9))
    ev_drag = disp.process_frame(pkt_drag, timestamp_s=t_now)

    # Lock must break out into deliberate drag!
    assert ev_drag.gesture_name == "PINCH_DRAG"
    assert ev_drag.cursor_pos != locked_pos
    assert abs(ev_drag.cursor_pos[0] - locked_pos[0]) > 30


# ============================================================================
# 3. Target Hit Recovery with InteractionTaskRunner
# ============================================================================

def test_target_hit_recovery_with_pinch_lock() -> None:
    """Verify that pinch-onset coordinate locking recovers target hits that finger curl would otherwise fail."""
    runner = InteractionTaskRunner(task_mode="PINCH_ON_TARGET", screen_size=(1920, 1080), random_seed=42)
    trial = runner.current_trial
    assert trial is not None
    tx, ty = trial.target_pos
    radius = trial.target_width_px / 2.0  # 32.0 px

    disp, coord, backend = create_pipeline_for_preset("m4_pinch_lock", screen_size=(1920, 1080), arm_control=True)

    t_now = 1.0
    dt = 0.033
    fid = 1

    inv_norm_x, inv_norm_y = disp.mapper.screen_to_anchor_norm(tx, ty)

    # Hover inside target center (offset +0.02 aligns synthetic Index MCP with mapper anchor)
    hover_norm_x = inv_norm_x + 0.020
    for _ in range(8):
        pkt = make_synthetic_packet(fid, hover_norm_x, inv_norm_y, pinch_dist=0.45, has_hand=True, timestamp_ns=int(t_now * 1e9))
        ev = disp.process_frame(pkt, timestamp_s=t_now)
        runner.step(
            timestamp_s=t_now,
            cursor_pos=ev.cursor_pos,
            has_hand=True,
            gesture_name=ev.gesture_name,
            action_dispatched=ev.action_dispatched,
            is_pinch_transition=False,
        )
        fid += 1
        t_now += dt

    # Simulate finger curl: anchor shifts right by +0.025 (~60px deflection > 32px radius)
    curled_norm_x = hover_norm_x + 0.025
    pkt_down = make_synthetic_packet(fid, curled_norm_x, inv_norm_y, pinch_dist=0.15, has_hand=True, timestamp_ns=int(t_now * 1e9))
    ev_down = disp.process_frame(pkt_down, timestamp_s=t_now)

    assert ev_down.pinch_event == PinchEvent.PINCH_DOWN
    assert ev_down.action_dispatched is True

    # Step task runner with the locked coordinate
    t_info, _ = runner.step(
        timestamp_s=t_now,
        cursor_pos=ev_down.cursor_pos,
        has_hand=True,
        gesture_name=ev_down.gesture_name,
        action_dispatched=ev_down.action_dispatched,
        is_pinch_transition=True,
    )

    assert t_info is not None
    assert t_info["selection_attempted"] is True
    assert t_info["selection_outcome"] == "SUCCESS", (
        f"Pinch lock should have scored SUCCESS, but got {t_info['selection_outcome']} "
        f"(dist={t_info['dist_to_target_px']}px, radius={radius}px)"
    )


def test_genuine_miss_still_registers_as_miss() -> None:
    """Verify that a click far outside target bounds still correctly registers as MISS."""
    runner = InteractionTaskRunner(task_mode="PINCH_ON_TARGET", screen_size=(1920, 1080), random_seed=42)
    trial = runner.current_trial
    assert trial is not None
    tx, ty = trial.target_pos

    disp, coord, backend = create_pipeline_for_preset("m4_pinch_lock", screen_size=(1920, 1080), arm_control=True)

    t_now = 1.0
    dt = 0.033
    fid = 1

    # Hover far from target (offset by 250px)
    inv_norm_x, inv_norm_y = disp.mapper.screen_to_anchor_norm(tx + 250, ty + 250)
    for _ in range(8):
        pkt = make_synthetic_packet(fid, inv_norm_x, inv_norm_y, pinch_dist=0.45, has_hand=True, timestamp_ns=int(t_now * 1e9))
        ev = disp.process_frame(pkt, timestamp_s=t_now)
        runner.step(t_now, ev.cursor_pos, True, ev.gesture_name, ev.action_dispatched, False)
        fid += 1
        t_now += dt

    pkt_down = make_synthetic_packet(fid, inv_norm_x, inv_norm_y, pinch_dist=0.15, has_hand=True, timestamp_ns=int(t_now * 1e9))
    ev_down = disp.process_frame(pkt_down, timestamp_s=t_now)
    assert ev_down.pinch_event == PinchEvent.PINCH_DOWN

    t_info, _ = runner.step(t_now, ev_down.cursor_pos, True, ev_down.gesture_name, ev_down.action_dispatched, True)

    assert t_info is not None
    assert t_info["selection_attempted"] is True
    assert t_info["selection_outcome"] == "MISS"


# ============================================================================
# 4. Dwell and Pinch Arbitration with Coordinate Locking
# ============================================================================

def test_dwell_and_pinch_arbitration_with_lock() -> None:
    """Verify pinch priority over dwell click when dwell detector is attached to m4_pinch_lock."""
    cfg = AppConfig.from_preset("m4_pinch_lock")
    cfg.dwell.enabled = True
    backend = MockActionBackend(screen_size=(1920, 1080))
    coord = ControlCoordinator(backend=backend, initial_state=ControlState.ACTIVE_CONTROL)
    mapper = CoordinateMapper(screen_size=(1920, 1080), precision_gain_enabled=True)
    pinch = PinchDetector()
    dwell = DwellDetector(config=cfg.dwell)

    disp = ActionDispatcher(
        backend=backend,
        coordinator=coord,
        mapper=mapper,
        pinch_detector=pinch,
        dwell_detector=dwell,
        pinch_lock_enabled=True,
    )

    t_now = 1.0
    dt = 0.033
    fid = 1

    # Accumulate dwell progress (> 80%)
    for _ in range(20):
        pkt = make_synthetic_packet(fid, 0.50, 0.50, pinch_dist=0.50, has_hand=True, timestamp_ns=int(t_now * 1e9))
        disp.process_frame(pkt, timestamp_s=t_now)
        fid += 1
        t_now += dt

    # Trigger PINCH_DOWN at the exact moment dwell matures
    pkt_pinch = make_synthetic_packet(fid, 0.51, 0.51, pinch_dist=0.15, has_hand=True, timestamp_ns=int(t_now * 1e9))
    ev = disp.process_frame(pkt_pinch, timestamp_s=t_now)

    # Pinch must override dwell: exactly 1 click action, no duplicates
    assert ev.gesture_name == "PINCH_CLICK"
    assert ev.action_dispatched is True
    mouse_downs = [e for e in backend.events if e[0] == "mouse_down"]
    assert len(mouse_downs) == 1


# ============================================================================
# 5. Tracking Loss and Emergency Stop Reset
# ============================================================================

def test_tracking_loss_and_emergency_stop_releases_lock() -> None:
    """Verify that coordinate lock and mouse buttons are immediately released on tracking loss or E-stop."""
    disp, coord, backend = create_pipeline_for_preset("m4_pinch_lock", screen_size=(1920, 1080), arm_control=True)

    t_now = 1.0
    dt = 0.033
    fid = 1

    # Hover and trigger PINCH_DOWN
    pkt1 = make_synthetic_packet(fid, 0.50, 0.50, pinch_dist=0.45, has_hand=True, timestamp_ns=int(t_now * 1e9))
    disp.process_frame(pkt1, timestamp_s=t_now)
    fid += 1
    t_now += dt

    pkt_down = make_synthetic_packet(fid, 0.50, 0.50, pinch_dist=0.15, has_hand=True, timestamp_ns=int(t_now * 1e9))
    disp.process_frame(pkt_down, timestamp_s=t_now)
    assert disp._pinch_lock_active is True
    assert disp._pinch_locked_pos is not None
    fid += 1
    t_now += dt

    # Tracking lost: frame 1 starts loss timer
    pkt_loss1 = make_synthetic_packet(fid, 0.50, 0.50, has_hand=False, timestamp_ns=int(t_now * 1e9))
    disp.process_frame(pkt_loss1, timestamp_s=t_now)
    # Frame 2 at t_now + 0.25s exceeds 150ms grace -> control suspended
    t_now += 0.25
    fid += 1
    pkt_loss2 = make_synthetic_packet(fid, 0.50, 0.50, has_hand=False, timestamp_ns=int(t_now * 1e9))
    disp.process_frame(pkt_loss2, timestamp_s=t_now)

    # Lock must be released
    assert disp._pinch_lock_active is False
    assert disp._pinch_locked_pos is None
    assert len(disp._pos_history) == 0

    # Button must be released (either via explicit mouse_up or safety release_all)
    releases = [e for e in backend.events if e[0] in ("mouse_up", "release_all")]
    assert len(releases) >= 1

    # Now re-arm and test Emergency Stop
    coord.update_tracking(has_hand=True, is_pinch_open=True, timestamp_s=t_now)
    coord._set_state(ControlState.ACTIVE_CONTROL, trigger="test_rearm", reason="test")

    pkt_down2 = make_synthetic_packet(fid + 1, 0.50, 0.50, pinch_dist=0.15, has_hand=True, timestamp_ns=int((t_now + 0.1) * 1e9))
    disp.process_frame(pkt_down2, timestamp_s=t_now + 0.1)
    assert disp._pinch_lock_active is True

    coord.emergency_stop()
    assert coord.state == ControlState.EMERGENCY_STOP
    assert disp._pinch_lock_active is False
    assert disp._pinch_locked_pos is None
    all_releases = [e for e in backend.events if e[0] in ("mouse_up", "release_all")]
    assert len(all_releases) >= 2


# ============================================================================
# 6. Stale Lock Prevention
# ============================================================================

def test_stale_lock_prevention_after_pinch_up() -> None:
    """Verify that lock is cleared upon PINCH_UP and subsequent movement uses fresh coordinates."""
    disp, coord, backend = create_pipeline_for_preset("m4_pinch_lock", screen_size=(1920, 1080), arm_control=True)

    t_now = 1.0
    dt = 0.033
    fid = 1

    # Pinch down at center (pinch_dist = 0.15)
    pkt1 = make_synthetic_packet(fid, 0.50, 0.50, pinch_dist=0.45, has_hand=True, timestamp_ns=int(t_now * 1e9))
    disp.process_frame(pkt1, timestamp_s=t_now)
    fid += 1
    t_now += dt

    pkt_down = make_synthetic_packet(fid, 0.50, 0.50, pinch_dist=0.15, has_hand=True, timestamp_ns=int(t_now * 1e9))
    ev_down = disp.process_frame(pkt_down, timestamp_s=t_now)
    assert ev_down.pinch_event == PinchEvent.PINCH_DOWN
    locked_pos = ev_down.cursor_pos
    fid += 1
    t_now += dt

    # Release pinch (PINCH_UP with pinch_dist = 0.50)
    pkt_up = make_synthetic_packet(fid, 0.50, 0.50, pinch_dist=0.50, has_hand=True, timestamp_ns=int(t_now * 1e9))
    ev_up = disp.process_frame(pkt_up, timestamp_s=t_now)
    assert ev_up.pinch_event == PinchEvent.PINCH_UP
    assert disp._pinch_lock_active is False
    assert disp._pinch_locked_pos is None
    fid += 1
    t_now += dt

    # Move hand to top-left corner (0.20, 0.20)
    pkt_move = make_synthetic_packet(fid, 0.20, 0.20, pinch_dist=0.50, has_hand=True, timestamp_ns=int(t_now * 1e9))
    ev_move = disp.process_frame(pkt_move, timestamp_s=t_now)

    # Must NOT use locked_pos
    assert ev_move.cursor_pos != locked_pos
    assert abs(ev_move.cursor_pos[0] - locked_pos[0]) > 200


# ============================================================================
# 7. Trial Boundary Handling
# ============================================================================

def test_trial_boundary_handling_and_debounce() -> None:
    """Verify that InteractionTaskRunner enforces trial onset debounce to prevent carryover click errors."""
    runner = InteractionTaskRunner(task_mode="PINCH_ON_TARGET", screen_size=(1920, 1080), random_seed=42)
    trial1 = runner.current_trial
    assert trial1 is not None

    t0 = 1.0
    # Step at frame 0 with action_dispatched = True (e.g. from previous trial release)
    t_info, _ = runner.step(
        timestamp_s=t0,
        cursor_pos=(100, 100),
        has_hand=True,
        gesture_name="PINCH_CLICK",
        action_dispatched=True,
        is_pinch_transition=True,
    )
    # Debounce must prevent immediate MISS on frame 0
    assert runner.current_trial == trial1
    assert trial1.outcome is None


# ============================================================================
# 8. Multi-Monitor Coordinates and Invertibility
# ============================================================================

def test_multi_monitor_and_dpi_with_pinch_lock() -> None:
    """Verify mapper invertibility and pinch lock positioning in multi-monitor virtual screen setup."""
    mapper = CoordinateMapper(
        screen_size=(3840, 1080),
        screen_origin=(-1920, 0),
        precision_gain_enabled=True,
    )
    hand = _make_hand_at_norm_xy(0.50, 0.50)
    sx, sy = mapper.map_to_screen(hand, timestamp_s=1.0)
    assert -1920 <= sx <= 1920

    nx, ny = mapper.screen_to_anchor_norm(sx, sy)
    assert abs(nx - 0.50) < 0.05
    assert abs(ny - 0.50) < 0.05


# ============================================================================
# 9. Frozen Baseline Replay Preservation
# ============================================================================

@pytest.mark.skipif(
    not Path("logs/session_20261019_185033.jsonl").is_file(),
    reason="Git-ignored local M3 physical baseline log not present in clean checkout",
)
def test_frozen_baseline_replay_preserved() -> None:
    """Verify that m3_pinch_aware replay determinism is 100.0% preserved."""
    replayer = DeterministicReplayer(preset="m3_pinch_aware")
    res = replayer.replay_session(Path("logs/session_20261019_185033.jsonl"))
    assert res.cursor_match_rate == 1.0
    assert res.gesture_match_rate == 1.0
    assert res.is_deterministic is True


# ============================================================================
# 10. Stationary Jitter Audit Calculation
# ============================================================================

def test_stationary_jitter_audit_calculation() -> None:
    """Verify calculate_stationary_jitter_audit correctly separates approach, tracking drops, and steady jitter."""
    frames: List[Dict[str, Any]] = []

    # Phase 1: 0.0s to 2.0s: Approach movement from (1500, 800) to (960, 540)
    for i in range(20):
        t_s = i * 0.1
        frac = i / 20.0
        x = int(1500 - frac * (1500 - 960))
        y = int(800 - frac * (800 - 540))
        frames.append({
            "has_tracking": True,
            "cursor_screen": [x, y],
            "raw_screen": [x + 2, y + 2],
            "filtered_screen": [x, y],
            "task_info": {"elapsed_s": t_s, "trial_id": "HOLD_STILL_01"},
        })

    # Phase 2: 2.1s to 7.0s: Steady holding at (960, 540) with +/- 1.5px noise
    rng = np.random.default_rng(42)
    for i in range(50):
        t_s = 2.1 + i * 0.1
        dx = float(rng.normal(0, 1.5))
        dy = float(rng.normal(0, 1.5))
        x = int(round(960 + dx))
        y = int(round(540 + dy))
        frames.append({
            "has_tracking": True,
            "cursor_screen": [x, y],
            "raw_screen": [x + 1, y + 1],
            "filtered_screen": [x, y],
            "task_info": {"elapsed_s": t_s, "trial_id": "HOLD_STILL_01"},
        })

    # Phase 3: 7.1s to 8.0s: Tracking dropout
    for i in range(10):
        t_s = 7.1 + i * 0.1
        frames.append({
            "has_tracking": False,
            "cursor_screen": [0, 0],
            "raw_screen": [0, 0],
            "filtered_screen": [0, 0],
            "task_info": {"elapsed_s": t_s, "trial_id": "HOLD_STILL_01"},
        })

    # Phase 4: 8.1s to 10.0s: Reacquired at slightly different position (970, 550) with +/- 1.5px noise
    for i in range(20):
        t_s = 8.1 + i * 0.1
        dx = float(rng.normal(0, 1.5))
        dy = float(rng.normal(0, 1.5))
        x = int(round(970 + dx))
        y = int(round(550 + dy))
        frames.append({
            "has_tracking": True,
            "cursor_screen": [x, y],
            "raw_screen": [x + 1, y + 1],
            "filtered_screen": [x, y],
            "task_info": {"elapsed_s": t_s, "trial_id": "HOLD_STILL_01"},
        })

    res = calculate_stationary_jitter_audit(frames, settling_time_s=2.0)

    # Historical RMS included the 600px approach and the tracking jump, yielding high RMS
    assert res.historical_rms_px > 50.0

    # Corrected filtered RMS within contiguous steady segments must be around ~2px!
    assert res.filtered_rms_px < 5.0, f"Corrected RMS should isolate steady segments (~2px), got {res.filtered_rms_px}px"
    assert res.valid_sample_count == 70  # 50 frames in Phase 2 + 20 frames in Phase 4
    assert res.contiguous_segments_count == 2
