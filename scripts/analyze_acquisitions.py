"""Forensic analysis and taxonomy of all 34 acquisition trials in run2."""
import math
from pathlib import Path
from typing import Any, Dict, List
from aircontrol.recording.session import SessionRecorder

def run_forensic_analysis():
    session_path = Path("logs/session_physical_m4_pinch_lock_A_run2.jsonl")
    header, frames, events = SessionRecorder.load_jsonl(session_path)

    frame_times = []
    for f in frames:
        ts = f.get("timestamps", {}).get("dispatch_end_ns") or f.get("timestamps", {}).get("capture_start_ns")
        frame_times.append((ts, f))

    trial_starts = [e for e in events if e.get("type") == "task_event" and e.get("event_subtype") == "trial_start"]
    trial_ends = [e for e in events if e.get("type") == "task_event" and e.get("event_subtype") == "trial_end"]

    acq_ends = [e for e in trial_ends if e.get("task_name") in ("PINCH_ON_TARGET", "TARGET_ACQUISITION")]
    
    print(f"Total Acquisition Trials: {len(acq_ends)}")
    print("=" * 110)
    print(f"{'Idx':3s} | {'Trial ID':18s} | {'Target (X,Y)':12s} | {'Rad':3s} | {'Outcome':7s} | {'MinDist':7s} | {'InTgt':5s} | {'PinchDistAtMin':14s} | {'SelDist':7s} | {'Failure Classification':28s}")
    print("-" * 110)

    taxonomy_counts = {
        "UNREACHABLE_BOUND": 0,
        "PREMATURE_TRANSIT_CLICK": 0,
        "TARGET_ENTRY_SLIP_OUT": 0,
        "TIMEOUT_NO_CLICK": 0,
        "BALLISTIC_MISS": 0,
    }

    trial_details = []

    for idx, te in enumerate(acq_ends):
        tid = te.get("trial_id")
        ts = next((s for s in trial_starts if s.get("trial_id") == tid), None)
        t_start_ns = ts.get("timestamp_ns") if ts else 0
        t_end_ns = te.get("timestamp_ns") if te else 0
        tpos = te.get("target_pos")
        radius = te.get("target_width_px", 0.0) / 2.0
        outcome = te.get("outcome")
        sel_pos = te.get("selection_pos")
        sel_err = te.get("selection_error_px")

        trial_frames = [f for t, f in frame_times if t and t_start_ns <= t <= t_end_ns]

        min_dist = 999999.0
        min_f = None
        frames_in_target = 0
        p_dist_at_min = None
        pinch_down_frame = None

        for f in trial_frames:
            cpos = f.get("cursor_screen")
            if cpos:
                d = math.hypot(cpos[0] - tpos[0], cpos[1] - tpos[1])
                if d < min_dist:
                    min_dist = d
                    min_f = f
                if d <= radius:
                    frames_in_target += 1
            p = f.get("pinch") or {}
            if p.get("event") == "PINCH_DOWN" and pinch_down_frame is None:
                pinch_down_frame = f

        if min_f:
            p = min_f.get("pinch") or {}
            p_dist_at_min = p.get("distance")

        # Classify failure
        # 1. Unreachable: target center + radius < 530 (cursor X min is 530)
        if tpos[0] + radius < 530:
            category = "UNREACHABLE_BOUND"
            reason = f"Target X={tpos[0]} < 530px min cursor envelope"
        elif outcome == "TIMEOUT":
            category = "TIMEOUT_NO_CLICK"
            reason = f"Duration limit reached without click (min dist {min_dist:.1f}px)"
        elif frames_in_target > 0:
            category = "TARGET_ENTRY_SLIP_OUT"
            reason = f"Entered target ({frames_in_target} frames), slipped before click (pinch={p_dist_at_min:.2f})"
        elif min_dist <= radius * 1.5:
            # Near miss / boundary graze
            category = "TARGET_ENTRY_SLIP_OUT"
            reason = f"Near target ({min_dist:.1f}px vs r={radius:.0f}px), slipped before pinch threshold"
        elif len(trial_frames) < 15 and outcome == "MISS":
            category = "PREMATURE_TRANSIT_CLICK"
            reason = f"Premature click during transit ({len(trial_frames)} frames in trial)"
        else:
            category = "BALLISTIC_MISS"
            reason = f"Clicked during approach without reaching target (dist={min_dist:.1f}px)"

        taxonomy_counts[category] = taxonomy_counts.get(category, 0) + 1

        p_min_str = f"{p_dist_at_min:.2f}" if p_dist_at_min is not None else "N/A"
        sel_err_str = f"{sel_err:.1f}px" if sel_err is not None else "N/A"
        tpos_str = f"({tpos[0]},{tpos[1]})"

        print(f"{idx+1:02d}  | {tid:18s} | {tpos_str:12s} | {radius:3.0f} | {outcome:7s} | {min_dist:6.1f}px | {frames_in_target:5d} | {p_min_str:14s} | {sel_err_str:7s} | {category:24s}")

        trial_details.append({
            "idx": idx + 1,
            "trial_id": tid,
            "target_pos": tpos,
            "radius": radius,
            "outcome": outcome,
            "min_dist": min_dist,
            "frames_in_target": frames_in_target,
            "p_dist_at_min": p_dist_at_min,
            "sel_err": sel_err,
            "category": category,
            "reason": reason,
        })

    print("=" * 110)
    print("\nTAXONOMY BREAKDOWN (34 Trials):")
    for cat, count in taxonomy_counts.items():
        pct = count / len(acq_ends) * 100.0
        print(f"  - {cat:25s}: {count:2d} trials ({pct:5.1f}%)")

    return trial_details

if __name__ == "__main__":
    run_forensic_analysis()
