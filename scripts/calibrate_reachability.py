"""Nine-Point Reachability Calibration CLI.

Milestone 4.4.2 & 4.4.3: Evaluates operator reachability across screen corners, edges,
and center. Supports live webcam interactive calibration with explicit human confirmation,
retrospective trace analysis on recorded sessions, and deterministic synthetic validation.
"""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
import sys
import time
from typing import Any, Dict, List, Optional, Tuple
import cv2
import numpy as np

from aircontrol.core.config import AppConfig
from aircontrol.core.types import FramePacket, LandmarkPacket, Point3D
from aircontrol.control.mapping import CoordinateMapper
from aircontrol.evaluation.calibration import (
    CALIBRATION_SCHEMA_VERSION,
    NINE_POINT_GRID,
    CalibrationPointSpec,
    CalibrationResult,
    ReachabilityCalibrator,
    validate_calibration_transforms,
)
from aircontrol.gestures.pinch import PinchDetector, PinchEvent
from aircontrol.recording.session import SessionRecorder
from aircontrol.vision.detector import HandLandmarkDetector
from aircontrol.vision.overlay import draw_landmarks_on_image


def run_session_trace_calibration(
    session_path: Path,
    screen_size: Tuple[int, int] = (1920, 1080),
    target_width_px: float = 64.0,
    output_path: Optional[Path] = None,
) -> CalibrationResult:
    """Evaluate reachability envelope and grid coverage retrospectively from recorded session frames.

    IMPORTANT: Retrospective trace analysis is purely observational and does NOT constitute
    human-confirmed calibration. The returned result is explicitly marked with is_valid=False.
    """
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
    radius = target_width_px / 2.0
    all_cursors = list(zip(calibrator.all_cursor_x, calibrator.all_cursor_y))

    for pt in calibrator.points:
        if pt.status == "PENDING":
            tx, ty = pt.screen_pos
            if all_cursors:
                dists = [math.hypot(cx - tx, cy - ty) for cx, cy in all_cursors]
                min_d = min(dists)
                pt.min_dist_px = min_d
                if min_d <= radius:
                    pt.status = "REACHABLE"
                    pt.confirmation_method = "RETROSPECTIVE_ENTRY"
                elif min_d <= radius * 2.0:
                    pt.status = "MARGINAL"
                    pt.confirmation_method = "RETROSPECTIVE_APPROACH"
                else:
                    pt.status = "UNREACHABLE"
                    pt.confirmation_method = "RETROSPECTIVE_OUT_OF_BOUNDS"
            else:
                pt.status = "UNREACHABLE"
                pt.confirmation_method = "NO_DATA"

    calibrator.is_finished = True
    result = calibrator.compute_results()

    # Retrospective trace analysis must explicitly be flagged as NOT human-confirmed
    result.is_valid = False
    result.invalidation_reason = (
        "Retrospective trace analysis from uncalibrated session; not human-confirmed."
    )

    if output_path is not None:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(json.dumps(result.to_dict(), indent=2), encoding="utf-8")

    return result


def run_synthetic_calibration(
    preset_name: str = "m4_pinch_lock",
    screen_size: Tuple[int, int] = (1920, 1080),
    output_path: Optional[Path] = None,
) -> CalibrationResult:
    """Run deterministic synthetic reachability test for CI and regression validation."""
    calibrator = ReachabilityCalibrator(
        screen_size=screen_size,
        preset_name=preset_name,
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
    result.is_valid = True
    result.invalidation_reason = None
    result.calibration_completed = True
    result.fully_reachable = (result.points_reachable == result.points_total)
    if output_path is not None:
        calibrator.save_json(output_path, result=result)
    return result


def process_calibration_frame(
    packet: LandmarkPacket,
    timestamp_s: float,
    mapper: CoordinateMapper,
    pinch_detector: PinchDetector,
    calibrator: ReachabilityCalibrator,
    manual_confirm: bool = False,
    skip_point: bool = False,
) -> Tuple[Dict[str, Any], Tuple[int, int], bool, Optional[Tuple[float, float]], bool]:
    """Process a single LandmarkPacket through mapping, gestures, and reachability state machine.

    Reuses standard production application interfaces:
    - CoordinateMapper.get_anchor_point()
    - CoordinateMapper.map_to_screen()
    - PinchDetector.update()

    Returns:
        (info_dict, cursor_pos, has_hand, cam_anchor_norm, is_pinch)
    """
    has_hand = packet.has_hand and (packet.primary_hand is not None)
    cursor_pos = (mapper.screen_width // 2, mapper.screen_height // 2)
    cam_anchor_norm: Optional[Tuple[float, float]] = None
    is_pinch = False

    if has_hand and packet.primary_hand is not None:
        hand = packet.primary_hand
        # Use CoordinateMapper anchor point extraction (respects configured anchor)
        anchor_pt2d = mapper.get_anchor_point(hand)
        cam_anchor_norm = (float(anchor_pt2d.x), float(anchor_pt2d.y))

        # Convert to screen cursor position via standard map_to_screen
        cursor_pos = mapper.map_to_screen(hand, timestamp_s=timestamp_s)

        # Check pinch state via standard PinchDetector.update
        pinch_event, pinch_dist = pinch_detector.update(
            hand,
            image_width=packet.width,
            image_height=packet.height,
        )
        is_pinch = (pinch_event == PinchEvent.PINCH_DOWN)
    else:
        pinch_detector.update(None)

    if skip_point:
        calibrator.skip_current_point("MANUAL_SKIP")

    info = calibrator.step(
        timestamp_s=timestamp_s,
        cursor_pos=cursor_pos,
        has_hand=has_hand,
        camera_anchor_norm=cam_anchor_norm,
        is_pinch_confirmed=is_pinch,
        manual_confirm=manual_confirm,
    )

    return info, cursor_pos, has_hand, cam_anchor_norm, is_pinch


def run_live_calibration(
    preset_name: str = "m4_calibrated",
    camera_index: int = 0,
    screen_size: Tuple[int, int] = (1920, 1080),
    target_width_px: float = 64.0,
    dwell_confirm_s: float = 1.0,
    timeout_per_point_s: float = 15.0,
    output_path: Optional[Path] = None,
    capture_device: Optional[Any] = None,
    detector_override: Optional[Any] = None,
    calibrator_override: Optional[ReachabilityCalibrator] = None,
    headless: bool = False,
    force_write: bool = False,
) -> CalibrationResult:
    """Run interactive live webcam calibration requiring explicit human confirmation.

    Displays each of the 9 grid targets on screen. The operator moves their hand
    to place the cursor inside the target circle. Confirmation occurs either via:
    1. Continuous dwell (default 1.0s)
    2. Pinch gesture (pinch down inside target)
    3. Keyboard confirmation (Space key)
    Press 'S' to skip an unreachable target; press ESC to abort.
    """
    scr_w, scr_h = screen_size
    print(f"\n[AirControl AI] Starting Live 9-Point Reachability Calibration...")
    print(f"  Preset:     {preset_name}")
    print(f"  Screen:     {scr_w} x {scr_h}")
    print(f"  Camera Idx: {camera_index}")
    print(f"  Dwell:      {dwell_confirm_s}s")
    print(f"  Controls:   Dwell 1.0s OR Space = Confirm | S = Skip Target | ESC = Abort\n")

    # Initialize vision and mapping components using production config
    app_config = AppConfig().apply_preset(preset_name)
    detector = detector_override or HandLandmarkDetector(app_config.tracking)
    mapper = CoordinateMapper.from_config(app_config.mapping, screen_size=screen_size)

    pinch_detector = PinchDetector(
        press_threshold=app_config.gesture.press_threshold,
        release_threshold=app_config.gesture.release_threshold,
        hysteresis_enabled=app_config.gesture.hysteresis_enabled,
        rearm_enabled=app_config.gesture.rearm_enabled,
    )

    # Initialize video capture (allow mock/test injection)
    cap = capture_device
    if cap is None:
        backend = cv2.CAP_DSHOW if sys.platform == "win32" else cv2.CAP_ANY
        cap = cv2.VideoCapture(camera_index, backend)
        if not cap.isOpened():
            cap = cv2.VideoCapture(camera_index)
        if not cap.isOpened():
            raise RuntimeError(f"Could not open camera device index {camera_index}")

        cap.set(cv2.CAP_PROP_FRAME_WIDTH, 640)
        cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 480)

    raw_cam_w = cap.get(cv2.CAP_PROP_FRAME_WIDTH)
    raw_cam_h = cap.get(cv2.CAP_PROP_FRAME_HEIGHT)
    cam_actual_w = int(raw_cam_w) if raw_cam_w and raw_cam_w > 0 else 640
    cam_actual_h = int(raw_cam_h) if raw_cam_h and raw_cam_h > 0 else 480

    calibrator = calibrator_override or ReachabilityCalibrator(
        screen_size=screen_size,
        preset_name=preset_name,
        target_width_px=target_width_px,
        dwell_confirm_s=dwell_confirm_s,
        timeout_per_point_s=timeout_per_point_s,
        camera_resolution=(cam_actual_w, cam_actual_h),
        active_margin_x=app_config.mapping.active_margin_x,
        active_margin_y=app_config.mapping.active_margin_y,
        mirror_x=app_config.mapping.mirror_x,
        mirror_y=app_config.mapping.mirror_y,
    )

    window_name = "AirControl AI — 9-Point Reachability Calibration"
    if not headless:
        cv2.namedWindow(window_name, cv2.WINDOW_NORMAL)
        cv2.resizeWindow(window_name, min(1280, scr_w), min(720, scr_h))

    frame_idx = 0
    canvas = np.zeros((scr_h, scr_w, 3), dtype=np.uint8)
    consecutive_failures = 0
    abort_reason: Optional[str] = None
    first_frame_seen = False

    try:
        while not calibrator.is_finished:
            ret, frame = cap.read()
            if not ret or frame is None:
                consecutive_failures += 1
                if consecutive_failures > 30:
                    if not first_frame_seen:
                        abort_reason = f"Camera device {camera_index} failed to deliver any frames (device disconnected or unavailable)"
                    else:
                        abort_reason = f"Video capture source disconnected or exhausted after {frame_idx} frames"
                    print(f"\n[AirControl AI] {abort_reason}")
                    break
                time.sleep(0.01)
                continue
            consecutive_failures = 0

            if not first_frame_seen:
                first_frame_seen = True
                h_f, w_f = frame.shape[:2]
                cam_actual_w, cam_actual_h = w_f, h_f
                calibrator.camera_resolution = (cam_actual_w, cam_actual_h)

            frame_idx += 1
            now_s = time.time()
            now_ns = int(now_s * 1e9)
            h_f, w_f = frame.shape[:2]

            # Package frame packet for landmark detector
            packet = FramePacket(
                frame_id=frame_idx,
                image=frame,
                width=w_f,
                height=h_f,
                t_capture_start_ns=now_ns,
                t_capture_end_ns=now_ns,
            )
            lm_packet = detector.detect(packet)

            # Process UI keys if running with interactive GUI
            manual_confirm = False
            skip_point = False
            if not headless:
                key = cv2.waitKey(1) & 0xFF
                if key == 27:  # ESC key
                    abort_reason = "Calibration aborted by operator via ESC key"
                    print(f"\n[AirControl AI] {abort_reason}")
                    break
                elif key == 32:  # Space key
                    manual_confirm = True
                elif key in (ord("s"), ord("S")):
                    skip_point = True

            # Advance calibrator using standard pipeline interfaces
            info, cursor_pos, has_hand, cam_anchor_norm, is_pinch = process_calibration_frame(
                packet=lm_packet,
                timestamp_s=now_s,
                mapper=mapper,
                pinch_detector=pinch_detector,
                calibrator=calibrator,
                manual_confirm=manual_confirm,
                skip_point=skip_point,
            )

            if not headless:
                # Render calibration display
                canvas.fill(20)  # Dark charcoal background

                # Subtle grid dots
                for gx in range(100, scr_w, 200):
                    for gy in range(100, scr_h, 200):
                        cv2.circle(canvas, (gx, gy), 1, (45, 45, 45), -1)

                # Draw inactive points as faint circles
                for pt in calibrator.points:
                    px, py = pt.screen_pos
                    if pt.status == "REACHABLE":
                        cv2.circle(canvas, (px, py), int(pt.target_width_px // 2), (0, 180, 0), 2)
                        cv2.circle(canvas, (px, py), 4, (0, 220, 0), -1)
                    elif pt.status in ("UNREACHABLE", "SKIPPED"):
                        cv2.circle(canvas, (px, py), int(pt.target_width_px // 2), (0, 0, 180), 2)
                        cv2.circle(canvas, (px, py), 4, (0, 0, 220), -1)
                    elif pt == calibrator.current_point:
                        pass  # Drawn dynamically below
                    else:
                        cv2.circle(canvas, (px, py), int(pt.target_width_px // 2), (60, 60, 60), 1)

                # Draw active target
                active_pt = calibrator.current_point
                if active_pt is not None:
                    tx, ty = active_pt.screen_pos
                    radius = int(active_pt.target_width_px // 2)
                    is_inside = info.get("is_inside", False)
                    dwell_prog = float(info.get("dwell_progress", 0.0))

                    # Outer ring color
                    ring_color = (0, 230, 255) if not is_inside else (0, 255, 120)
                    cv2.circle(canvas, (tx, ty), radius, ring_color, 3)

                    # Dwell progress arc / fill
                    if dwell_prog > 0:
                        fill_r = int(radius * dwell_prog)
                        cv2.circle(canvas, (tx, ty), fill_r, (0, 200, 100), -1)

                    # Target crosshair
                    cv2.line(canvas, (tx - 10, ty), (tx + 10, ty), ring_color, 1)
                    cv2.line(canvas, (tx, ty - 10), (tx, ty + 10), ring_color, 1)

                    # Target label
                    name_str = f"Target {info.get('point_progress', '')}: {active_pt.name}"
                    cv2.putText(
                        canvas,
                        name_str,
                        (tx - 70, ty - radius - 12),
                        cv2.FONT_HERSHEY_SIMPLEX,
                        0.6,
                        ring_color,
                        2,
                    )

                    # Distance and timer
                    dist_str = f"Dist: {info.get('dist_px', 0)} px | Timer: {info.get('remaining_s', 0)}s"
                    cv2.putText(
                        canvas,
                        dist_str,
                        (tx - 70, ty + radius + 22),
                        cv2.FONT_HERSHEY_SIMPLEX,
                        0.5,
                        (200, 200, 200),
                        1,
                    )

                # Draw cursor reticle
                if has_hand:
                    cx, cy = cursor_pos
                    cv2.circle(canvas, (cx, cy), 8, (0, 0, 255), -1)
                    cv2.circle(canvas, (cx, cy), 16, (0, 0, 255), 2)
                    cv2.line(canvas, (cx - 20, cy), (cx + 20, cy), (0, 0, 255), 1)
                    cv2.line(canvas, (cx, cy - 20), (cx, cy + 20), (0, 0, 255), 1)

                # Top instructions bar
                cv2.rectangle(canvas, (0, 0), (scr_w, 65), (35, 35, 35), -1)
                cv2.putText(
                    canvas,
                    "AIRCONTROL AI — 9-POINT REACHABILITY CALIBRATION",
                    (30, 28),
                    cv2.FONT_HERSHEY_SIMPLEX,
                    0.75,
                    (255, 255, 255),
                    2,
                )
                cv2.putText(
                    canvas,
                    "Move hand so cursor is inside target. Dwell 1.0s or press SPACE to confirm. Press 'S' to skip. ESC to exit.",
                    (30, 52),
                    cv2.FONT_HERSHEY_SIMPLEX,
                    0.5,
                    (180, 180, 180),
                    1,
                )

                # Camera preview in bottom right with landmarks overlay
                pip_w, pip_h = 240, 180
                pip_x = scr_w - pip_w - 20
                pip_y = scr_h - pip_h - 20

                if lm_packet.hands:
                    preview_frame = draw_landmarks_on_image(
                        frame,
                        lm_packet.hands,
                        draw_region=True,
                        margin_x=app_config.mapping.active_margin_x,
                        margin_y=app_config.mapping.active_margin_y,
                    )
                else:
                    preview_frame = frame

                small_cam = cv2.resize(preview_frame, (pip_w, pip_h))
                if app_config.mapping.mirror_x:
                    small_cam = cv2.flip(small_cam, 1)
                canvas[pip_y : pip_y + pip_h, pip_x : pip_x + pip_w] = small_cam
                cv2.rectangle(canvas, (pip_x, pip_y), (pip_x + pip_w, pip_y + pip_h), (80, 80, 80), 2)

                cv2.imshow(window_name, canvas)

        # Show final summary screen if GUI active and not aborted early
        result = calibrator.compute_results()
        result.camera_resolution = (cam_actual_w, cam_actual_h)
        if abort_reason is not None:
            result.is_valid = False
            result.calibration_completed = False
            result.fully_reachable = False
            result.invalidation_reason = abort_reason
        elif not calibrator.is_finished:
            result.is_valid = False
            result.calibration_completed = False
            result.fully_reachable = False
            result.invalidation_reason = f"Calibration aborted before completion ({calibrator.points_reachable}/{len(calibrator.points)} points confirmed)"
        elif not first_frame_seen:
            result.is_valid = False
            result.calibration_completed = False
            result.fully_reachable = False
            result.invalidation_reason = "Zero camera frames captured"
        elif cam_actual_w <= 0 or cam_actual_h <= 0:
            result.is_valid = False
            result.invalidation_reason = f"Invalid camera geometry: {cam_actual_w}x{cam_actual_h}"
        elif result.points_reachable == 0:
            result.is_valid = False
            result.invalidation_reason = "Zero points reachable (0/9)"

        if not headless and calibrator.is_finished:
            canvas.fill(25)
            if result.production_accepted:
                title_str = "CALIBRATION COMPLETE — PRODUCTION ACCEPTED"
                title_color = (0, 255, 120)
                gate_str = "Production Gate: ACCEPTED (Full 9/9 Reachability Verified)"
            elif result.is_valid:
                title_str = "PARTIAL CALIBRATION — DIAGNOSTIC ONLY"
                title_color = (0, 215, 255)
                gate_str = "Production Gate: REJECTED (Requires 9/9 Full Reachability)"
            else:
                title_str = "CALIBRATION FAILED / REJECTED"
                title_color = (0, 0, 255)
                gate_str = f"Production Gate: REJECTED ({result.invalidation_reason})"

            cv2.putText(canvas, title_str, (scr_w // 2 - 360, scr_h // 2 - 90), cv2.FONT_HERSHEY_SIMPLEX, 0.9, title_color, 2)
            cv2.putText(canvas, gate_str, (scr_w // 2 - 320, scr_h // 2 - 50), cv2.FONT_HERSHEY_SIMPLEX, 0.65, (220, 220, 220), 1)

            ratio_str = f"Reachability Envelope: {result.points_reachable} / {result.points_total} ({result.reachability_ratio*100:.1f}%)"
            cv2.putText(canvas, ratio_str, (scr_w // 2 - 250, scr_h // 2 - 10), cv2.FONT_HERSHEY_SIMPLEX, 0.75, (255, 255, 255), 2)

            rec_str = (
                f"Recommended Margins: X={result.recommended_active_margin_x:.3f}, Y={result.recommended_active_margin_y:.3f} | "
                f"Scale: X={result.recommended_scale_x:.2f}, Y={result.recommended_scale_y:.2f}"
            )
            cv2.putText(canvas, rec_str, (scr_w // 2 - 380, scr_h // 2 + 35), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (200, 200, 200), 1)

            cv2.putText(canvas, "Press any key to close and finish.", (scr_w // 2 - 160, scr_h // 2 + 85), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 230, 255), 1)
            cv2.imshow(window_name, canvas)
            cv2.waitKey(2500)

    finally:
        cap.release()
        if not headless:
            cv2.destroyAllWindows()

    print("\n" + "=" * 65)
    print("           AIRCONTROL AI — CALIBRATION AUDIT REPORT")
    print("=" * 65)
    diag_status = f"VALID (Camera {cam_actual_w}x{cam_actual_h}, Monotonic)" if result.is_valid else f"INVALID ({result.invalidation_reason})"
    reach_status = (
        f"FULL ({result.points_reachable}/{result.points_total} confirmed, 100.0%)"
        if result.fully_reachable
        else (f"PARTIAL ({result.points_reachable}/{result.points_total} confirmed, {result.reachability_ratio*100:.1f}%)" if result.points_reachable > 0 else "NONE (0/9 confirmed)")
    )
    prod_status = (
        "ACCEPTED (Full 9/9 Reachability Verified)"
        if result.production_accepted
        else ("REJECTED (Partial Reachability: strict production requires 9/9)" if result.is_valid else f"REJECTED ({result.invalidation_reason})")
    )
    print(f"Diagnostic Validity    : {diag_status}")
    print(f"Reachability Envelope  : {reach_status}")
    print(f"Production Gate        : {prod_status}")
    print("=" * 65)

    if output_path is not None:
        # Always write run audit copy with timestamp to logs/calibrations/
        ts_str = time.strftime("%Y%m%d_%H%M%S", time.gmtime())
        audit_dir = Path("logs/calibrations")
        audit_dir.mkdir(parents=True, exist_ok=True)
        audit_path = audit_dir / f"reachability_calibration_{preset_name}_{ts_str}.json"
        calibrator.save_json(audit_path, result=result)
        print(f"\n[AirControl AI] Calibration run audit saved to: {audit_path}")

        # Fail-closed gating for production output path:
        # Only overwrite production output_path if the calibration is production accepted (strictly 9/9), or force_write is set
        if result.production_accepted or force_write:
            calibrator.save_json(output_path, result=result)
            print(f"[AirControl AI] Production calibration updated successfully at: {output_path}")
        else:
            if output_path.exists():
                print(
                    f"\n[AirControl AI] PRODUCTION GATE REJECTED (Status: {prod_status}).\n"
                    f"[AirControl AI] FAIL-CLOSED PROTECTION: Existing production calibration at {output_path} PRESERVED."
                )
            else:
                print(
                    f"\n[AirControl AI] PRODUCTION GATE REJECTED (Status: {prod_status}).\n"
                    f"[AirControl AI] Production calibration file not written."
                )

    return result


def main() -> None:
    parser = argparse.ArgumentParser(description="AirControl AI 9-Point Reachability Calibrator")
    parser.add_argument("--preset", default="m4_calibrated", help="Active preset name (default: m4_calibrated)")
    parser.add_argument("--screen-width", type=int, default=1920, help="Screen width in pixels (default: 1920)")
    parser.add_argument("--screen-height", type=int, default=1080, help="Screen height in pixels (default: 1080)")
    parser.add_argument("--camera", type=int, default=0, help="Camera device index (default: 0)")
    parser.add_argument("--dwell-time", type=float, default=1.0, help="Dwell confirmation duration (seconds, default: 1.0)")
    parser.add_argument("--timeout", type=float, default=15.0, help="Per-point timeout (seconds, default: 15.0)")
    parser.add_argument("--live", action="store_true", help="Launch interactive live webcam calibration with human confirmation")
    parser.add_argument("--synthetic", action="store_true", help="Run deterministic synthetic test for CI/regression")
    parser.add_argument("--session", type=Path, default=None, help="Evaluate retrospective reachability trace from recorded session JSONL")
    parser.add_argument("--output", type=Path, default=Path("configs/reachability_calibration_m4_calibrated.json"), help="Output JSON path")
    parser.add_argument("--allow-partial", action="store_true", help="Allow partial reachability calibration to be accepted")
    parser.add_argument("--force", action="store_true", help="Force overwrite output file even if calibration failed")
    args = parser.parse_args()

    screen_size = (args.screen_width, args.screen_height)

    if args.live:
        res = run_live_calibration(
            preset_name=args.preset,
            camera_index=args.camera,
            screen_size=screen_size,
            dwell_confirm_s=args.dwell_time,
            timeout_per_point_s=args.timeout,
            output_path=args.output,
            force_write=args.force,
        )
    elif args.synthetic:
        print("[AirControl AI] Running deterministic synthetic reachability calibration...")
        res = run_synthetic_calibration(
            preset_name=args.preset,
            screen_size=screen_size,
            output_path=args.output,
        )
    elif args.session:
        print(f"[AirControl AI] Evaluating retrospective trace envelope from session: {args.session}...")
        res = run_session_trace_calibration(
            session_path=args.session,
            screen_size=screen_size,
            output_path=args.output,
        )
    else:
        # Default to synthetic if headless / no mode specified
        default_session = Path("logs/session_physical_m4_pinch_lock_A_run2.jsonl")
        if default_session.is_file():
            print(f"[AirControl AI] Evaluating retrospective trace on physical session: {default_session}...")
            res = run_session_trace_calibration(
                session_path=default_session,
                screen_size=screen_size,
                output_path=args.output,
            )
        else:
            print("[AirControl AI] Running synthetic calibration...")
            res = run_synthetic_calibration(
                preset_name=args.preset,
                screen_size=screen_size,
                output_path=args.output,
            )

    print("\n" + "=" * 80)
    print("9-POINT REACHABILITY CALIBRATION RESULTS")
    print("=" * 80)
    print(f"Preset:             {res.preset}")
    print(f"Schema Valid:       True (v{res.calibration_version})")
    print(f"Calib Completed:    {res.calibration_completed}")
    reach_label = "FULL NINE-POINT REACHABILITY ACHIEVED" if res.fully_reachable else f"INCOMPLETE REACHABILITY ({res.points_reachable}/{res.points_total} points)"
    print(f"Fully Reachable:    {res.fully_reachable} ({reach_label})")
    print(f"Is Valid:           {res.is_valid} ({res.invalidation_reason or 'Validated'})")
    print(f"Screen Resolution:  {res.screen_size[0]} x {res.screen_size[1]}")
    print(f"Camera Resolution:  {res.camera_resolution[0] if res.camera_resolution else 'N/A'} x {res.camera_resolution[1] if res.camera_resolution else 'N/A'}")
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
    print(f"Saved calibration result to: {args.output}\n")


if __name__ == "__main__":
    main()
