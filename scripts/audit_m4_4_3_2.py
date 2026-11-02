"""Milestone 4.4.3.2 Physical Pilot Audit and Calibration Analysis Script."""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any, Dict, List, Tuple

import numpy as np


def analyze_session(session_path: Path):
    print("=" * 80)
    print(f"ANALYZING SESSION: {session_path}")
    print("=" * 80)

    header = None
    frames = []
    task_events = []
    transitions = []
    session_end = None

    with open(session_path, "r", encoding="utf-8") as f:
        for idx, line in enumerate(f):
            line = line.strip()
            if not line:
                continue
            obj = json.loads(line)
            t = obj.get("type")
            if t == "session_header":
                header = obj
            elif t == "frame":
                frames.append(obj)
            elif t == "task_event":
                task_events.append(obj)
            elif t == "state_transition":
                transitions.append(obj)
            elif t == "session_end":
                session_end = obj

    total_records = 1 + len(frames) + len(task_events) + len(transitions) + (1 if session_end else 0)
    print(f"Total lines parsed:     {total_records}")
    print(f"Header preset:          {header.get('preset') if header else 'N/A'}")
    print(f"Task mode:              {header.get('task_mode') if header else 'N/A'}")
    print(f"Task seed:              {header.get('task_seed') if header else 'N/A'}")
    print(f"Session tag:            {header.get('session_tag') if header else 'N/A'}")

    # Header mapping config
    mapping_cfg = header.get("config", {}).get("mapping", {}) if header else {}
    print("\nHeader Mapping Config:")
    for k in [
        "calibration_offset_x", "calibration_offset_y",
        "calibration_scale_x", "calibration_scale_y",
        "calibration_valid", "calibration_file",
        "active_margin_x", "active_margin_y",
        "precision_gain_enabled"
    ]:
        print(f"  {k}: {mapping_cfg.get(k)}")

    # Frames analysis
    total_frames = len(frames)
    tracked_frames = sum(1 for fr in frames if fr.get("has_tracking"))
    tracking_coverage = tracked_frames / total_frames if total_frames > 0 else 0.0

    t_starts = [
        fr["timestamps"]["capture_start_ns"]
        for fr in frames
        if "timestamps" in fr and "capture_start_ns" in fr["timestamps"]
    ]
    if t_starts:
        duration_s = (t_starts[-1] - t_starts[0]) / 1e9
        delivered_fps = total_frames / duration_s if duration_s > 0 else 0.0
    else:
        duration_s = 0.0
        delivered_fps = 0.0

    print(f"\nFrame Count:            {total_frames}")
    print(f"Tracked Frames:         {tracked_frames} ({tracking_coverage*100:.2f}%)")
    print(f"Session Duration:       {duration_s:.2f} s")
    print(f"Delivered FPS:          {delivered_fps:.2f} Hz")

    # Transitions analysis
    print(f"\nState Transitions ({len(transitions)}):")
    for tr in transitions:
        print(f"  {tr.get('old_state')} -> {tr.get('new_state')} (trigger={tr.get('trigger')}, reason={tr.get('reason')})")

    # Task events analysis
    print(f"\nTask Events Breakdown ({len(task_events)}):")
    event_type_counts = {}
    for te in task_events:
        st = te.get("event_subtype") or te.get("event_type")
        event_type_counts[st] = event_type_counts.get(st, 0) + 1
    for k, v in event_type_counts.items():
        print(f"  {k}: {v}")

    # Trial analysis
    trials_started = [te for te in task_events if (te.get("event_subtype") or te.get("event_type")) == "trial_start"]
    trials_ended = [te for te in task_events if (te.get("event_subtype") or te.get("event_type")) == "trial_end"]
    attempts = [te for te in task_events if "attempt" in (te.get("event_subtype") or te.get("event_type") or "")]

    started_ids = [te.get("trial_id") for te in trials_started]
    ended_ids = [te.get("trial_id") for te in trials_ended]
    unique_trial_ids = sorted(list(set(started_ids + ended_ids)))

    print(f"\nTrial Summary:")
    print(f"  Unique Trial IDs:     {len(unique_trial_ids)} ({unique_trial_ids})")
    print(f"  Trials Started:       {len(trials_started)}")
    print(f"  Trials Ended:         {len(trials_ended)}")

    incomplete_trials = [tid for tid in started_ids if tid not in ended_ids]
    print(f"  Incomplete Trials:    {len(incomplete_trials)} ({incomplete_trials})")

    outcomes = {}
    eventual_successes = 0
    first_attempt_hits = 0
    total_attempts_recorded = len(attempts)

    for te in trials_ended:
        out = te.get("outcome")
        outcomes[out] = outcomes.get(out, 0) + 1
        if te.get("eventual_success"):
            eventual_successes += 1
        if te.get("first_attempt_hit"):
            first_attempt_hits += 1

    print("\nTerminal Outcomes:")
    for out, cnt in outcomes.items():
        print(f"  {out}: {cnt}")

    total_ended = len(trials_ended)
    if total_ended > 0:
        first_attempt_rate = first_attempt_hits / total_ended
        eventual_rate = eventual_successes / total_ended
        print(f"\nFirst-attempt Hit Rate:  {first_attempt_hits}/{total_ended} ({first_attempt_rate*100:.2f}%)")
        print(f"Eventual Completion Rate:{eventual_successes}/{total_ended} ({eventual_rate*100:.2f}%)")
        print(f"Total Miss Attempts:     {len([a for a in attempts if 'miss' in (a.get('event_subtype') or '')])}")

    # Print details for every trial
    print("\nDetailed Trial Log:")
    for te in trials_ended:
        dur = te.get('duration_s')
        dur_str = f"{dur:.2f}s" if isinstance(dur, (int, float)) else "N/A"
        print(
            f"  Trial {te.get('trial_id')} [{te.get('task_name')}]: "
            f"outcome={te.get('outcome')}, "
            f"eventual_success={te.get('eventual_success')}, "
            f"attempts={te.get('attempts_count')}, "
            f"first_attempt_hit={te.get('first_attempt_hit')}, "
            f"target={te.get('target_pos')}, "
            f"width={te.get('target_width_px')}, "
            f"click={te.get('click_pos')}, "
            f"duration={dur_str}"
        )

    # Verification of Calibration Application (Task 6)
    print("\n" + "=" * 80)
    print("TASK 6: VERIFICATION OF CALIBRATION APPLICATION")
    print("=" * 80)

    from aircontrol.core.config import AppConfig
    from aircontrol.control.mapping import CoordinateMapper
    from aircontrol.core.types import HandLandmarks, LandmarkPoint

    calib_path = Path("configs/reachability_calibration_m4_calibrated.json")
    if calib_path.is_file():
        calib_dict = json.loads(calib_path.read_text(encoding="utf-8"))
        print(f"Loaded calibration file: {calib_path}")
        print(f"  Recommended Scale:  [{calib_dict.get('recommended_scale_x')}, {calib_dict.get('recommended_scale_y')}]")
        print(f"  Recommended Offset: [{calib_dict.get('recommended_offset_x')}, {calib_dict.get('recommended_offset_y')}]")
        print(f"  Recommended Margin: [{calib_dict.get('recommended_active_margin_x')}, {calib_dict.get('recommended_active_margin_y')}]")

        # Uncalibrated mapper (scale=1.0, offset=0.0)
        app_cfg = AppConfig().apply_preset("m4_calibrated")
        mapper_uncal = CoordinateMapper.from_config(app_cfg.mapping, screen_size=(1920, 1080))

        # Calibrated mapper (with scale & offset from calib_dict)
        mapper_cal = CoordinateMapper.from_config(app_cfg.mapping, screen_size=(1920, 1080))
        mapper_cal.apply_calibration(
            offset_x=calib_dict["recommended_offset_x"],
            offset_y=calib_dict["recommended_offset_y"],
            scale_x=calib_dict["recommended_scale_x"],
            scale_y=calib_dict["recommended_scale_y"],
            screen_size=(1920, 1080),
            camera_resolution=tuple(calib_dict["camera_resolution"]) if calib_dict.get("camera_resolution") else None,
            version=calib_dict.get("calibration_version", "1.0.0"),
        )

        matches_uncal = 0
        matches_cal = 0
        tested = 0
        diffs_u = []
        diffs_c = []

        def compute_raw_screen(mapper, hand):
            anchor_pt = mapper.get_anchor_point(hand)
            x_m = (1.0 - anchor_pt.x) if mapper.mirror_x else anchor_pt.x
            y_m = (1.0 - anchor_pt.y) if mapper.mirror_y else anchor_pt.y
            x_min = mapper.active_margin_x
            x_max = 1.0 - mapper.active_margin_x
            y_min = mapper.active_margin_y
            y_max = 1.0 - mapper.active_margin_y
            norm_x = (x_m - x_min) / max(0.01, (x_max - x_min))
            norm_y = (y_m - y_min) / max(0.01, (y_max - y_min))
            clamped_x = float(np.clip(norm_x, 0.0, 1.0))
            clamped_y = float(np.clip(norm_y, 0.0, 1.0))
            if mapper.precision_gain_enabled:
                clamped_x = float(np.clip((clamped_x - mapper.calibration_offset_x) * mapper.calibration_scale_x, 0.0, 1.0))
                clamped_y = float(np.clip((clamped_y - mapper.calibration_offset_y) * mapper.calibration_scale_y, 0.0, 1.0))
            raw_x = mapper.screen_origin[0] + int(round(clamped_x * (mapper.screen_width - 1)))
            raw_y = mapper.screen_origin[1] + int(round(clamped_y * (mapper.screen_height - 1)))
            return (raw_x, raw_y)

        for fr in frames:
            if not fr.get("has_tracking") or not fr.get("landmarks_2d"):
                continue
            raw_logged = tuple(fr.get("raw_screen", [0, 0]))
            lms_raw = fr["landmarks_2d"]
            lms = [
                LandmarkPoint(index=i, name=f"L_{i}", x=p[0], y=p[1], z=p[2] if len(p) > 2 else 0.0)
                for i, p in enumerate(lms_raw)
            ]
            hand = HandLandmarks(handedness="Right", score=0.9, landmarks=lms)

            rx_u, ry_u = compute_raw_screen(mapper_uncal, hand)
            rx_c, ry_c = compute_raw_screen(mapper_cal, hand)

            du = abs(raw_logged[0] - rx_u) + abs(raw_logged[1] - ry_u)
            dc = abs(raw_logged[0] - rx_c) + abs(raw_logged[1] - ry_c)

            diffs_u.append(du)
            diffs_c.append(dc)

            if du == 0:
                matches_uncal += 1
            if dc == 0:
                matches_cal += 1

            tested += 1

        print(f"\nTested {tested} tracked frames against mapping predictions:")
        print(f"  Exact matches with UNCALIBRATED mapper (scale=1.0, offset=0.0): {matches_uncal}/{tested} ({matches_uncal/tested*100:.1f}%)")
        print(f"  Exact matches with CALIBRATED mapper (scale={calib_dict['recommended_scale_x']:.4f}):   {matches_cal}/{tested} ({matches_cal/tested*100:.1f}%)")
        print(f"  Mean absolute error to UNCALIBRATED: {np.mean(diffs_u):.2f} px")
        print(f"  Mean absolute error to CALIBRATED:   {np.mean(diffs_c):.2f} px")

    # Tasks 3 & 5: Calibration Grid Analysis
    print("\n" + "=" * 80)
    print("TASKS 3, 4, 5: CALIBRATION GRID & REACHABILITY INVESTIGATION")
    print("=" * 80)
    if calib_path.is_file():
        pts = calib_dict.get("point_results", [])
        print(f"Total Grid Points:      {len(pts)}")
        for pt in pts:
            st = pt.get("status")
            m = pt.get("confirmation_method") or "NONE"
            d = pt.get("min_dist_px")
            t = pt.get("time_to_confirm_s")
            sp = pt.get("screen_pos")
            print(f"  Point {pt.get('name'):14s} target={sp} -> status={st:11s} method={m:7s} min_dist={d} px, time={t}s")

    # Miss attempts analysis & failure taxonomy
    print("\n" + "=" * 80)
    print("SELECTION ATTEMPTS TAXONOMY (54 MISS ATTEMPTS)")
    print("=" * 80)

    miss_attempts = [e for e in task_events if e.get("event_subtype") == "selection_attempt_miss"]
    print(f"Total Recorded Miss Attempts: {len(miss_attempts)}")

    # Map trial_id to target info from trial_start
    trial_target_map = {}
    for te in trials_started:
        tid = te.get("trial_id")
        trial_target_map[tid] = {
            "target_pos": te.get("target_pos"),
            "target_width_px": te.get("target_width_px", 64.0),
        }

    error_distances = []
    unreachable_bound_count = 0
    ballistic_miss_count = 0
    slip_out_count = 0

    for ma in miss_attempts:
        cpos = ma.get("selection_pos") or ma.get("cursor_pos") or ma.get("click_pos")
        tid = ma.get("trial_id")
        tinfo = trial_target_map.get(tid, {})
        tpos = tinfo.get("target_pos")
        rw = tinfo.get("target_width_px", 64.0)
        radius = rw / 2.0
        err_px = ma.get("selection_error_px")
        if err_px is None and cpos and tpos:
            err_px = math.hypot(cpos[0] - tpos[0], cpos[1] - tpos[1])
        if err_px is not None:
            err_from_boundary = max(0.0, err_px - radius)
            error_distances.append((err_px, err_from_boundary, cpos, tpos, radius))
            if tpos and (tpos[0] >= 1600 or tpos[1] >= 900):
                unreachable_bound_count += 1
            elif err_from_boundary <= 30.0:
                slip_out_count += 1
            else:
                ballistic_miss_count += 1

    if error_distances:
        dists = [d[0] for d in error_distances]
        b_dists = [d[1] for d in error_distances]
        print(f"  Attempt Distance to Center: Mean={np.mean(dists):.1f} px, Median={np.median(dists):.1f} px, Min={np.min(dists):.1f} px, Max={np.max(dists):.1f} px")
        print(f"  Attempt Error from Boundary: Mean={np.mean(b_dists):.1f} px, Median={np.median(b_dists):.1f} px, Min={np.min(b_dists):.1f} px, Max={np.max(b_dists):.1f} px")
        print(f"  Attempts in Extreme Regions (X>=1600 or Y>=900): {unreachable_bound_count} ({unreachable_bound_count/len(miss_attempts)*100:.1f}%)")
        print(f"  Target Proximity Slip-Outs (error <= 30px):      {slip_out_count} ({slip_out_count/len(miss_attempts)*100:.1f}%)")
        print(f"  Ballistic Transit / Offset Misses (>30px):       {ballistic_miss_count} ({ballistic_miss_count/len(miss_attempts)*100:.1f}%)")

    # Detailed event sequence for first 3 trials
    print("\n" + "=" * 80)
    print("DETAILED EVENT TIMELINE FOR TRIALS 1-3")
    print("=" * 80)
    for te in task_events:
        tid = te.get("trial_id")
        if tid in ("TARGET_ACQ_01", "TARGET_ACQ_02", "TARGET_ACQ_03"):
            st = te.get("event_subtype")
            ts = te.get("timestamp_s", 0.0)
            att = te.get("attempt_index")
            out = te.get("outcome")
            sp = te.get("selection_pos")
            err = te.get("selection_error_px")
            print(f"  {tid:14s} | {st:22s} | t={ts:.3f}s | att={att} | out={out} | pos={sp} | err={err}")

    # Frame inspection around Attempt 2 of Trial 1
    print("\n" + "=" * 80)
    print("FRAME DYNAMICS AROUND TRIAL 1 ATTEMPT 2 (t=2499641.464s)")
    print("=" * 80)
    t_target = 2499641.464
    for fr in frames:
        ts = fr.get("timestamps", {}).get("capture_start_ns", 0) / 1e9
        if abs(ts - t_target) <= 0.25:
            c = fr.get("cursor_screen")
            r = fr.get("raw_screen")
            flt = fr.get("filtered_screen")
            p = fr.get("pinch", {})
            p_dist = p.get("distance", 1.0)
            p_evt = p.get("event", "NONE")
            act = fr.get("action_dispatched")
            print(f"  t={ts:.3f}s | p_dist={p_dist:.3f} | p_evt={p_evt:10s} | raw={r} | flt={flt} | cur={c} | act={act}")

    return {
        "header": header,
        "frames": frames,
        "task_events": task_events,
        "transitions": transitions,
    }


if __name__ == "__main__":
    analyze_session(Path("logs/session_physical_m4_calibrated_A.jsonl"))
