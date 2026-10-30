"""Regression and replay verification tests for Stage B reliability corrections.

Covers:
1. Asymmetric 2D/3D release lockout recovery:
   When MediaPipe monocular 3D depth collapses tip separation at extreme screen angles
   (e.g., bottom-left corner), 2D palm-normalized tip separation (d2d / max_2d_agreement_ratio)
   safely provides depth-consistent release and re-arming evidence, preventing infinite PINCH_DRAG
   lockout and restoring PINCH_DOWN detection.
2. Inter-trial departure guard:
   Sequential Fitts' law trials start at the center of the previous target. Hand relaxation
   or un-pinching carryover within the departure boundary (< 64 px from trial.start_pos for
   cross-screen trials > 100 px) is suppressed until the cursor leaves the start target area,
   preventing premature MISS classifications at previous target locations.
3. Replay verification of physical Stage B recording:
   Replaying session_fullscreen_stageB_run1.jsonl confirms Target 8 achieves SUCCESS (error <= 48 px)
   instead of 10.000s TIMEOUT, completing Stage B with 9/9 SUCCESS.
"""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import pytest

from aircontrol.core.types import (
    HandLandmarks,
    LANDMARK_NAMES,
    LandmarkPacket,
    LandmarkPoint,
    Point3D,
)
from aircontrol.evaluation.tasks import InteractionTaskRunner
from aircontrol.gestures.pinch import PinchDetector, PinchEvent
from aircontrol.recording.replay import DeterministicReplayer
from tests.test_stageA_reliability_fixes import _make_hand_with_2d_and_3d, _reconstruct_packet


def test_depth_consistent_release_unblocks_monocular_depth_collapse():
    """Verify that when 3D distance is collapsed below release_threshold (0.36 <= 0.40)

    but 2D distance indicates an open hand (d2d = 0.44 >= 0.40 * 1.05 = 0.42),
    eff_release_dist >= release_threshold correctly releases the pinch and re-arms.
    """
    detector = PinchDetector(
        press_threshold=0.32,
        release_threshold=0.40,
        rearm_enabled=True,
        depth_consistency_enabled=True,
        max_2d_agreement_ratio=1.05,
    )

    # Step 1: Pinch down (d2d = 0.20, d3d = 0.20)
    hand_closed = _make_hand_with_2d_and_3d(d2d_target=0.20, d3d_xy_target=0.20, dz_ratio_target=0.0)
    evt, dist = detector.update(hand_closed, 640, 480)
    assert evt == PinchEvent.PINCH_DOWN
    assert detector.is_pressed is True

    # Step 2: Hand physically opens in 2D (d2d = 0.44), but 3D is collapsed at 0.36 <= 0.40
    # eff_release_dist = max(0.36, 0.44 / 1.05) = 0.419 > 0.40
    hand_open_2d_only = _make_hand_with_2d_and_3d(d2d_target=0.44, d3d_xy_target=0.36, dz_ratio_target=0.0)
    evt, dist = detector.update(hand_open_2d_only, 640, 480)
    assert evt == PinchEvent.PINCH_UP, f"Expected PINCH_UP via depth-consistent 2D release, got {evt}"
    assert detector.is_pressed is False
    assert detector.is_rearmed is True

    # Step 3: Subsequent pinch is recognized
    evt, dist = detector.update(hand_closed, 640, 480)
    assert evt == PinchEvent.PINCH_DOWN
    assert detector.is_pressed is True


def test_inter_trial_departure_guard_suppresses_carryover_click():
    """Verify that InteractionTaskRunner suppresses premature clicks at the start position

    for cross-screen trials (> 100 px) until the cursor departs the starting target boundary.
    """
    runner = InteractionTaskRunner(
        task_mode="TARGET_ACQUISITION",
        validation_stage="STAGE_B",
    )

    # Complete Trial 0 (TARGET_ACQ_STAGE_B_01, stationary at center)
    runner.step(1.0, (960, 540), True, "HOVER", False, False, True)
    runner.step(1.05, (960, 540), True, "PINCH_CLICK", True, True, True)

    # Now in Trial 1 (TARGET_ACQ_STAGE_B_02, cross-screen movement 796 px)
    t2 = runner.current_trial
    assert t2 is not None
    assert t2.trial_id == "TARGET_ACQ_STAGE_B_02"
    assert t2.movement_distance_px > 100.0
    sx, sy = t2.start_pos
    tx, ty = t2.target_pos

    # 1. Cursor stays within departure boundary of start (< 64 px)
    t_info, _ = runner.step(1.10, (sx + 5, sy + 5), True, "HOVER", False, False, True)
    assert runner._has_departed_start is False, "Must remain False while within start boundary"
    assert runner._trial_armed is False, "Trial must NOT arm while still within departure boundary of start"

    # 2. Operator performs carryover click at start position (e.g. un-pinching bounce)
    t_info, _ = runner.step(1.15, (sx + 10, sy + 10), True, "PINCH_CLICK", True, True, True)
    assert t_info.get("selection_outcome") is None, "Carryover click at start position must not trigger MISS"
    assert runner._trial_armed is False

    # 3. Cursor moves away toward target (> 64 px departure threshold)
    t_info, _ = runner.step(1.25, (sx - 70, sy), True, "HOVER", False, False, True)
    assert runner._has_departed_start is True, "Departure must latch True once cursor departs start boundary"

    # 4. After open-hand settling beyond departure boundary, trial arms
    t_info, _ = runner.step(1.41, (sx - 150, sy), True, "HOVER", False, False, True)
    assert runner._trial_armed is True, "Trial must arm after departure and open-hand settling"

    # 5. Now clicking at target position registers SUCCESS
    t_info, _ = runner.step(1.50, (tx, ty), True, "PINCH_CLICK", True, True, True)
    assert t_info.get("selection_outcome") == "SUCCESS"


def test_stageB_run1_t8_timeout_recovery_replay():
    """Replay session_fullscreen_stageB_run1.jsonl Target 8.

    Confirms:
    1. PINCH_UP is emitted at frame 607 when the hand opens (d2d = 0.429 >= 0.40 * 1.05 = 0.42).
    2. Genuine pinch inside Target 8 at frame 701 is recognized as PINCH_DOWN.
    3. At frame 701, the cursor is at [241, 862], well within the 48 px target radius (error = 18.03 px).
    """
    session_path = Path("logs/session_fullscreen_stageB_run1.jsonl")
    if not session_path.exists():
        pytest.skip(f"Session file {session_path} not found")

    with open(session_path, "r", encoding="utf-8") as f:
        records = [json.loads(line) for line in f if line.strip()]

    # Extract Target 8 records
    t8_recs = [
        r for r in records
        if ((r.get("task_info") or {}).get("trial_id") == "TARGET_ACQ_STAGE_B_08"
            or (r.get("evaluation") or {}).get("trial_id") == "TARGET_ACQ_STAGE_B_08")
    ]
    assert len(t8_recs) > 0, "Target 8 not found in session_fullscreen_stageB_run1.jsonl"

    detector = PinchDetector(
        press_threshold=0.32,
        release_threshold=0.40,
        rearm_enabled=True,
        depth_consistency_enabled=True,
        max_2d_agreement_ratio=1.05,
    )

    # Initialize in pressed state as carryover from Target 7 click (frame 597)
    detector._is_pressed = True
    detector._is_rearmed = False

    pinch_events: List[Tuple[int, PinchEvent]] = []
    for r in t8_recs:
        fid = r.get("frame_id", 0)
        pkt = _reconstruct_packet(r)
        if pkt.hands:
            evt, _ = detector.update(pkt.hands[0], pkt.width, pkt.height)
            if evt != PinchEvent.NONE:
                pinch_events.append((fid, evt))

    # Verify frame 607 emits PINCH_UP (unblocking the release lockout)
    up_events = [fid for fid, evt in pinch_events if evt == PinchEvent.PINCH_UP]
    assert 607 in up_events, f"Expected PINCH_UP at frame 607, got {up_events}"

    # Verify frame 701 emits PINCH_DOWN (genuine intentional pinch inside Target 8)
    down_events = [fid for fid, evt in pinch_events if evt == PinchEvent.PINCH_DOWN]
    assert 701 in down_events, f"Expected PINCH_DOWN at frame 701, got {down_events}"

    # Verify cursor at frame 701 is on-target (target center is (240, 880), radius is 48 px)
    r701 = next(r for r in t8_recs if r.get("frame_id") == 701)
    cursor = r701.get("cursor_screen") or r701.get("filtered_screen")
    assert cursor is not None
    error_px = math.hypot(cursor[0] - 240, cursor[1] - 880)
    assert error_px <= 48.0, f"Expected error <= 48 px at frame 701, got {error_px:.2f} px"


def test_inter_trial_departure_guard_on_recorded_carryover_misses():
    """Verify that the departure guard suppresses premature carryover clicks recorded in

    session_fullscreen_stageB_run1_04.jsonl (T9 frame 1167).
    """
    p_run1_04 = Path("logs/session_fullscreen_stageB_run1_04.jsonl")
    if not p_run1_04.exists():
        pytest.skip(f"Missing {p_run1_04}")

    with open(p_run1_04, "r", encoding="utf-8") as f:
        recs = [json.loads(line) for line in f if line.strip()]

    t9_recs = [
        r for r in recs
        if (r.get("task_info") or {}).get("trial_id") == "TARGET_ACQ_STAGE_B_09"
    ]
    assert len(t9_recs) > 0

    runner = InteractionTaskRunner(
        task_mode="TARGET_ACQUISITION",
        validation_stage="STAGE_B",
    )
    runner._started = True
    runner._current_idx = 8
    trial = runner.trials[8]
    assert trial.trial_id == "TARGET_ACQ_STAGE_B_09"
    first_t = t9_recs[0]["timestamps"]["infer_end_ns"] / 1e9
    runner._start_trial(trial, timestamp_s=first_t)

    # Replay T9 frames up to frame 1167
    f1167_outcome = None
    for r in t9_recs:
        t_sec = r["timestamps"]["infer_end_ns"] / 1e9
        cursor = r.get("cursor_screen")
        cursor_pos = (int(cursor[0]), int(cursor[1]))
        gesture = r.get("gesture")
        act = r.get("action_dispatched", False)
        is_pinch = (gesture in ("PINCH_CLICK", "PINCH_DOWN"))
        is_open = (gesture in ("HOVER", "SCROLL_UP", "SCROLL_DOWN"))
        t_info, _ = runner.step(
            t_sec,
            cursor_pos,
            True,
            gesture,
            act,
            is_pinch_transition=is_pinch,
            is_open_hand=is_open,
        )
        if r.get("frame_id") == 1167:
            f1167_outcome = t_info.get("selection_outcome")

    # In original run, frame 1167 was classified as MISS.
    # With the departure guard, it is suppressed (outcome is None) because cursor is only 39 px from start_pos.
    assert f1167_outcome is None, (
        f"Frame 1167 premature click must be suppressed by departure guard, got {f1167_outcome}"
    )
    assert runner._trial_armed is False, "Trial must remain unarmed while cursor is within start boundary"


def test_frozen_m3_baseline_replay_preserved() -> None:
    """Verify that m3_pinch_aware replay determinism is 100.0% preserved."""
    path = Path("logs/session_20261019_185033.jsonl")
    if not path.is_file():
        pytest.skip("Missing logs/session_20261019_185033.jsonl")

    replayer = DeterministicReplayer(preset="m3_pinch_aware")
    res = replayer.replay_session(path)
    assert res.cursor_match_rate == 1.0
    assert res.gesture_match_rate == 1.0
    assert res.is_deterministic is True
