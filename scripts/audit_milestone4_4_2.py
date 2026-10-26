"""Audit and diagnostic script for Milestone 4.4.2 Reachability and Selection Accuracy."""

import math
from pathlib import Path
from typing import Any, Dict, List, Tuple
import numpy as np

from aircontrol.recording.session import SessionRecorder
from aircontrol.evaluation.tasks import validate_session_trial_sequence

def audit_run2(session_path: Path):
    header, frames, events = SessionRecorder.load_jsonl(session_path)

    print("=== 1. HEADER & SESSION METADATA ===")
    for k in ["type", "schema_version", "session_id", "session_tag", "holdout_role", "task_mode", "task_seed", "preset", "source", "camera_resolution", "requested_fps", "actual_fps", "actual_fourcc", "created_at"]:
        print(f"  {k}: {header.get(k)}")

    total_frames = len(frames)
    tracked_frames = sum(1 for f in frames if f.get("has_tracking", False))
    print(f"\n=== 2. FRAME & TIMING TELEMETRY ===")
    print(f"  Total frames: {total_frames}")
    print(f"  Tracked frames: {tracked_frames} ({tracked_frames/max(1, total_frames)*100:.2f}%)")

    t_starts = [f.get("timestamps", {}).get("capture_start_ns") for f in frames if f.get("timestamps")]
    t_ends = [f.get("timestamps", {}).get("dispatch_end_ns") for f in frames if f.get("timestamps")]
    
    duration_s = 0.0
    fps = 0.0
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

    print("\n=== 4. TRIAL SEQUENCE INTEGRITY ===")
    task_events = [e for e in events if e.get("type") == "task_event"]
    trial_starts = [e for e in task_events if e.get("event_subtype") == "trial_start"]
    trial_ends = [e for e in task_events if e.get("event_subtype") == "trial_end"]
    print(f"  Task events: {len(task_events)}")
    print(f"  Trial starts: {len(trial_starts)}")
    print(f"  Trial ends: {len(trial_ends)}")

    seq_ok, seq_errors = validate_session_trial_sequence(trial_ends)
    print(f"  Trial sequence protocol valid: {seq_ok}")
    if seq_errors:
        print("  Trial sequence errors:")
        for err in seq_errors:
            print(f"    - {err}")

    # Trial-by-trial summary
    print("\n=== 5. TRIAL OUTCOMES ===")
    outcomes_count = {}
    for i, te in enumerate(trial_ends):
        tid = te.get("trial_id", "UNKNOWN")
        tname = te.get("task_name", "UNKNOWN")
        outcome = te.get("outcome", "UNKNOWN")
        outcomes_count[outcome] = outcomes_count.get(outcome, 0) + 1
        dur = te.get("acquisition_time_ms", 0.0)
        s_gest = te.get("selection_gesture", "NONE")
        sel_err = te.get("selection_error_px")
        err_str = f"{sel_err:.1f} px" if sel_err is not None else "N/A"
        print(f"  [{i+1:02d}] {tid:22s} ({tname:18s}) | {outcome:9s} | {str(s_gest):12s} | Err: {err_str:9s} | Dur: {dur:7.1f} ms")

    print(f"\n  Outcome breakdown: {outcomes_count}")

    # Item 2: Reachability Envelope Analysis
    print("\n=== 6. REACHABILITY & MOVEMENT ENVELOPE ===")
    all_cursor_x = []
    all_cursor_y = []
    all_raw_x = []
    all_raw_y = []
    all_mcp_x = []
    all_mcp_y = []

    for f in frames:
        if f.get("has_tracking"):
            c = f.get("cursor_screen")
            r = f.get("raw_screen")
            if c:
                all_cursor_x.append(c[0])
                all_cursor_y.append(c[1])
            if r:
                all_raw_x.append(r[0])
                all_raw_y.append(r[1])
            lms = f.get("landmarks_2d")
            if lms and len(lms) > 5:
                all_mcp_x.append(lms[5][0])
                all_mcp_y.append(lms[5][1])

    if all_cursor_x:
        print(f"  Cursor Screen X Range: [{min(all_cursor_x)}, {max(all_cursor_x)}] px (Span: {max(all_cursor_x)-min(all_cursor_x)} px)")
        print(f"  Cursor Screen Y Range: [{min(all_cursor_y)}, {max(all_cursor_y)}] px (Span: {max(all_cursor_y)-min(all_cursor_y)} px)")
        print(f"  Raw Screen X Range:    [{min(all_raw_x)}, {max(all_raw_x)}] px")
        print(f"  Raw Screen Y Range:    [{min(all_raw_y)}, {max(all_raw_y)}] px")
        print(f"  Camera MCP X Range:    [{min(all_mcp_x):.4f}, {max(all_mcp_x):.4f}] (Normalized 0-1)")
        print(f"  Camera MCP Y Range:    [{min(all_mcp_y):.4f}, {max(all_mcp_y):.4f}] (Normalized 0-1)")

    # Compare with target coordinates
    target_x = []
    target_y = []
    for ts in trial_starts:
        tpos = ts.get("target_pos")
        if tpos:
            target_x.append(tpos[0])
            target_y.append(tpos[1])

    if target_x:
        print(f"  Target X Range:        [{min(target_x)}, {max(target_x)}] px (Span: {max(target_x)-min(target_x)} px)")
        print(f"  Target Y Range:        [{min(target_y)}, {max(target_y)}] px (Span: {max(target_y)-min(target_y)} px)")

    # Selection positions
    click_x = []
    click_y = []
    for te in trial_ends:
        spos = te.get("selection_pos")
        if spos:
            click_x.append(spos[0])
            click_y.append(spos[1])

    if click_x:
        print(f"  Selection Click X Range: [{min(click_x)}, {max(click_x)}] px (Span: {max(click_x)-min(click_x)} px)")
        print(f"  Selection Click Y Range: [{min(click_y)}, {max(click_y)}] px (Span: {max(click_y)-min(click_y)} px)")

    return header, frames, events

if __name__ == "__main__":
    audit_run2(Path("logs/session_physical_m4_pinch_lock_A_run2.jsonl"))
