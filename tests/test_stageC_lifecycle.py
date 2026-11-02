"""Unit and regression tests for Stage C trial lifecycle state machine and rapid disappearance fixes.

Milestone 4.4.3.4:
1. Trial departure reference uses actual cursor start position (_trial_start_cursor),
   preventing premature arming on trial boundary when previous trial ended off-target.
2. In TARGET_ACQUISITION mode, clicks occurring during cross-screen transit (outside target vicinity)
   are treated as false clicks and do not prematurely abort the trial as a MISS.
3. Selection attempts are gated on target vicinity entry (_has_entered_vicinity),
   allowing the operator full time to reach the target without rapid disappearance.
4. Deterministic replay of recorded postfix sessions confirms Target 10 does not disappear prematurely.
5. Bit-identical determinism preservation on frozen M3 baseline (session_20261019_185033.jsonl).
"""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import List, Tuple

import pytest

from aircontrol.evaluation.tasks import InteractionTaskRunner
from aircontrol.recording.replay import DeterministicReplayer


def test_transit_clicks_outside_vicinity_do_not_abort_trial():
    """Verify that in TARGET_ACQUISITION, a click in transit (> vicinity) increments false_clicks_count but does NOT abort trial."""
    runner = InteractionTaskRunner(task_mode="TARGET_ACQUISITION", validation_stage="STAGE_C")

    # Complete Trial 0 (Center target at 960, 540)
    runner.step(1.00, (960, 540), True, "HOVER", False, False, True)
    runner.step(1.20, (960, 540), True, "PINCH_CLICK", True, True, False)
    assert runner.trials[0].outcome == "SUCCESS"

    # Trial 1 is now active: Start = (960, 540), Target = (240, 200), distance ~796 px, radius = 32 px
    t1 = runner.current_trial
    assert t1 is not None
    assert t1.trial_id == "TARGET_ACQ_STAGE_C_02"
    tx, ty = t1.target_pos
    sx, sy = t1.start_pos

    # Cursor starts at previous target (sx, sy)
    runner.step(1.22, (sx, sy), True, "HOVER", False, False, True)
    assert runner._has_departed_start is False

    # Cursor departs start (> 64 px away from start)
    runner.step(1.30, (sx - 80, sy), True, "HOVER", False, False, True)
    assert runner._has_departed_start is True

    # Settle open hand (>= 0.15s) so trial arms
    runner.step(1.50, (sx - 150, sy), True, "HOVER", False, False, True)
    assert runner._trial_armed is True
    assert runner._has_entered_vicinity is False

    # Mid-screen transit click at (sx - 200, sy), which is ~550 px away from target (240, 200)
    transit_pos = (sx - 200, sy)
    dist_to_t = math.hypot(transit_pos[0] - tx, transit_pos[1] - ty)
    assert dist_to_t > 200.0, f"Must be far from target, got {dist_to_t:.1f}px"

    t_info, _ = runner.step(1.60, transit_pos, True, "PINCH_CLICK", True, True, False)

    # In-flight click must NOT abort trial
    assert t_info["selection_attempted"] is False
    assert t_info["selection_outcome"] is None
    assert t1.outcome is None, "Trial must NOT be finished by in-flight transit click"
    assert t1.false_clicks_count == 1, "Must be recorded as false click"

    # Now cursor continues to target vicinity (240, 200)
    runner.step(1.80, (tx + 50, ty), True, "HOVER", False, False, True)
    assert runner._has_entered_vicinity is True

    # Click on target registers SUCCESS
    t_info_sel, _ = runner.step(2.00, (tx, ty), True, "PINCH_CLICK", True, True, False)
    assert t_info_sel["selection_outcome"] == "SUCCESS"
    assert t1.outcome == "SUCCESS"
    assert t1.false_clicks_count == 1


def test_vicinity_miss_registers_genuine_selection_miss():
    """Verify that once in target vicinity, an off-target click registers as MISS in one-shot mode."""
    runner = InteractionTaskRunner(task_mode="TARGET_ACQUISITION", validation_stage="STAGE_C")

    # Complete Trial 0
    runner.step(1.00, (960, 540), True, "HOVER", False, False, True)
    runner.step(1.20, (960, 540), True, "PINCH_CLICK", True, True, False)
    assert runner.trials[0].outcome == "SUCCESS"

    # Trial 1: Target = (240, 200), radius = 32 px
    t1 = runner.current_trial
    tx, ty = t1.target_pos
    sx, sy = t1.start_pos

    # Depart start and reach target vicinity
    runner.step(1.30, (sx - 100, sy), True, "HOVER", False, False, True)
    runner.step(1.50, (tx + 50, ty), True, "HOVER", False, False, True)
    assert runner._has_entered_vicinity is True
    assert runner._trial_armed is True

    # Click 45 px away from target (radius is 32 px -> inside vicinity, outside target)
    t_info, _ = runner.step(1.60, (tx + 45, ty), True, "PINCH_CLICK", True, True, False)

    assert t_info["selection_attempted"] is True
    assert t_info["selection_outcome"] == "MISS"
    assert t1.outcome == "MISS"
    assert t1.selection_error_px == pytest.approx(45.0, abs=1.0)


def test_departure_guard_measures_from_actual_start_cursor():
    """Verify that if a trial starts off-target, departure is measured from actual cursor position, not nominal start."""
    runner = InteractionTaskRunner(task_mode="TARGET_ACQUISITION", validation_stage="STAGE_C")

    # Force Trial 0 to end off-target (simulating a miss on Trial 0)
    runner._started = True
    runner._current_idx = 1
    t1 = runner.trials[1]  # Start=(960, 540), Target=(240, 200)
    runner._start_trial(t1, timestamp_s=1.00)

    # Frame 0 of Trial 1: cursor is at (300, 800) -- 710 px away from nominal start (960, 540)
    runner.step(1.05, (300, 800), True, "HOVER", False, False, True)
    assert runner._trial_start_cursor == (300, 800)
    # Cursor has NOT departed its actual start: must remain False
    assert runner._has_departed_start is False
    assert runner._trial_armed is False

    # Frame 1: cursor moves only 10 px away to (305, 805)
    runner.step(1.10, (305, 805), True, "HOVER", False, False, True)
    assert runner._has_departed_start is False
    assert runner._trial_armed is False

    # Click within 10 px must NOT arm or terminate trial
    t_info, _ = runner.step(1.15, (305, 805), True, "PINCH_CLICK", True, True, False)
    assert runner._trial_armed is False
    assert t_info["selection_outcome"] is None
    assert t1.outcome is None

    # Frame 2: cursor moves > 64 px away from (300, 800)
    runner.step(1.25, (380, 800), True, "HOVER", False, False, True)
    assert runner._has_departed_start is True


def test_target10_does_not_prematurely_abort_on_postfix_run1_01_fid791():
    """Verify that Target 10 does not abort on fid 791 transit click (err = 727 px) in session_fullscreen_stageC_postfix_run1_01.jsonl."""
    session_path = Path("logs/session_fullscreen_stageC_postfix_run1_01.jsonl")
    if not session_path.is_file():
        pytest.skip(f"Log {session_path} not found")

    with open(session_path, "r", encoding="utf-8") as f:
        records = [json.loads(line) for line in f if line.strip()]

    frames = [r for r in records if "timestamps" in r]

    # Target 10 frames in run1_01: fid 778 to 791
    t10_frames = [f for f in frames if 778 <= f.get("frame_id", 0) <= 793]
    assert len(t10_frames) > 0

    runner = InteractionTaskRunner(task_mode="TARGET_ACQUISITION", validation_stage="STAGE_C")
    runner._started = True
    runner._current_idx = 9  # Trial 10: TARGET_ACQ_STAGE_C_10 (Center, R=16px)
    t10 = runner.trials[9]
    assert t10.trial_id == "TARGET_ACQ_STAGE_C_10"
    runner._start_trial(t10, timestamp_s=t10_frames[0]["timestamps"]["infer_end_ns"] / 1e9)

    outcomes = []
    for f in t10_frames:
        t_s = f["timestamps"]["infer_end_ns"] / 1e9
        cursor_pos = tuple(f.get("filtered_screen") or [0, 0])
        has_hand = f.get("has_tracking", False)
        gname = f.get("gesture") or "HOVER"
        adisp = f.get("action_dispatched", False)
        is_trans = gname in ("PINCH_CLICK", "PINCH_RELEASE")
        is_open = gname in ("HOVER", "SCROLL_UP", "SCROLL_DOWN")

        t_info, _ = runner.step(
            t_s,
            cursor_pos,
            has_hand,
            gname,
            adisp,
            is_pinch_transition=is_trans,
            is_open_hand=is_open,
        )
        if t_info and t_info.get("selection_outcome"):
            outcomes.append((f.get("frame_id"), t_info["selection_outcome"]))

    # Fid 791 was the premature transit click: must NOT trigger selection_outcome
    fid791_outcomes = [o for o in outcomes if o[0] == 791]
    assert len(fid791_outcomes) == 0, f"Fid 791 was prematurely consumed: {fid791_outcomes}"
    assert t10.outcome is None, "Target 10 must NOT have prematurely terminated at fid 791"
    assert t10.false_clicks_count >= 1, "Transit click must be counted in false_clicks_count"


def test_frozen_m3_baseline_replay_bit_identical():
    """Verify bit-identical deterministic replay on frozen M3 baseline (session_20261019_185033.jsonl)."""
    session_path = Path("logs/session_20261019_185033.jsonl")
    if not session_path.is_file():
        pytest.skip(f"M3 physical session log {session_path} not found")

    replayer = DeterministicReplayer(preset="m3_pinch_aware")
    result = replayer.replay_session(session_path)

    assert result.is_deterministic, f"M3 replay failed determinism: {result.divergence_reasons}"
    assert result.cursor_match_rate == 1.0, f"Cursor match rate: {result.cursor_match_rate}"
    assert result.gesture_match_rate == 1.0, f"Gesture match rate: {result.gesture_match_rate}"
