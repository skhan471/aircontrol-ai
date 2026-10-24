"""Milestone 4.4: Analysis and diagnostic script for stationary jitter audit and 68-trial selection failure tracing."""

import csv
import json
import math
import os
from typing import Any, Dict, List, Optional, Tuple
import numpy as np


def audit_stationary_jitter_intervals(file_path: str) -> Dict[str, Any]:
    """Audit HOLD_STILL jitter using only valid, contiguous, tracked, stationary intervals after target-settling time."""
    session_name = os.path.basename(file_path)
    
    trials_data: Dict[str, List[Dict[str, Any]]] = {
        "HOLD_STILL_01": [],
        "HOLD_STILL_02": [],
        "HOLD_STILL_03": [],
    }
    
    with open(file_path, "r", encoding="utf-8") as f:
        for line in f:
            if "task_info" not in line:
                continue
            obj = json.loads(line)
            t_info = obj.get("task_info", {})
            tid = t_info.get("trial_id")
            if tid in trials_data:
                trials_data[tid].append(obj)
                
    audit_results: Dict[str, Any] = {}
    
    for tid, frames in trials_data.items():
        total_frames = len(frames)
        tracked_frames = [f for f in frames if f.get("has_tracking")]
        
        # Historical baseline calculation (from evaluate_milestone4.py: pts[10:])
        pts_all_tracked = [f["cursor_screen"] for f in tracked_frames]
        if len(pts_all_tracked) > 10:
            hist_pts = np.asarray(pts_all_tracked[10:], dtype=np.float64)
            hist_mean = np.mean(hist_pts, axis=0)
            hist_rms = float(np.sqrt(np.mean(np.sum((hist_pts - hist_mean) ** 2, axis=1))))
        else:
            hist_rms = 0.0
            
        # Segment into contiguous tracked segments
        segments: List[List[Dict[str, Any]]] = []
        cur_seg: List[Dict[str, Any]] = []
        for f in frames:
            if f.get("has_tracking"):
                cur_seg.append(f)
            else:
                if cur_seg:
                    segments.append(cur_seg)
                    cur_seg = []
        if cur_seg:
            segments.append(cur_seg)
            
        # Target settling time: Exclude initial 2.0s settling time
        # Within contiguous segments after settling time:
        settled_segments: List[List[Dict[str, Any]]] = []
        for seg in segments:
            valid_seg = [f for f in seg if f["task_info"]["elapsed_s"] >= 2.0]
            if len(valid_seg) >= 5:  # at least 5 contiguous frames
                settled_segments.append(valid_seg)
                
        # Also analyze stationary intervals within settled segments (excluding gross repositioning / approach)
        # In a HOLD_STILL trial, the target is at (960, 540).
        # We compute:
        # 1. Total valid settled samples
        # 2. Raw RMS jitter, median displacement, 95th-percentile displacement
        # 3. Filtered RMS jitter, median displacement, 95th-percentile displacement
        # We compute both:
        # - Segment-demeaned dispersion (jitter around stationary hand center)
        # - Frame-to-frame displacement (high-frequency tremor step)
        
        all_raw_pts: List[np.ndarray] = []
        all_filt_pts: List[np.ndarray] = []
        raw_f2f_diffs: List[float] = []
        filt_f2f_diffs: List[float] = []
        raw_deviations: List[float] = []
        filt_deviations: List[float] = []
        
        for seg in settled_segments:
            r_pts = np.asarray([f["raw_screen"] for f in seg], dtype=np.float64)
            f_pts = np.asarray([f["filtered_screen"] for f in seg], dtype=np.float64)
            all_raw_pts.append(r_pts)
            all_filt_pts.append(f_pts)
            
            # Frame-to-frame step displacements
            r_diff = np.sqrt(np.sum(np.diff(r_pts, axis=0) ** 2, axis=1))
            f_diff = np.sqrt(np.sum(np.diff(f_pts, axis=0) ** 2, axis=1))
            raw_f2f_diffs.extend(r_diff.tolist())
            filt_f2f_diffs.extend(f_diff.tolist())
            
            # Deviations from segment local mean position
            r_mean = np.mean(r_pts, axis=0)
            f_mean = np.mean(f_pts, axis=0)
            r_dev = np.sqrt(np.sum((r_pts - r_mean) ** 2, axis=1))
            f_dev = np.sqrt(np.sum((f_pts - f_mean) ** 2, axis=1))
            raw_deviations.extend(r_dev.tolist())
            filt_deviations.extend(f_dev.tolist())
            
        sample_count = len(raw_deviations)
        if sample_count > 0:
            raw_rms = float(np.sqrt(np.mean(np.array(raw_deviations) ** 2)))
            raw_med = float(np.median(raw_deviations))
            raw_p95 = float(np.percentile(raw_deviations, 95))
            raw_f2f_mean = float(np.mean(raw_f2f_diffs)) if raw_f2f_diffs else 0.0
            raw_f2f_med = float(np.median(raw_f2f_diffs)) if raw_f2f_diffs else 0.0
            
            filt_rms = float(np.sqrt(np.mean(np.array(filt_deviations) ** 2)))
            filt_med = float(np.median(filt_deviations))
            filt_p95 = float(np.percentile(filt_deviations, 95))
            filt_f2f_mean = float(np.mean(filt_f2f_diffs)) if filt_f2f_diffs else 0.0
            filt_f2f_med = float(np.median(filt_f2f_diffs)) if filt_f2f_diffs else 0.0
        else:
            raw_rms = raw_med = raw_p95 = raw_f2f_mean = raw_f2f_med = 0.0
            filt_rms = filt_med = filt_p95 = filt_f2f_mean = filt_f2f_med = 0.0
            
        audit_results[tid] = {
            "total_frames": total_frames,
            "tracked_frames": len(tracked_frames),
            "valid_sample_count": sample_count,
            "contiguous_segments_count": len(settled_segments),
            "historical_rms_px": round(hist_rms, 2),
            "corrected_raw": {
                "rms_px": round(raw_rms, 2),
                "median_dev_px": round(raw_med, 2),
                "p95_dev_px": round(raw_p95, 2),
                "mean_f2f_step_px": round(raw_f2f_mean, 2),
                "median_f2f_step_px": round(raw_f2f_med, 2),
            },
            "corrected_filtered": {
                "rms_px": round(filt_rms, 2),
                "median_dev_px": round(filt_med, 2),
                "p95_dev_px": round(filt_p95, 2),
                "mean_f2f_step_px": round(filt_f2f_mean, 2),
                "median_f2f_step_px": round(filt_f2f_med, 2),
            },
        }
        
    return audit_results


def trace_all_selection_failures(file_path: str) -> List[Dict[str, Any]]:
    """Trace every physical selection failure across all acquisition trials in a session."""
    session_tag = "session_A" if "_A" in file_path else "session_B"
    session_name = os.path.basename(file_path)
    
    # Read all lines
    frames_by_trial: Dict[str, List[Dict[str, Any]]] = {}
    trial_events_by_id: Dict[str, Dict[str, Any]] = {}
    
    with open(file_path, "r", encoding="utf-8") as f:
        for line in f:
            obj = json.loads(line)
            ev_type = obj.get("type")
            if ev_type == "task_event":
                subtype = obj.get("event_subtype")
                tid = obj.get("trial_id")
                if subtype == "trial_end" and tid:
                    trial_events_by_id[tid] = obj
            elif "task_info" in obj:
                tid = obj["task_info"].get("trial_id")
                if tid:
                    frames_by_trial.setdefault(tid, []).append(obj)
                    
    target_trial_ids = (
        [f"PINCH_ON_TARGET_{i:02d}" for i in range(1, 11)]
        + [f"TARGET_ACQ_{i:02d}" for i in range(1, 25)]
    )
    
    trial_traces: List[Dict[str, Any]] = []
    
    for tid in target_trial_ids:
        frames = frames_by_trial.get(tid, [])
        end_ev = trial_events_by_id.get(tid, {})
        
        if not frames:
            continue
            
        t_info = frames[0]["task_info"]
        task_name = t_info.get("task_name")
        target_pos = t_info.get("target_pos", [960, 540])
        tx, ty = float(target_pos[0]), float(target_pos[1])
        target_width = float(t_info.get("target_width_px", 64.0))
        target_radius = target_width / 2.0
        movement_distance = float(t_info.get("movement_distance_px", 0.0))
        fitts_id = float(t_info.get("fitts_id", 0.0))
        
        total_frames = len(frames)
        tracked_frames = [f for f in frames if f.get("has_tracking")]
        tracking_pct = (len(tracked_frames) / total_frames * 100.0) if total_frames > 0 else 0.0
        
        # Check if cursor ever entered target radius during ANY tracked frame
        min_dist_to_target = float("inf")
        ever_entered_target = False
        frames_inside_target = 0
        
        for f in tracked_frames:
            cx, cy = f["cursor_screen"]
            d = math.hypot(cx - tx, cy - ty)
            if d < min_dist_to_target:
                min_dist_to_target = d
            if d <= target_radius:
                ever_entered_target = True
                frames_inside_target += 1
                
        # Terminal outcome
        outcome = end_ev.get("outcome", t_info.get("selection_outcome", "UNKNOWN"))
        selection_gesture = end_ev.get("selection_gesture", "NONE")
        if not selection_gesture or selection_gesture == "NONE":
            # Check if any frame had selection attempted
            for f in frames:
                if f["task_info"].get("selection_attempted"):
                    selection_gesture = f.get("gesture", "UNKNOWN")
                    break
        if outcome == "TIMEOUT" and (not selection_gesture or selection_gesture == "NONE"):
            selection_type = "TIMEOUT"
        elif "PINCH" in selection_gesture:
            selection_type = "PINCH"
        elif "DWELL" in selection_gesture:
            selection_type = "DWELL"
        else:
            selection_type = outcome
            
        # Pinch trace: Find pinch onset, pre-pinch, and click dispatch frames
        pinch_onset_frame: Optional[Dict[str, Any]] = None
        pre_pinch_frame: Optional[Dict[str, Any]] = None
        click_dispatch_frame: Optional[Dict[str, Any]] = None
        
        # Find click dispatch frame
        for f in frames:
            if f["task_info"].get("selection_attempted") or f.get("action_dispatched") and f.get("gesture") in ("PINCH_CLICK", "DWELL_CLICK"):
                click_dispatch_frame = f
                break
                
        # Find pinch onset frame (first frame where pinch event is PINCH_DOWN or distance drops below press threshold)
        for i, f in enumerate(frames):
            p_ev = (f.get("pinch") or {}).get("event")
            if p_ev == "PINCH_DOWN":
                pinch_onset_frame = f
                # Pre-pinch is 1-3 frames before (e.g. 50-150ms before)
                for lookback in range(1, 5):
                    if i - lookback >= 0 and frames[i - lookback].get("has_tracking"):
                        pre_pinch_frame = frames[i - lookback]
                        break
                break
                
        # If click dispatch frame exists, extract coordinates
        if click_dispatch_frame is not None:
            dispatch_pos = click_dispatch_frame["cursor_screen"]
            dispatch_dist = math.hypot(dispatch_pos[0] - tx, dispatch_pos[1] - ty)
        else:
            dispatch_pos = frames[-1]["cursor_screen"]
            dispatch_dist = math.hypot(dispatch_pos[0] - tx, dispatch_pos[1] - ty)
            
        if pinch_onset_frame is not None:
            pinch_onset_pos = pinch_onset_frame["cursor_screen"]
            pinch_onset_dist = math.hypot(pinch_onset_pos[0] - tx, pinch_onset_pos[1] - ty)
        else:
            pinch_onset_pos = None
            pinch_onset_dist = None
            
        if pre_pinch_frame is not None:
            pre_pinch_pos = pre_pinch_frame["cursor_screen"]
            pre_pinch_dist = math.hypot(pre_pinch_pos[0] - tx, pre_pinch_pos[1] - ty)
        else:
            pre_pinch_pos = None
            pre_pinch_dist = None
            
        # Displacement during pinch (between onset and dispatch)
        if pinch_onset_pos is not None and dispatch_pos is not None:
            pinch_displacement = math.hypot(dispatch_pos[0] - pinch_onset_pos[0], dispatch_pos[1] - pinch_onset_pos[1])
        else:
            pinch_displacement = 0.0
            
        # Displacement between pre-pinch and dispatch
        if pre_pinch_pos is not None and dispatch_pos is not None:
            pre_pinch_to_dispatch_disp = math.hypot(dispatch_pos[0] - pre_pinch_pos[0], dispatch_pos[1] - pre_pinch_pos[1])
        else:
            pre_pinch_to_dispatch_disp = 0.0
            
        # Root cause classification taxonomy
        # Categories:
        # A. PINCH_DEFLECTION_OUTSIDE: Cursor was inside target (or within target radius + 15px) at onset, but pinch deflection pushed it out.
        # B. GROSS_POINTING_ERROR: Cursor never came within 1.5x target radius of target.
        # C. DWELL_DRIFT_OR_FALSE_SELECTION: Dwell fired prematurely while moving or outside target.
        # D. TIMEOUT_UNREACHED: Time expired before user could reach target or click.
        # E. NEAR_MISS_OUTSIDE: Cursor approached target (within 1.5x radius), but clicked slightly outside without entering.
        
        if outcome == "TIMEOUT":
            failure_category = "TIMEOUT_EXPIRED"
        elif selection_type == "DWELL":
            if ever_entered_target:
                failure_category = "DWELL_DRIFT_EXIT"
            else:
                failure_category = "DWELL_FALSE_SELECTION_OUTSIDE"
        elif selection_type == "PINCH":
            if ever_entered_target:
                failure_category = "PINCH_ENTERED_THEN_DEFLECTED_OUT"
            elif pinch_onset_dist is not None and pinch_onset_dist <= (target_radius * 1.5):
                failure_category = "PINCH_NEAR_MISS_BOUNDARY"
            elif min_dist_to_target <= (target_radius * 1.5):
                failure_category = "PINCH_APPROACHED_BUT_CLICKED_OUTSIDE"
            else:
                failure_category = "PINCH_GROSS_POINTING_ERROR"
        else:
            failure_category = "OTHER_FAILURE"
            
        trace_record = {
            "session_tag": session_tag,
            "session_file": session_name,
            "trial_id": tid,
            "task_name": task_name,
            "target_pos": f"({int(tx)}, {int(ty)})",
            "target_radius_px": round(target_radius, 1),
            "target_width_px": round(target_width, 1),
            "movement_distance_px": round(movement_distance, 1),
            "fitts_id": round(fitts_id, 2),
            "outcome": outcome,
            "selection_type": selection_type,
            "selection_gesture": selection_gesture,
            "total_frames": total_frames,
            "tracked_frames": len(tracked_frames),
            "tracking_pct": round(tracking_pct, 1),
            "ever_entered_target": ever_entered_target,
            "frames_inside_target": frames_inside_target,
            "min_dist_to_target_px": round(min_dist_to_target, 2),
            "dist_before_pinch_px": round(pre_pinch_dist, 2) if pre_pinch_dist is not None else None,
            "dist_at_pinch_onset_px": round(pinch_onset_dist, 2) if pinch_onset_dist is not None else None,
            "dist_at_click_dispatch_px": round(dispatch_dist, 2),
            "cursor_displacement_during_pinch_px": round(pinch_displacement, 2),
            "pre_pinch_to_dispatch_disp_px": round(pre_pinch_to_dispatch_disp, 2),
            "failure_category": failure_category,
        }
        trial_traces.append(trace_record)
        
    return trial_traces


def main():
    print("=" * 70)
    print("AIRCONTROL AI — MILESTONE 4.4 AUDIT & TRACE PIPELINE")
    print("=" * 70)
    
    # 1. Audit stationary jitter
    file_a = "logs/session_physical_m4_precision_A.jsonl"
    file_b = "logs/session_physical_m4_precision_B.jsonl"
    
    jitter_a = audit_stationary_jitter_intervals(file_a)
    jitter_b = audit_stationary_jitter_intervals(file_b)
    
    print("\n--- JITTER AUDIT SUMMARY TABLE ---")
    print("| Session | Trial | Valid Frames | Hist RMS (px) | Corrected Raw RMS (px) | Corrected Filt RMS (px) | Filt Median Dev (px) | Filt P95 Dev (px) | Filt Mean F2F Step (px) |")
    print("| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |")
    for tid, res in jitter_a.items():
        print(f"| Session A | {tid} | {res['valid_sample_count']} | {res['historical_rms_px']} | {res['corrected_raw']['rms_px']} | {res['corrected_filtered']['rms_px']} | {res['corrected_filtered']['median_dev_px']} | {res['corrected_filtered']['p95_dev_px']} | {res['corrected_filtered']['mean_f2f_step_px']} |")
    for tid, res in jitter_b.items():
        print(f"| Session B | {tid} | {res['valid_sample_count']} | {res['historical_rms_px']} | {res['corrected_raw']['rms_px']} | {res['corrected_filtered']['rms_px']} | {res['corrected_filtered']['median_dev_px']} | {res['corrected_filtered']['p95_dev_px']} | {res['corrected_filtered']['mean_f2f_step_px']} |")
        
    # 2. Trace all 68 selection failures
    traces_a = trace_all_selection_failures(file_a)
    traces_b = trace_all_selection_failures(file_b)
    all_traces = traces_a + traces_b
    print(f"\nTotal acquisition trials traced: {len(all_traces)} (Session A: {len(traces_a)}, Session B: {len(traces_b)})")
    
    # Write trial-level CSV
    csv_path = "logs/milestone4_4_precision_68_trial_traces.csv"
    fieldnames = list(all_traces[0].keys())
    with open(csv_path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        for tr in all_traces:
            writer.writerow(tr)
    print(f"Saved 68-trial trace CSV to: {csv_path}")
    
    # Failure taxonomy breakdown
    categories: Dict[str, int] = {}
    ever_entered_count = 0
    pinch_count = 0
    dwell_count = 0
    timeout_count = 0
    
    displacements_during_pinch: List[float] = []
    
    for tr in all_traces:
        cat = tr["failure_category"]
        categories[cat] = categories.get(cat, 0) + 1
        if tr["ever_entered_target"]:
            ever_entered_count += 1
        st = tr["selection_type"]
        if st == "PINCH":
            pinch_count += 1
            if tr["cursor_displacement_during_pinch_px"] > 0:
                displacements_during_pinch.append(tr["cursor_displacement_during_pinch_px"])
        elif st == "DWELL":
            dwell_count += 1
        elif st == "TIMEOUT":
            timeout_count += 1
            
    print("\n--- 68-TRIAL FAILURE TAXONOMY ---")
    print(f"Total Trials Traced: {len(all_traces)}")
    print(f"  Pinch Selections:   {pinch_count} ({pinch_count/len(all_traces)*100:.1f}%)")
    print(f"  Dwell Selections:   {dwell_count} ({dwell_count/len(all_traces)*100:.1f}%)")
    print(f"  Timeouts:           {timeout_count} ({timeout_count/len(all_traces)*100:.1f}%)")
    print(f"  Ever Entered Target: {ever_entered_count} ({ever_entered_count/len(all_traces)*100:.1f}%)")
    print("\nBreakdown by Category:")
    for cat, count in sorted(categories.items(), key=lambda x: -x[1]):
        print(f"  - {cat}: {count} trials ({count/len(all_traces)*100:.1f}%)")
        
    if displacements_during_pinch:
        disp_arr = np.array(displacements_during_pinch)
        print(f"\nPinch-Induced Cursor Displacement (n={len(disp_arr)} pinch selections):")
        print(f"  Mean:   {np.mean(disp_arr):.2f} px")
        print(f"  Median: {np.median(disp_arr):.2f} px")
        print(f"  Std:    {np.std(disp_arr):.2f} px")
        print(f"  Min:    {np.min(disp_arr):.2f} px")
        print(f"  Max:    {np.max(disp_arr):.2f} px")
        print(f"  P90:    {np.percentile(disp_arr, 90):.2f} px")


if __name__ == "__main__":
    main()
