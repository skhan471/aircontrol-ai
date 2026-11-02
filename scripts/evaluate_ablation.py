"""Comprehensive offline ablation evaluation harness for AirControl AI Milestone 3.

Evaluates all 5 presets:
1. baseline_raw: Unfiltered, INDEX_TIP anchor, no latch, no hysteresis.
2. m2_default: Unfiltered, INDEX_MCP anchor, target latching, hysteresis.
3. m3_fixed: Fixed-cutoff low-pass smoothing (fc=1.5Hz), INDEX_MCP anchor, no latch.
4. m3_one_euro: Adaptive One Euro filter (fc=1.0Hz, beta=0.005), INDEX_MCP anchor, no latch.
5. m3_pinch_aware: Adaptive One Euro filter (fc=1.0Hz, beta=0.005), INDEX_MCP anchor, pinch-aware stabilization + target latch.

Executes both:
A. Synthetic benchmark sequences with known mathematical ground truth.
B. Real physical-camera session playback (observational comparisons on real human tracking).
"""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
import time
from typing import Any, Dict, List, Optional, Tuple
import numpy as np

from aircontrol.control.coordinator import ControlCoordinator
from aircontrol.control.dispatcher import ActionDispatcher, ActionEvent
from aircontrol.control.filter import FixedLowPassFilter2D, OneEuroFilter2D
from aircontrol.control.mapping import CoordinateMapper
from aircontrol.control.mock import MockActionBackend
from aircontrol.core.config import AppConfig
from aircontrol.core.logger import configure_logging, get_logger
from aircontrol.core.types import (
    ControlState,
    HandLandmarks,
    LANDMARK_NAMES,
    LandmarkPacket,
    LandmarkPoint,
    Point3D,
)
from aircontrol.gestures.dwell import DwellDetector
from aircontrol.gestures.pinch import PinchDetector, PinchEvent
from aircontrol.gestures.scroll import ScrollDetector
from aircontrol.intent.classifier import RuleBasedIntentClassifier
from aircontrol.recording.session import SessionRecorder

logger = get_logger("evaluate_ablation")

PRESETS = ["baseline_raw", "m2_default", "m3_fixed", "m3_one_euro", "m3_pinch_aware"]


def create_pipeline_for_preset(
    preset_name: str,
    screen_size: Tuple[int, int] = (1920, 1080),
    arm_control: bool = True,
) -> Tuple[ActionDispatcher, ControlCoordinator, MockActionBackend]:
    """Instantiate a fully configured ActionDispatcher for a given preset."""
    config = AppConfig.from_preset(preset_name)
    backend = MockActionBackend(screen_size=screen_size)
    init_state = ControlState.ACTIVE_CONTROL if arm_control else ControlState.DISABLED
    coordinator = ControlCoordinator(
        backend=backend,
        initial_state=init_state,
        grace_period_s=config.safety.tracking_loss_grace_ms / 1000.0,
        reacquisition_hold_s=config.safety.reacquisition_open_ms / 1000.0,
    )
    mapper = CoordinateMapper(
        screen_size=screen_size,
        anchor=config.mapping.anchor,
        active_margin_x=config.mapping.active_margin_x,
        active_margin_y=config.mapping.active_margin_y,
        mirror_x=config.mapping.mirror_x,
        mirror_y=config.mapping.mirror_y,
        precision_gain_enabled=config.mapping.precision_gain_enabled,
        fine_speed_threshold_px_s=config.mapping.fine_speed_threshold_px_s,
        fine_gain=config.mapping.fine_gain,
        ballistic_gain=config.mapping.ballistic_gain,
        calibration_offset_x=config.mapping.calibration_offset_x,
        calibration_offset_y=config.mapping.calibration_offset_y,
        calibration_scale_x=config.mapping.calibration_scale_x,
        calibration_scale_y=config.mapping.calibration_scale_y,
    )
    pinch_detector = PinchDetector(
        press_threshold=config.gesture.press_threshold,
        release_threshold=config.gesture.release_threshold,
        hysteresis_enabled=config.gesture.hysteresis_enabled,
        rearm_enabled=config.gesture.rearm_enabled,
    )
    scroll_detector = ScrollDetector(scroll_threshold=config.gesture.scroll_threshold)

    filter_inst: Optional[OneEuroFilter2D] = None
    if config.filters.filter_type == "one_euro":
        filter_inst = OneEuroFilter2D(
            fc_min=config.filters.fc_min,
            beta=config.filters.beta,
            d_cutoff=config.filters.d_cutoff,
            max_gap_s=config.filters.max_gap_s,
            pinch_stabilization=config.filters.pinch_stabilization,
        )
    elif config.filters.filter_type == "fixed":
        filter_inst = FixedLowPassFilter2D(
            cutoff_hz=config.filters.fc_min,
            max_gap_s=config.filters.max_gap_s,
        )

    intent_inst = RuleBasedIntentClassifier(config=config.intent) if config.intent.enabled else None
    dwell_inst = DwellDetector(config=config.dwell) if config.dwell.enabled else None

    is_frozen_m3 = (preset_name in ("baseline_raw", "m2_default", "m3_fixed", "m3_one_euro", "m3_pinch_aware"))
    dispatcher = ActionDispatcher(
        backend=backend,
        coordinator=coordinator,
        mapper=mapper,
        pinch_detector=pinch_detector,
        scroll_detector=scroll_detector,
        filter=filter_inst,
        latch_enabled=config.gesture.latch_enabled,
        latch_radius_px=config.gesture.latch_radius_px,
        latch_timeout_s=config.gesture.latch_timeout_s,
        intent_classifier=intent_inst,
        dwell_detector=dwell_inst,
        pinch_lock_enabled=config.gesture.pinch_lock_enabled,
        pinch_lock_history_s=config.gesture.pinch_lock_history_s,
        pinch_lock_radius_px=config.gesture.pinch_lock_radius_px,
        pinch_lock_timeout_s=config.gesture.pinch_lock_timeout_s,
        pre_pinch_stabilization_max_speed_px_s=None if is_frozen_m3 else 700.0,
        pinch_precedence_over_scroll=not is_frozen_m3,
    )
    return dispatcher, coordinator, backend


def make_synthetic_packet(
    frame_id: int,
    anchor_x: float,
    anchor_y: float,
    pinch_dist: float = 0.50,
    has_hand: bool = True,
    timestamp_ns: int = 0,
) -> LandmarkPacket:
    """Generate a synthetic LandmarkPacket with parameterized anchor position and pinch separation."""
    if not has_hand:
        dummy_img = np.zeros((480, 640, 3), dtype=np.uint8)
        return LandmarkPacket(
            frame_id=frame_id,
            t_capture_start_ns=timestamp_ns,
            t_capture_end_ns=timestamp_ns,
            t_infer_start_ns=timestamp_ns,
            t_infer_end_ns=timestamp_ns,
            image=dummy_img,
            hands=[],
            width=640,
            height=480,
        )

    lms: List[LandmarkPoint] = []
    palm_scale = 0.20
    for i in range(21):
        name = LANDMARK_NAMES[i] if i < len(LANDMARK_NAMES) else f"LANDMARK_{i}"
        lx, ly = anchor_x, anchor_y
        if i == 0:  # Wrist
            lx = anchor_x
            ly = anchor_y + palm_scale
        elif i == 9:  # Middle MCP
            lx = anchor_x
            ly = anchor_y
        elif i == 5:  # Index MCP
            lx = anchor_x - 0.02
            ly = anchor_y
        elif i == 4:  # Thumb tip
            lx = anchor_x - (pinch_dist * palm_scale * 0.5)
            ly = anchor_y - 0.03
        elif i == 8:  # Index tip
            lx = anchor_x + (pinch_dist * palm_scale * 0.5)
            ly = anchor_y - 0.03
        lms.append(LandmarkPoint(index=i, name=name, x=lx, y=ly, z=0.0, visibility=1.0, presence=1.0))

    hand = HandLandmarks(handedness="Right", score=0.99, landmarks=lms)
    dummy_img = np.zeros((480, 640, 3), dtype=np.uint8)
    return LandmarkPacket(
        frame_id=frame_id,
        t_capture_start_ns=timestamp_ns,
        t_capture_end_ns=timestamp_ns,
        t_infer_start_ns=timestamp_ns,
        t_infer_end_ns=timestamp_ns,
        image=dummy_img,
        hands=[hand],
        width=640,
        height=480,
    )


# ---------------------------------------------------------------------------
# SYNTHETIC BENCHMARK EXPERIMENTS
# ---------------------------------------------------------------------------

def benchmark_synthetic_stationary_jitter(
    n_frames: int = 300,
    fps: float = 30.0,
    noise_sigma: float = 0.005,
    seed: int = 42,
) -> Dict[str, Dict[str, float]]:
    """Evaluate stationary cursor jitter (RMS and P95 displacement) across presets."""
    np.random.seed(seed)
    dt = 1.0 / fps
    results = {}

    # True constant center
    center_x, center_y = 0.5, 0.5
    noise = np.random.normal(loc=0.0, scale=noise_sigma, size=(n_frames, 2))

    for preset in PRESETS:
        dispatcher, _, _ = create_pipeline_for_preset(preset)
        cursor_positions = []
        raw_positions = []
        overhead_us_list = []

        for i in range(n_frames):
            t_sec = i * dt
            t_ns = int(t_sec * 1e9)
            px = float(center_x + noise[i, 0])
            py = float(center_y + noise[i, 1])
            packet = make_synthetic_packet(i, px, py, pinch_dist=0.50, timestamp_ns=t_ns)

            t0 = time.perf_counter_ns()
            evt = dispatcher.process_frame(packet, timestamp_s=t_sec)
            t1 = time.perf_counter_ns()

            cursor_positions.append(evt.cursor_pos)
            raw_positions.append(evt.raw_screen_pos)
            overhead_us_list.append((t1 - t0) / 1000.0)

        # Discard 30 warm-up frames
        c_arr = np.array(cursor_positions[30:], dtype=float)
        mean_c = np.mean(c_arr, axis=0)
        disp = np.linalg.norm(c_arr - mean_c, axis=1)

        rms_jitter = float(np.sqrt(np.mean(disp ** 2)))
        p95_jitter = float(np.percentile(disp, 95))
        max_jitter = float(np.max(disp))
        avg_overhead = float(np.mean(overhead_us_list[30:]))

        results[preset] = {
            "rms_jitter_px": round(rms_jitter, 2),
            "p95_jitter_px": round(p95_jitter, 2),
            "max_jitter_px": round(max_jitter, 2),
            "overhead_us": round(avg_overhead, 2),
        }
    return results


def benchmark_synthetic_step_and_delay(
    fps: float = 30.0,
) -> Dict[str, Dict[str, float]]:
    """Evaluate step response delay, rise time, and overshoot."""
    dt = 1.0 / fps
    n_frames = 100
    step_frame = 20
    results = {}

    for preset in PRESETS:
        dispatcher, _, _ = create_pipeline_for_preset(preset)
        dispatched_x = []
        raw_x = []

        for i in range(n_frames):
            t_sec = i * dt
            t_ns = int(t_sec * 1e9)
            x_norm = 0.30 if i < step_frame else 0.70
            packet = make_synthetic_packet(i, x_norm, 0.50, pinch_dist=0.50, timestamp_ns=t_ns)
            evt = dispatcher.process_frame(packet, timestamp_s=t_sec)
            dispatched_x.append(evt.cursor_pos[0])
            raw_x.append(evt.raw_screen_pos[0])

        x_start = dispatched_x[step_frame - 1]
        x_target = raw_x[-1]
        x_diff = x_target - x_start

        # Rise time: time in ms to reach 90% of target position
        rise_time_ms = 0.0
        overshoot_px = 0.0

        target_90 = x_start + 0.90 * x_diff
        for i in range(step_frame, n_frames):
            curr = dispatched_x[i]
            # Check for overshoot
            if (x_diff > 0 and curr > x_target) or (x_diff < 0 and curr < x_target):
                overshoot_px = max(overshoot_px, abs(curr - x_target))

            if (x_diff > 0 and curr >= target_90) or (x_diff < 0 and curr <= target_90):
                rise_time_ms = (i - step_frame) * dt * 1000.0
                break

        results[preset] = {
            "rise_time_90_ms": round(rise_time_ms, 1),
            "overshoot_px": round(overshoot_px, 1),
        }
    return results


def benchmark_synthetic_ramp_smoothness(
    n_frames: int = 150,
    fps: float = 30.0,
    noise_sigma: float = 0.003,
    seed: int = 123,
) -> Dict[str, Dict[str, float]]:
    """Evaluate trajectory smoothness (second-derivative roughness) during constant velocity motion."""
    np.random.seed(seed)
    dt = 1.0 / fps
    results = {}

    # Motion from x=0.25 to x=0.75 across 150 frames
    t_vals = np.linspace(0.25, 0.75, n_frames)
    noise = np.random.normal(loc=0.0, scale=noise_sigma, size=(n_frames, 2))

    for preset in PRESETS:
        dispatcher, _, _ = create_pipeline_for_preset(preset)
        traj = []
        raw_traj = []

        for i in range(n_frames):
            t_sec = i * dt
            t_ns = int(t_sec * 1e9)
            px = float(t_vals[i] + noise[i, 0])
            py = float(0.50 + noise[i, 1])
            packet = make_synthetic_packet(i, px, py, pinch_dist=0.50, timestamp_ns=t_ns)
            evt = dispatcher.process_frame(packet, timestamp_s=t_sec)
            traj.append(evt.cursor_pos)
            raw_traj.append(evt.raw_screen_pos)

        arr = np.array(traj[20:], dtype=float)
        # Acceleration / jerk metric (second differences)
        accel = np.diff(arr, n=2, axis=0)
        roughness = float(np.sqrt(np.mean(np.sum(accel ** 2, axis=1))))

        results[preset] = {
            "roughness_jerk": round(roughness, 2),
        }
    return results


def benchmark_synthetic_pinch_latching(
    fps: float = 30.0,
) -> Dict[str, Dict[str, float]]:
    """Evaluate target slip during pinch onset and release."""
    dt = 1.0 / fps
    n_frames = 60
    # Frames 0..20: hover at target (0.5, 0.5)
    # Frames 20..35: pinch down with realistic finger-closure twitch (+/-10px)
    # Frames 35..45: pinch hold
    # Frames 45..60: pinch release
    results = {}

    for preset in PRESETS:
        dispatcher, _, _ = create_pipeline_for_preset(preset)
        target_pos = None
        latched_pos = None
        displacements_during_click = []

        for i in range(n_frames):
            t_sec = i * dt
            t_ns = int(t_sec * 1e9)

            if i < 20:
                p_dist = 0.50
                twitch_x, twitch_y = 0.0, 0.0
            elif i < 35:
                # Pinch approaching threshold with involuntary finger twitch
                p_dist = 0.50 - ((i - 20) / 15.0) * 0.35  # Drops from 0.50 to 0.15
                twitch_x = (0.005 if i % 2 == 0 else -0.005)
                twitch_y = (0.004 if i % 3 == 0 else -0.004)
            elif i < 45:
                p_dist = 0.15
                twitch_x, twitch_y = 0.002, -0.002
            else:
                p_dist = 0.15 + ((i - 45) / 15.0) * 0.35
                twitch_x, twitch_y = 0.0, 0.0

            packet = make_synthetic_packet(
                i,
                0.50 + twitch_x,
                0.50 + twitch_y,
                pinch_dist=p_dist,
                timestamp_ns=t_ns,
            )
            evt = dispatcher.process_frame(packet, timestamp_s=t_sec)

            if evt.pinch_event == PinchEvent.PINCH_DOWN:
                target_pos = evt.cursor_pos
            elif evt.pinch_event == PinchEvent.PINCH_HOLD and target_pos is not None:
                d = math.hypot(evt.cursor_pos[0] - target_pos[0], evt.cursor_pos[1] - target_pos[1])
                displacements_during_click.append(d)
            elif evt.pinch_event == PinchEvent.PINCH_UP and target_pos is not None:
                d = math.hypot(evt.cursor_pos[0] - target_pos[0], evt.cursor_pos[1] - target_pos[1])
                displacements_during_click.append(d)

        max_slip = float(np.max(displacements_during_click)) if displacements_during_click else 0.0
        mean_slip = float(np.mean(displacements_during_click)) if displacements_during_click else 0.0

        results[preset] = {
            "mean_pinch_slip_px": round(mean_slip, 2),
            "max_pinch_slip_px": round(max_slip, 2),
        }
    return results


# ---------------------------------------------------------------------------
# PHYSICAL SESSION PLAYBACK COMPARISON
# ---------------------------------------------------------------------------

def extract_hold_still_mask(
    frame_records: List[Dict[str, Any]],
    events: List[Dict[str, Any]],
) -> np.ndarray:
    """Extract boolean frame mask for explicitly labelled HOLD_STILL trials.

    Does NOT use raw speed thresholds. Relies exclusively on human-task protocol
    ground-truth annotations (frame 'task_info' or 'task_event' trial intervals).
    """
    n = len(frame_records)
    mask = np.zeros(n, dtype=bool)
    if n == 0:
        return mask

    # Collect explicit HOLD_STILL intervals from task_event records if present
    intervals: List[Tuple[float, float]] = []
    open_start: Optional[float] = None
    for ev in events:
        if ev.get("type") == "task_event" and ev.get("task_name") == "HOLD_STILL":
            sub = ev.get("event_subtype")
            ts_s = ev.get("timestamp_s")
            if ts_s is None and ev.get("timestamp_ns"):
                ts_s = float(ev["timestamp_ns"]) / 1e9
            if sub == "trial_start" and ts_s is not None:
                open_start = float(ts_s)
            elif sub == "trial_end" and ts_s is not None and open_start is not None:
                intervals.append((open_start, float(ts_s)))
                open_start = None

    for idx, f_rec in enumerate(frame_records):
        t_info = f_rec.get("task_info")
        if isinstance(t_info, dict) and t_info.get("task_name") == "HOLD_STILL":
            mask[idx] = True
            continue
        if intervals:
            ts_dict = f_rec.get("timestamps", {})
            f_ts_ns = ts_dict.get("dispatch_end_ns") or ts_dict.get("capture_end_ns") or 0
            f_ts_s = (f_ts_ns / 1e9) if f_ts_ns > 0 else 0.0
            for t0, t1 in intervals:
                if t0 <= f_ts_s <= t1:
                    mask[idx] = True
                    break

    return mask


def benchmark_physical_session(
    session_path: Path,
) -> Dict[str, Dict[str, Any]]:
    """Replay recorded physical camera session across all presets and compute comparative metrics."""
    header, frame_records, events = SessionRecorder.load_jsonl(session_path)
    state_events = sorted([e for e in events if e.get("type") == "state_transition"], key=lambda x: x.get("timestamp_ns", 0))

    res = header.get("camera_resolution", [640, 480])
    cam_w, cam_h = int(res[0]), int(res[1])
    total_frames = len(frame_records)

    preset_traces: Dict[str, Dict[str, Any]] = {}

    for preset in PRESETS:
        dispatcher, coordinator, backend = create_pipeline_for_preset(preset)
        event_idx = 0

        cursor_coords: List[Tuple[int, int]] = []
        raw_coords: List[Tuple[int, int]] = []
        tracked_flags: List[bool] = []
        timestamps_s: List[float] = []
        update_times_us: List[float] = []
        gestures: List[str] = []
        pinch_events: List[PinchEvent] = []

        for f_rec in frame_records:
            # Reconstruct packet
            ts_dict = f_rec.get("timestamps", {})
            f_ts_ns = ts_dict.get("dispatch_end_ns") or ts_dict.get("capture_end_ns") or 0
            f_ts_s = (f_ts_ns / 1e9) if f_ts_ns > 0 else 0.0

            # Replay state events
            while event_idx < len(state_events) and f_ts_ns > 0 and state_events[event_idx].get("timestamp_ns", 0) <= f_ts_ns:
                ev = state_events[event_idx]
                trig = ev.get("trigger", "")
                reason = ev.get("reason", "")
                new_st = ev.get("new_state", "")
                if trig in ("ui_arm_button", "arm_control") or new_st == "ACTIVE_CONTROL":
                    coordinator.arm_control(trigger=trig, reason=reason)
                elif trig in ("ui_estop_button", "emergency_stop") or new_st == "EMERGENCY_STOP":
                    coordinator.emergency_stop(trigger=trig, reason=reason)
                elif trig in ("user_reset", "reset_requested"):
                    coordinator.reset_emergency_stop(trigger=trig, reason=reason)
                elif trig in ("ui_disarm_button", "disarm_control", "shutdown") or new_st == "DISABLED":
                    coordinator.disarm_control(trigger=trig, reason=reason)
                event_idx += 1

            # Build packet
            has_tracking = f_rec.get("has_tracking", False)
            hands = []
            if has_tracking and f_rec.get("landmarks_2d"):
                raw_2d = f_rec["landmarks_2d"]
                lms = [
                    LandmarkPoint(
                        index=i,
                        name=LANDMARK_NAMES[i] if i < len(LANDMARK_NAMES) else f"LM_{i}",
                        x=p[0],
                        y=p[1],
                        z=p[2],
                        visibility=p[3] if len(p) > 3 else None,
                        presence=p[4] if len(p) > 4 else None,
                    )
                    for i, p in enumerate(raw_2d)
                ]
                hands.append(HandLandmarks(handedness=f_rec.get("handedness", "Right") or "Right", score=f_rec.get("confidence", 1.0) or 1.0, landmarks=lms))

            dummy_img = np.zeros((cam_h, cam_w, 3), dtype=np.uint8)
            packet = LandmarkPacket(
                frame_id=f_rec.get("frame_id", 0),
                t_capture_start_ns=ts_dict.get("capture_start_ns", 0),
                t_capture_end_ns=ts_dict.get("capture_end_ns", 0),
                t_infer_start_ns=ts_dict.get("infer_start_ns", 0),
                t_infer_end_ns=ts_dict.get("infer_end_ns", 0),
                image=dummy_img,
                hands=hands,
                width=cam_w,
                height=cam_h,
            )

            t0 = time.perf_counter_ns()
            evt = dispatcher.process_frame(packet, timestamp_s=f_ts_s if f_ts_ns > 0 else None)
            t1 = time.perf_counter_ns()

            cursor_coords.append(evt.cursor_pos)
            raw_coords.append(evt.raw_screen_pos)
            tracked_flags.append(has_tracking)
            timestamps_s.append(f_ts_s)
            update_times_us.append((t1 - t0) / 1000.0)
            gestures.append(evt.gesture_name)
            pinch_events.append(evt.pinch_event)

        preset_traces[preset] = {
            "cursor": np.array(cursor_coords, dtype=float),
            "raw": np.array(raw_coords, dtype=float),
            "tracked": np.array(tracked_flags, dtype=bool),
            "t": np.array(timestamps_s, dtype=float),
            "update_times_us": update_times_us,
            "gestures": gestures,
            "pinch_events": pinch_events,
        }

    # Build common reference masks so all presets are evaluated on identical frames.
    # Step 0.6: Primary stationary jitter is calculated ONLY from explicitly labelled HOLD_STILL trials,
    # never from raw-speed-threshold heuristics.
    ref_tracked = preset_traces["m2_default"]["tracked"]
    both_tracked = ref_tracked[:-1] & ref_tracked[1:]
    hold_still_frame_mask = extract_hold_still_mask(frame_records, events)
    common_still_mask = (
        both_tracked & hold_still_frame_mask[:-1] & hold_still_frame_mask[1:]
        if len(hold_still_frame_mask) >= 2
        else np.zeros_like(both_tracked, dtype=bool)
    )
    has_hold_still_trials = bool(np.any(common_still_mask))

    # Contiguous tracked triplets mask for second-derivative acceleration roughness (avoids tracking-loss (0,0) jumps)
    contiguous_triplets_mask = ref_tracked[:-2] & ref_tracked[1:-1] & ref_tracked[2:]

    results: Dict[str, Dict[str, Any]] = {}
    for preset in PRESETS:
        tr = preset_traces[preset]
        c_arr = tr["cursor"]
        r_arr = tr["raw"]
        t_arr = tr["t"]
        p_evts = tr["pinch_events"]
        gestures = tr["gestures"]

        c_diffs = np.linalg.norm(np.diff(c_arr, axis=0), axis=1)
        still_diffs = c_diffs[common_still_mask] if has_hold_still_trials else np.array([], dtype=float)

        accel = np.diff(c_arr, n=2, axis=0)
        accel_mags = np.linalg.norm(accel, axis=1)
        tracked_accel_mags = accel_mags[contiguous_triplets_mask] if np.any(contiguous_triplets_mask) else accel_mags

        rms_still: Optional[float] = round(float(np.sqrt(np.mean(still_diffs ** 2))), 2) if len(still_diffs) > 0 else None
        p95_still: Optional[float] = round(float(np.percentile(still_diffs, 95)), 2) if len(still_diffs) > 0 else None
        roughness = float(np.sqrt(np.mean(tracked_accel_mags ** 2))) if len(tracked_accel_mags) > 0 else 0.0
        avg_overhead = float(np.mean(tr["update_times_us"]))

        # Separate pinch-onset click slip (dt <= 200ms, raw hand displacement <= 35px) from full-hold drag displacement
        onset_slips: List[float] = []
        full_hold_disps: List[float] = []
        down_idx: Optional[int] = None
        for i, pe in enumerate(p_evts):
            if pe == PinchEvent.PINCH_DOWN:
                down_idx = i
            elif pe in (PinchEvent.PINCH_HOLD, PinchEvent.PINCH_UP) and down_idx is not None:
                dt = t_arr[i] - t_arr[down_idx]
                raw_disp = math.hypot(r_arr[i, 0] - r_arr[down_idx, 0], r_arr[i, 1] - r_arr[down_idx, 1])
                cur_disp = math.hypot(c_arr[i, 0] - c_arr[down_idx, 0], c_arr[i, 1] - c_arr[down_idx, 1])
                full_hold_disps.append(cur_disp)
                if dt <= 0.20 and raw_disp <= 35.0:
                    onset_slips.append(cur_disp)
                if pe == PinchEvent.PINCH_UP:
                    down_idx = None

        onset_slip_mean = float(np.mean(onset_slips)) if onset_slips else 0.0
        onset_slip_max = float(np.max(onset_slips)) if onset_slips else 0.0
        hold_disp_p95 = float(np.percentile(full_hold_disps, 95)) if full_hold_disps else 0.0

        results[preset] = {
            "total_frames": total_frames,
            "stationary_source": "EXPLICIT_HOLD_STILL_TRIALS" if has_hold_still_trials else "NO_HOLD_STILL_TRIALS",
            "stationary_pairs_evaluated": int(np.sum(common_still_mask)),
            "still_displacement_rms_px": rms_still,
            "still_displacement_p95_px": p95_still,
            "trajectory_roughness": round(roughness, 2),
            "pinch_onset_slip_mean_px": round(onset_slip_mean, 2),
            "pinch_onset_slip_max_px": round(onset_slip_max, 2),
            "pinch_hold_disp_p95_px": round(hold_disp_p95, 2),
            "filter_overhead_us": round(avg_overhead, 2),
            "clicks_dispatched": sum(1 for g in gestures if g == "PINCH_CLICK"),
            "latches_dispatched": sum(1 for g in gestures if g == "PINCH_LATCH"),
            "drags_dispatched": sum(1 for g in gestures if g == "PINCH_DRAG"),
        }
    return results


def main() -> int:
    parser = argparse.ArgumentParser(description="AirControl AI Milestone 3 Ablation Evaluation Harness")
    parser.add_argument(
        "--session-path",
        "--session",
        dest="session_path",
        type=Path,
        default=Path("logs/session_20261019_140913.jsonl"),
        help="Path to real physical camera session recording for observational study",
    )
    parser.add_argument(
        "--m3-session-path",
        type=Path,
        default=Path("logs/session_20261020_144134.jsonl"),
        help="Optional path to Milestone 3 physical camera session recording",
    )
    parser.add_argument(
        "--output",
        "--summary-out",
        dest="output",
        type=Path,
        default=Path("logs/ablation_evaluation_results.json"),
        help="Path to save comprehensive JSON ablation report",
    )
    args = parser.parse_args()
    configure_logging()

    print("\n" + "=" * 80)
    print("      AIRCONTROL AI — MILESTONE 3: QUANTITATIVE ABLATION EVALUATION")
    print("=" * 80)

    # 1. Run Synthetic Benchmarks
    print("\n[1/4] Running Synthetic Stationary Jitter Benchmark (300 frames, 30 FPS)...")
    jitter_res = benchmark_synthetic_stationary_jitter()

    print("[2/4] Running Synthetic Step Response & Movement Delay Benchmark...")
    step_res = benchmark_synthetic_step_and_delay()

    print("[3/4] Running Synthetic Trajectory Smoothness & Pinch Latching Benchmarks...")
    ramp_res = benchmark_synthetic_ramp_smoothness()
    latch_res = benchmark_synthetic_pinch_latching()

    # 2. Run Physical Session Replay
    physical_res: Dict[str, Any] = {}
    if args.session_path.is_file():
        print(f"[4/4] Running Observational Evaluation on Physical Session: {args.session_path.name}...")
        physical_res = benchmark_physical_session(args.session_path)
    else:
        logger.warning(f"Physical session file {args.session_path} not found. Skipping physical playback.")

    m3_physical_res: Dict[str, Any] = {}
    if args.m3_session_path.is_file() and args.m3_session_path != args.session_path:
        print(f"[4b/4] Running Observational Evaluation on M3 Physical Session: {args.m3_session_path.name}...")
        m3_physical_res = benchmark_physical_session(args.m3_session_path)

    # Aggregate Full Report
    full_report: Dict[str, Any] = {
        "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
        "presets_evaluated": PRESETS,
        "synthetic_benchmarks": {
            "stationary_jitter": jitter_res,
            "step_and_delay": step_res,
            "trajectory_smoothness": ramp_res,
            "pinch_latching": latch_res,
        },
        "physical_session_benchmarks": physical_res,
        "m3_physical_session_benchmarks": m3_physical_res,
    }

    # Print Formatted Comparison Table
    print("\n" + "=" * 80)
    print("                 SYNTHETIC BENCHMARK COMPARISON TABLE")
    print("=" * 80)
    header_str = f"{'Configuration':<18} | {'Jitter RMS':<11} | {'Jitter P95':<11} | {'Rise Time':<10} | {'Roughness':<10} | {'Pinch Slip':<10} | {'Overhead':<9}"
    print(header_str)
    print("-" * len(header_str))

    for p in PRESETS:
        j = jitter_res[p]
        s = step_res[p]
        r = ramp_res[p]
        l = latch_res[p]
        row = (
            f"{p:<18} | "
            f"{j['rms_jitter_px']:>9.2f}px | "
            f"{j['p95_jitter_px']:>9.2f}px | "
            f"{s['rise_time_90_ms']:>8.1f}ms | "
            f"{r['roughness_jerk']:>10.2f} | "
            f"{l['max_pinch_slip_px']:>8.2f}px | "
            f"{j['overhead_us']:>7.2f}µs"
        )
        print(row)
    print("=" * 80)

    for label, p_dict in [
        (f"M2 PHYSICAL SESSION ({args.session_path.name})", physical_res),
        (f"M3 PHYSICAL SESSION ({args.m3_session_path.name})", m3_physical_res),
    ]:
        if p_dict:
            print("\n" + "=" * 92)
            print(f"      PHYSICAL CAMERA OBSERVATIONAL COMPARISON TABLE — {label}")
            print("=" * 92)
            phys_header = f"{'Configuration':<16} | {'Still RMS':<10} | {'Still P95':<10} | {'Roughness':<10} | {'Onset Slip':<11} | {'Clicks':<6} | {'Latches':<7} | {'Drags':<6}"
            print(phys_header)
            print("-" * len(phys_header))
            for p in PRESETS:
                pr = p_dict[p]
                s_rms = f"{pr['still_displacement_rms_px']:>8.2f}px" if pr["still_displacement_rms_px"] is not None else "       N/A"
                s_p95 = f"{pr['still_displacement_p95_px']:>8.2f}px" if pr["still_displacement_p95_px"] is not None else "       N/A"
                p_row = (
                    f"{p:<16} | "
                    f"{s_rms} | "
                    f"{s_p95} | "
                    f"{pr['trajectory_roughness']:>10.2f} | "
                    f"{pr['pinch_onset_slip_mean_px']:>9.2f}px | "
                    f"{pr['clicks_dispatched']:>6} | "
                    f"{pr['latches_dispatched']:>7} | "
                    f"{pr['drags_dispatched']:>6}"
                )
                print(p_row)
            print("=" * 92)

    # Export to JSON
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        with open(args.output, "w", encoding="utf-8") as f:
            json.dump(full_report, f, indent=2)
        print(f"\n[OK] Full quantitative ablation report exported to: {args.output}")

    return 0


if __name__ == "__main__":
    main()
