"""Nine-Point Reachability Calibration CLI.

Milestone 4.4.2: Evaluates operator reachability across screen corners, edges,
and center. Can run against live webcam, recorded physical sessions, or synthetic fixtures.
"""

from __future__ import annotations

import argparse
import math
from pathlib import Path
import sys
from typing import Any, Dict, List, Optional, Tuple
import numpy as np

from aircontrol.core.config import AppConfig
from aircontrol.evaluation.calibration import (
    NINE_POINT_GRID,
    CalibrationResult,
    ReachabilityCalibrator,
)
from aircontrol.recording.session import SessionRecorder


def run_session_trace_calibration(
    session_path: Path,
    screen_size: Tuple[int, int] = (1920, 1080),
    target_width_px: float = 64.0,
    output_path: Optional[Path] = None,
) -> CalibrationResult:
    """Evaluate reachability envelope and grid coverage from recorded session frames."""
    header, frames, events = SessionRecorder.load_jsonl(session_path)
    preset = header.get("preset", "unknown")

    calibrator = ReachabilityCalibrator(
        screen_size=screen_size,
        preset_name=preset,
        target_width_px=target_width_px,
        dwell_confirm_s=0.5,
        timeout_per_point_s=300.0,  # trace mode runs through entire session
    )

    # Collect all tracked points from session
    for f in frames:
        if not f.get("has_tracking"):
            continue
        cpos = f.get("cursor_screen")
        if not cpos:
            continue
        ts_ns = f.get("timestamps", {}).get("dispatch_end_ns") or 0
        ts_s = ts_ns / 1e9

        lms = f.get("landmarks_2d")
        cam_anchor = None
        if lms and len(lms) > 5:
            cam_anchor = (lms[5][0], lms[5][1])

        p = f.get("pinch") or {}
        is_pinch = p.get("event") in ("PINCH_DOWN", "PINCH_CLICK")

        calibrator.step(
            timestamp_s=ts_s,
            cursor_pos=(cpos[0], cpos[1]),
            has_hand=True,
            camera_anchor_norm=cam_anchor,
            is_pinch_confirmed=is_pinch,
        )

    # For any remaining points, determine status from closest approach in session
    scr_w, scr_h = screen_size
    all_cursors = list(zip(calibrator.all_cursor_x, calibrator.all_cursor_y))
    radius = target_width_px / 2.0

    for pt in calibrator.points:
        if pt.status == "PENDING":
            tx, ty = pt.screen_pos
            if all_cursors:
                dists = [math.hypot(cx - tx, cy - ty) for cx, cy in all_cursors]
                min_d = min(dists)
                pt.min_dist_px = min_d
                if min_d <= radius:
                    pt.status = "REACHABLE"
                    pt.confirmation_method = "TRAJECTORY_ENTRY"
                elif min_d <= radius * 2.0:
                    pt.status = "MARGINAL"
                else:
                    pt.status = "UNREACHABLE"
            else:
                pt.status = "UNREACHABLE"

    calibrator.is_finished = True
    result = calibrator.compute_results()

    if output_path is not None:
        calibrator.save_json(output_path)

    return result


def run_synthetic_calibration(
    screen_size: Tuple[int, int] = (1920, 1080),
    output_path: Optional[Path] = None,
) -> CalibrationResult:
    """Run deterministic synthetic reachability test for CI and regression validation."""
    calibrator = ReachabilityCalibrator(
        screen_size=screen_size,
        preset_name="m4_pinch_lock",
        target_width_px=64.0,
        dwell_confirm_s=0.2,
    )

    t_now = 1000.0
    while not calibrator.is_finished:
        pt = calibrator.current_point
        if pt is None:
            break
        tx, ty = pt.screen_pos
        for _ in range(8):
            t_now += 0.05
            calibrator.step(
                timestamp_s=t_now,
                cursor_pos=(tx, ty),
                has_hand=True,
                camera_anchor_norm=(pt.norm_pos[0], pt.norm_pos[1]),
                is_pinch_confirmed=False,
            )
            if calibrator.current_point != pt:
                break

    result = calibrator.compute_results()
    if output_path is not None:
        calibrator.save_json(output_path)
    return result


def main():
    parser = argparse.ArgumentParser(description="AirControl AI 9-Point Reachability Calibrator")
    parser.add_argument("--preset", default="m4_pinch_lock", help="Active preset name")
    parser.add_argument("--screen-width", type=int, default=1920, help="Screen width in pixels")
    parser.add_argument("--screen-height", type=int, default=1080, help="Screen height in pixels")
    parser.add_argument("--session", type=Path, default=None, help="Evaluate reachability from recorded session JSONL")
    parser.add_argument("--synthetic", action="store_true", help="Run deterministic synthetic test")
    parser.add_argument("--output", type=Path, default=Path("logs/reachability_calibration.json"), help="Output JSON path")
    args = parser.parse_args()

    screen_size = (args.screen_width, args.screen_height)

    if args.synthetic:
        print("Running synthetic reachability calibration...")
        res = run_synthetic_calibration(screen_size=screen_size, output_path=args.output)
    elif args.session:
        print(f"Evaluating reachability envelope from session: {args.session}...")
        res = run_session_trace_calibration(
            session_path=args.session,
            screen_size=screen_size,
            output_path=args.output,
        )
    else:
        # Default to evaluating the latest physical pilot session
        default_session = Path("logs/session_physical_m4_pinch_lock_A_run2.jsonl")
        if default_session.is_file():
            print(f"No mode specified; evaluating latest physical session: {default_session}...")
            res = run_session_trace_calibration(
                session_path=default_session,
                screen_size=screen_size,
                output_path=args.output,
            )
        else:
            print("Running synthetic calibration (no physical session found)...")
            res = run_synthetic_calibration(screen_size=screen_size, output_path=args.output)

    print("\n" + "=" * 80)
    print("9-POINT REACHABILITY CALIBRATION RESULTS")
    print("=" * 80)
    print(f"Preset:             {res.preset}")
    print(f"Screen Resolution:  {res.screen_size[0]} x {res.screen_size[1]}")
    print(f"Points Reachable:   {res.points_reachable} / {res.points_total} ({res.reachability_ratio*100:.1f}%)")
    print(f"Cursor Envelope X:  [{res.cursor_envelope_x[0]}, {res.cursor_envelope_x[1]}] px")
    print(f"Cursor Envelope Y:  [{res.cursor_envelope_y[0]}, {res.cursor_envelope_y[1]}] px")
    print(f"Camera Envelope X:  [{res.camera_envelope_x[0]:.4f}, {res.camera_envelope_x[1]:.4f}] (norm)")
    print(f"Camera Envelope Y:  [{res.camera_envelope_y[0]:.4f}, {res.camera_envelope_y[1]:.4f}] (norm)")
    print("-" * 80)
    print("Point Breakdown:")
    for p in res.point_results:
        pos_str = f"({p['screen_pos'][0]}, {p['screen_pos'][1]})"
        dist_str = f"{p['min_dist_px']:.1f} px" if p['min_dist_px'] is not None else "N/A"
        print(f"  - {p['name']:14s} {pos_str:14s} | Status: {p['status']:12s} | Min Dist: {dist_str:10s} | Method: {str(p['confirmation_method'])}")
    print("-" * 80)
    print("Recommended Configuration:")
    print(f"  - active_margin_x:     {res.recommended_active_margin_x:.4f}")
    print(f"  - active_margin_y:     {res.recommended_active_margin_y:.4f}")
    print(f"  - calibration_scale_x: {res.recommended_scale_x:.4f}")
    print(f"  - calibration_scale_y: {res.recommended_scale_y:.4f}")
    print(f"  - calibration_offset_x:{res.recommended_offset_x:.4f}")
    print(f"  - calibration_offset_y:{res.recommended_offset_y:.4f}")
    print("=" * 80)
    print(f"Saved calibration result to: {args.output}")


if __name__ == "__main__":
    main()
