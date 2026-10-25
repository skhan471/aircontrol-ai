"""Audit script for Milestone 4.4.1 Physical Pilot Evaluation and Recording Integrity."""

from pathlib import Path
from typing import Any, Dict, List
import numpy as np
from aircontrol.recording.session import SessionRecorder
from aircontrol.evaluation.tasks import validate_session_trial_sequence

def run_audit(session_path: Path):
    header, frames, events = SessionRecorder.load_jsonl(session_path)

    print("=== 1. HEADER METADATA ===")
    for k, v in header.items():
        if k != "config":
            print(f"  {k}: {v}")

    print("\n=== 2. FRAME & TIMING TELEMETRY ===")
    total_frames = len(frames)
    tracked_frames = sum(1 for f in frames if f.get("has_tracking", False))
    print(f"  Total frames: {total_frames}")
    print(f"  Tracked frames: {tracked_frames} ({tracked_frames/max(1, total_frames)*100:.2f}%)")

    t_starts = [f.get("timestamps", {}).get("capture_start_ns") for f in frames if f.get("timestamps")]
    t_ends = [f.get("timestamps", {}).get("dispatch_end_ns") for f in frames if f.get("timestamps")]
    
    if t_starts and t_starts[0] and t_starts[-1]:
        duration_s = (t_starts[-1] - t_starts[0]) / 1e9
        fps = (len(t_starts) - 1) / duration_s if duration_s > 0 else 0.0
        is_monotonic = all(t_starts[i] <= t_starts[i+1] for i in range(len(t_starts)-1))
        strict_monotonic = all(t_starts[i] < t_starts[i+1] for i in range(len(t_starts)-1))
        print(f"  Start timestamp_ns: {t_starts[0]}")
        print(f"  End timestamp_ns: {t_starts[-1]}")
        print(f"  Session duration: {duration_s:.2f} s ({duration_s/60.0:.2f} min)")
        print(f"  Delivered frame rate: {fps:.2f} FPS")
        print(f"  Timestamp monotonicity: {'STRICTLY MONOTONIC' if strict_monotonic else ('MONOTONIC' if is_monotonic else 'NON-MONOTONIC')}")

    print("\n=== 3. SAFETY & STATE TRANSITIONS ===")
    state_events = [e for e in events if e.get("type") == "state_transition"]
    print(f"  Total state transition events: {len(state_events)}")
    for se in state_events:
        t_s = se.get("timestamp_s", 0.0)
        old_s = se.get("old_state")
        new_s = se.get("new_state")
        trig = se.get("trigger")
        reas = se.get("reason")
        print(f"    t={t_s:.3f}s: {old_s} -> {new_s} | trigger={trig}, reason={reas}")

    print("\n=== 4. TASK EVENTS & TRIAL BREAKDOWN ===")
    task_events = [e for e in events if e.get("type") == "task_event"]
    trial_starts = [e for e in task_events if e.get("event_subtype") == "trial_start"]
    trial_ends = [e for e in task_events if e.get("event_subtype") == "trial_end"]
    print(f"  Task events: {len(task_events)}")
    print(f"  Trial starts: {len(trial_starts)}")
    print(f"  Trial ends: {len(trial_ends)}")

    print("\n--- Trial Terminal Outcomes ---")
    outcomes_count = {}
    acq_outcomes = {"SUCCESS": 0, "MISS": 0, "TIMEOUT": 0}
    by_width = {}

    for i, te in enumerate(trial_ends):
        tid = te.get("trial_id", "UNKNOWN")
        tname = te.get("task_name", "UNKNOWN")
        outcome = te.get("outcome", "UNKNOWN")
        outcomes_count[outcome] = outcomes_count.get(outcome, 0) + 1
        s_gest = te.get("selection_gesture", "NONE")
        sel_err = te.get("selection_error_px")
        width_px = te.get("target_width_px", 0.0)
        radius_px = width_px / 2.0
        acq_ms = te.get("acquisition_time_ms", 0.0)
        false_cnt = te.get("false_clicks_count", 0)
        missed_cnt = te.get("missed_clicks_count", 0)

        err_str = f"{sel_err:.1f} px" if sel_err is not None else "N/A"
        print(f"  [{i+1:02d}] {tid:23s} ({tname:18s}) | Outcome: {outcome:9s} | Gest: {str(s_gest):12s} | Err: {err_str:9s} | Rad: {radius_px:4.1f} px | Dur: {acq_ms:7.1f} ms | False: {false_cnt} | Miss: {missed_cnt}")

        if tname in ("TARGET_ACQUISITION", "PINCH_ON_TARGET"):
            acq_outcomes[outcome] = acq_outcomes.get(outcome, 0) + 1
            w_key = f"Width {width_px:.0f}px (r={radius_px:.0f}px)"
            if w_key not in by_width:
                by_width[w_key] = {"total": 0, "SUCCESS": 0, "MISS": 0, "TIMEOUT": 0}
            by_width[w_key]["total"] += 1
            by_width[w_key][outcome] = by_width[w_key].get(outcome, 0) + 1

    seq_ok, seq_errors = validate_session_trial_sequence(trial_ends)
    print(f"\n  Trial sequence protocol valid: {seq_ok}")
    if seq_errors:
        print("  Trial sequence errors:")
        for err in seq_errors:
            print(f"    - {err}")

    print("\n=== 5. ACQUISITION OUTCOMES SUMMARY ===")
    total_acq_trials = sum(acq_outcomes.values())
    succ = acq_outcomes.get("SUCCESS", 0)
    succ_rate = (succ / total_acq_trials * 100.0) if total_acq_trials > 0 else 0.0
    print(f"  Total acquisition trials: {total_acq_trials} (Expected: 34)")
    print(f"  SUCCESS: {succ} ({succ_rate:.1f}%)")
    print(f"  MISS: {acq_outcomes.get('MISS', 0)} ({acq_outcomes.get('MISS', 0)/max(1, total_acq_trials)*100:.1f}%)")
    print(f"  TIMEOUT: {acq_outcomes.get('TIMEOUT', 0)} ({acq_outcomes.get('TIMEOUT', 0)/max(1, total_acq_trials)*100:.1f}%)")

    print("\n  Breakdown by Target Size:")
    for w_key, counts in sorted(by_width.items()):
        w_tot = counts["total"]
        w_succ = counts.get("SUCCESS", 0)
        w_rate = (w_succ / w_tot * 100.0) if w_tot > 0 else 0.0
        print(f"    {w_key:25s}: {w_succ}/{w_tot} SUCCESS ({w_rate:.1f}%) | {counts.get('MISS', 0)} MISS | {counts.get('TIMEOUT', 0)} TIMEOUT")

    print("\n=== 6. PRE-PINCH COORDINATE LOCKING RUNTIME VERIFICATION ===")
    # Trace gesture frames and actions
    gestures = {}
    pinch_events = {}
    locked_frames = 0
    drag_frames = 0
    action_dispatched_frames = 0
    pinch_down_frames = 0

    for fr in frames:
        g = fr.get("gesture_name", "NONE")
        gestures[g] = gestures.get(g, 0) + 1
        pe = fr.get("pinch_event", "NONE")
        pinch_events[pe] = pinch_events.get(pe, 0) + 1
        if pe == "PINCH_DOWN":
            pinch_down_frames += 1
        if g == "PINCH_LATCH":
            locked_frames += 1
        elif g == "PINCH_DRAG":
            drag_frames += 1
        if fr.get("action_dispatched"):
            action_dispatched_frames += 1

    print(f"  PINCH_DOWN events: {pinch_down_frames}")
    print(f"  PINCH_LATCH frames (lock held): {locked_frames}")
    print(f"  PINCH_DRAG frames (drag breakout): {drag_frames}")
    print(f"  Action dispatched frames: {action_dispatched_frames}")

    print("\n  Gesture distribution:")
    for g, c in sorted(gestures.items(), key=lambda x: -x[1]):
        print(f"    {g:20s}: {c:5d} frames")

    print("\n  Pinch event distribution:")
    for pe, c in sorted(pinch_events.items(), key=lambda x: -x[1]):
        print(f"    {pe:20s}: {c:5d} frames")

if __name__ == "__main__":
    run_audit(Path("logs/session_physical_m4_pinch_lock_A.jsonl"))
