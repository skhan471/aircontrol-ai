"""Milestone 2.1 Performance, Action Latency, and Gesture Evaluation Benchmark.

Implements Sections F & G requirements:
- 30-frame warm-up discarding
- 1000-frame evaluation
- Rigorous latency metric definitions (pipeline_ms, inference_ms, frame_read_wait_ms, queue_wait_ms)
- Sustained processed FPS vs camera acquisition FPS
- Separation of inference latency for frames with hands vs without hands
- Hand detection percentage validation (>= 80% required for live runs)
- Camera property readbacks (resolution, FPS, FOURCC, exposure)
- Synthetic Tremor Sanity Test (sweep over sigma in [0.01, 0.20])
"""

import argparse
import json
import os
from pathlib import Path
import platform
import sys
import time
from typing import Any, Dict, List, Optional

import cv2
import mediapipe as mp
import numpy as np
import pydantic
import PySide6

from aircontrol.control.coordinator import ControlCoordinator
from aircontrol.control.dispatcher import ActionDispatcher
from aircontrol.control.mapping import CoordinateMapper
from aircontrol.control.mock import MockActionBackend
from aircontrol.core.config import AppConfig
from aircontrol.core.logger import configure_logging, get_logger
from aircontrol.core.queue import DropOldestQueue
from aircontrol.core.types import (
    ControlState,
    FramePacket,
    HandLandmarks,
    LANDMARK_NAMES,
    LandmarkPacket,
    LandmarkPoint,
)
from aircontrol.gestures.pinch import PinchDetector, PinchEvent
from aircontrol.recording.session import SessionRecorder
from aircontrol.vision.camera import VideoCaptureThread
from aircontrol.vision.detector import HandLandmarkDetector

logger = get_logger("benchmark")


def benchmark_action_latency(iterations: int = 2000, preset: str = "m2_default") -> Dict[str, Any]:
    """Measure software execution latency for coordinate mapping, gesture recognition, and dispatching.

    Excludes camera capture and vision inference.
    """
    config = AppConfig.from_preset(preset)
    backend = MockActionBackend(screen_size=(1920, 1080))
    coordinator = ControlCoordinator(
        backend=backend,
        initial_state=ControlState.ACTIVE_CONTROL,
        safety_config=config.safety,
    )
    mapper = CoordinateMapper(
        screen_size=backend.get_screen_size(),
        anchor=config.mapping.anchor,
        active_margin_x=config.mapping.active_margin_x,
        active_margin_y=config.mapping.active_margin_y,
        mirror_x=config.mapping.mirror_x,
        mirror_y=config.mapping.mirror_y,
    )
    pinch_detector = PinchDetector(
        press_threshold=config.gesture.press_threshold,
        release_threshold=config.gesture.release_threshold,
        hysteresis_enabled=config.gesture.hysteresis_enabled,
        rearm_enabled=config.gesture.rearm_enabled,
    )
    dispatcher = ActionDispatcher(
        backend=backend,
        coordinator=coordinator,
        mapper=mapper,
        pinch_detector=pinch_detector,
        latch_enabled=config.gesture.latch_enabled,
    )

    # Construct representative mock packet with valid 21 landmarks
    landmarks = [
        LandmarkPoint(index=i, name=LANDMARK_NAMES[i], x=0.5, y=0.5, z=0.0)
        for i in range(21)
    ]
    landmarks[0] = LandmarkPoint(index=0, name="WRIST", x=0.5, y=0.8, z=0.0)
    landmarks[4] = LandmarkPoint(index=4, name="THUMB_TIP", x=0.45, y=0.40, z=0.0)
    landmarks[5] = LandmarkPoint(index=5, name="INDEX_FINGER_MCP", x=0.50, y=0.50, z=0.0)
    landmarks[8] = LandmarkPoint(index=8, name="INDEX_FINGER_TIP", x=0.52, y=0.40, z=0.0)
    landmarks[9] = LandmarkPoint(index=9, name="MIDDLE_FINGER_MCP", x=0.50, y=0.50, z=0.0)

    hand = HandLandmarks(handedness="Right", score=0.98, landmarks=landmarks)
    packet = LandmarkPacket(
        frame_id=1,
        t_capture_start_ns=0,
        t_capture_end_ns=1000,
        t_infer_start_ns=2000,
        t_infer_end_ns=3000,
        image=np.zeros((480, 640, 3), dtype=np.uint8),
        hands=[hand],
        width=640,
        height=480,
    )

    latencies_us: List[float] = []
    for _ in range(iterations):
        t0 = time.perf_counter_ns()
        dispatcher.process_frame(packet)
        t1 = time.perf_counter_ns()
        latencies_us.append((t1 - t0) / 1000.0)

    median_us = float(np.median(latencies_us))
    p95_us = float(np.percentile(latencies_us, 95))
    p99_us = float(np.percentile(latencies_us, 99))
    max_us = float(np.max(latencies_us))

    return {
        "preset": preset,
        "iterations": iterations,
        "action_latency_median_us": round(median_us, 2),
        "action_latency_p95_us": round(p95_us, 2),
        "action_latency_p99_us": round(p99_us, 2),
        "action_latency_max_us": round(max_us, 2),
        "action_latency_median_ms": round(median_us / 1000.0, 4),
        "action_latency_p95_ms": round(p95_us / 1000.0, 4),
        "action_latency_max_ms": round(max_us / 1000.0, 4),
    }


def synthetic_tremor_sanity_test(
    rng_seed: int = 42,
    sigma_min: float = 0.01,
    sigma_max: float = 0.20,
    sigma_step: float = 0.01,
    frames_per_level: int = 500,
) -> Dict[str, Any]:
    """Synthetic Tremor Sanity Test (Section G).

    Evaluates rejection of simulated Gaussian landmark jitter on a static neutral hover posture.
    Sweeps increasing tremor standard deviation values and records the first sigma producing
    an unintended click.

    NOTE: This is a synthetic sanity test under Gaussian noise. It does NOT substitute for
    human-participant empirical false-activation testing with natural hand kinematics.
    """
    sigmas = np.arange(sigma_min, sigma_max + 1e-6, sigma_step)
    sweep_results = []
    first_failure_sigma: Optional[float] = None

    for sigma in sigmas:
        sigma_val = round(float(sigma), 3)
        rng = np.random.default_rng(rng_seed)
        detector = PinchDetector(press_threshold=0.28, release_threshold=0.38)
        false_clicks = 0

        # Nominal neutral hover pose: thumb-index distance = 0.50 * palm_scale(0.30) = 0.15
        nominal_thumb_x = 0.425
        nominal_index_x = 0.575

        for _ in range(frames_per_level):
            # Apply Gaussian noise to thumb and index tip coordinates
            jitter_tx = float(rng.normal(0.0, sigma_val)) * 0.3
            jitter_ix = float(rng.normal(0.0, sigma_val)) * 0.3

            landmarks = [
                LandmarkPoint(index=i, name=LANDMARK_NAMES[i], x=0.5, y=0.5, z=0.0)
                for i in range(21)
            ]
            landmarks[0] = LandmarkPoint(index=0, name="WRIST", x=0.5, y=0.8, z=0.0)
            landmarks[9] = LandmarkPoint(index=9, name="MIDDLE_FINGER_MCP", x=0.5, y=0.5, z=0.0)
            landmarks[4] = LandmarkPoint(index=4, name="THUMB_TIP", x=nominal_thumb_x + jitter_tx, y=0.4, z=0.0)
            landmarks[8] = LandmarkPoint(index=8, name="INDEX_FINGER_TIP", x=nominal_index_x + jitter_ix, y=0.4, z=0.0)

            hand = HandLandmarks(handedness="Right", score=0.95, landmarks=landmarks)
            pinch_evt, _ = detector.update(hand)
            if pinch_evt == PinchEvent.PINCH_DOWN:
                false_clicks += 1

        pct = round((false_clicks / frames_per_level) * 100.0, 2)
        sweep_results.append({
            "sigma": sigma_val,
            "false_clicks": false_clicks,
            "false_click_rate_pct": pct,
        })

        if false_clicks > 0 and first_failure_sigma is None:
            first_failure_sigma = sigma_val

    outcome_msg = (
        f"First unintended click observed at sigma={first_failure_sigma}"
        if first_failure_sigma is not None
        else f"No unintended clicks triggered across tested range [{sigma_min:.2f}, {sigma_max:.2f}]"
    )

    return {
        "test_name": "Synthetic Tremor Sanity Test",
        "simulation_model": "Static neutral hover pose with additive zero-mean Gaussian coordinate jitter",
        "random_seed": rng_seed,
        "sigma_range": [round(sigma_min, 3), round(sigma_max, 3)],
        "sigma_step": round(sigma_step, 3),
        "frames_per_sigma_level": frames_per_level,
        "first_failure_sigma": first_failure_sigma,
        "outcome": outcome_msg,
        "sweep_results": sweep_results,
        "disclaimer": (
            "Synthetic sanity tests evaluate mathematical robustness against simulated Gaussian noise. "
            "They do not replace human empirical evaluation under diverse physiological tremor and posture dynamics."
        ),
    }


def evaluate_benchmark_validity(
    hands_detected_count: int,
    measured_count: int,
    synthetic: bool = False,
    min_hand_pct: float = 80.0,
) -> tuple[bool, str, float]:
    """Evaluate Section F.8 benchmark validity criterion (>= 80% hand presence required for live runs)."""
    hand_pct = (hands_detected_count / max(1, measured_count)) * 100.0
    if not synthetic and hand_pct < min_hand_pct:
        return (
            False,
            f"INVALID: hold a hand in view (detected hand in only {hand_pct:.1f}% of frames, required >= {min_hand_pct:.0f}%)",
            hand_pct,
        )
    return True, "VALID", hand_pct


def run_pipeline_benchmark(
    camera_index: int = 0,
    exposure: Optional[float] = None,
    target_frames: int = 1000,
    warmup_frames: int = 30,
    synthetic: bool = False,
    preset: str = "m2_default",
    allow_invalid: bool = False,
) -> Dict[str, Any]:
    """Execute live or synthetic pipeline benchmark matching Section F requirements.

    Pipeline:
      Capture Thread -> DropOldestQueue -> Inference (HandLandmarkDetector) -> Dispatcher (MockActionBackend).

    Metrics:
      - pipeline_ms = (t_dispatch_end_ns - t_capture_end_ns) / 1e6 (motion-to-action software latency)
      - inference_ms = (t_infer_end_ns - t_infer_start_ns) / 1e6
      - frame_read_wait_ms = (t_capture_end_ns - t_capture_start_ns) / 1e6
      - queue_wait_ms = (t_infer_start_ns - t_capture_end_ns) / 1e6
    """
    config = AppConfig.from_preset(preset)
    config.camera.device_index = camera_index
    if exposure is not None:
        config.camera.exposure = exposure

    queue: DropOldestQueue[FramePacket] = DropOldestQueue(maxsize=1)
    cam_thread = VideoCaptureThread(
        config=config.camera,
        output_queue=queue,
        force_synthetic=synthetic,
    )
    detector = HandLandmarkDetector(config.tracking)
    if synthetic:
        # Enable simulated landmark generation for synthetic pipeline verification
        detector._backend_type = "mock"

    backend = MockActionBackend(screen_size=(1920, 1080))
    coordinator = ControlCoordinator(
        backend=backend,
        initial_state=ControlState.ACTIVE_CONTROL,
        safety_config=config.safety,
    )
    mapper = CoordinateMapper(
        screen_size=backend.get_screen_size(),
        anchor=config.mapping.anchor,
        active_margin_x=config.mapping.active_margin_x,
        active_margin_y=config.mapping.active_margin_y,
        mirror_x=config.mapping.mirror_x,
        mirror_y=config.mapping.mirror_y,
    )
    pinch_detector = PinchDetector(
        press_threshold=config.gesture.press_threshold,
        release_threshold=config.gesture.release_threshold,
        hysteresis_enabled=config.gesture.hysteresis_enabled,
        rearm_enabled=config.gesture.rearm_enabled,
    )
    dispatcher = ActionDispatcher(
        backend=backend,
        coordinator=coordinator,
        mapper=mapper,
        pinch_detector=pinch_detector,
        latch_enabled=config.gesture.latch_enabled,
    )

    cam_thread.start()

    # Handshake timeout
    t_wait_start = time.perf_counter()
    timeout_s = 10.0
    while not cam_thread.is_connected and (time.perf_counter() - t_wait_start) < timeout_s:
        if cam_thread.last_error and not cam_thread.is_alive():
            break
        time.sleep(0.05)

    if not cam_thread.is_connected:
        err = cam_thread.last_error or "Failed to connect to camera within timeout"
        cam_thread.stop()
        cam_thread.join(timeout=1.0)
        detector.close()
        raise RuntimeError(f"Camera initialization failed: {err}")

    # Camera hardware readbacks
    cam_settings = cam_thread.actual_settings

    pipeline_latencies: List[float] = []
    infer_latencies_overall: List[float] = []
    infer_latencies_with_hand: List[float] = []
    infer_latencies_without_hand: List[float] = []
    frame_read_waits: List[float] = []
    queue_waits: List[float] = []
    dispatch_latencies: List[float] = []
    loop_latencies: List[float] = []

    warmup_count = 0
    measured_count = 0
    hands_detected_count = 0
    worker_exceptions = 0

    t_eval_start = 0.0
    t_eval_end = 0.0
    first_cap_end_ns = 0
    last_cap_end_ns = 0

    logger.info(
        f"Starting benchmark: warmup={warmup_frames} frames, target={target_frames} frames, synthetic={synthetic}"
    )

    try:
        while measured_count < target_frames:
            try:
                frame_pkt = queue.get(timeout=1.0)
            except TimeoutError:
                logger.warning("Queue get timeout waiting for camera frame")
                continue

            # Process frame
            try:
                t_loop_start = time.perf_counter_ns()
                lm_pkt = detector.detect(frame_pkt)
                t_disp_start = time.perf_counter_ns()
                dispatcher.process_frame(lm_pkt)
                t_disp_end = time.perf_counter_ns()
            except Exception as e:
                worker_exceptions += 1
                logger.error(f"Worker exception during benchmark: {e}")
                continue

            # Discard warmup frames
            if warmup_count < warmup_frames:
                warmup_count += 1
                continue

            if measured_count == 0:
                t_eval_start = time.perf_counter()
                first_cap_end_ns = frame_pkt.t_capture_end_ns

            measured_count += 1
            last_cap_end_ns = frame_pkt.t_capture_end_ns

            # Latency computations
            pipeline_ms = (t_disp_end - frame_pkt.t_capture_end_ns) / 1_000_000.0
            infer_ms = (lm_pkt.t_infer_end_ns - lm_pkt.t_infer_start_ns) / 1_000_000.0
            read_wait_ms = (frame_pkt.t_capture_end_ns - frame_pkt.t_capture_start_ns) / 1_000_000.0
            q_wait_ms = (lm_pkt.t_infer_start_ns - frame_pkt.t_capture_end_ns) / 1_000_000.0
            disp_ms = (t_disp_end - t_disp_start) / 1_000_000.0
            loop_ms = (t_disp_end - t_loop_start) / 1_000_000.0

            pipeline_latencies.append(pipeline_ms)
            infer_latencies_overall.append(infer_ms)
            frame_read_waits.append(read_wait_ms)
            queue_waits.append(q_wait_ms)
            dispatch_latencies.append(disp_ms)
            loop_latencies.append(loop_ms)

            if lm_pkt.has_hand:
                hands_detected_count += 1
                infer_latencies_with_hand.append(infer_ms)
            else:
                infer_latencies_without_hand.append(infer_ms)

        t_eval_end = time.perf_counter()

    finally:
        cam_thread.stop()
        cam_thread.join(timeout=2.0)
        detector.close()

    elapsed_eval_s = max(0.001, t_eval_end - t_eval_start)
    processed_fps = measured_count / elapsed_eval_s

    # Acquisition FPS based on frame capture intervals
    cap_interval_s = (last_cap_end_ns - first_cap_end_ns) / 1_000_000_000.0
    acquisition_fps = (measured_count / cap_interval_s) if cap_interval_s > 0 else processed_fps

    # Section F.8 validity criterion
    is_valid, validation_status, hand_pct = evaluate_benchmark_validity(
        hands_detected_count=hands_detected_count,
        measured_count=measured_count,
        synthetic=synthetic,
    )

    def _stats(arr: List[float]) -> Dict[str, float]:
        if not arr:
            return {"median_ms": 0.0, "p95_ms": 0.0, "max_ms": 0.0}
        return {
            "median_ms": round(float(np.median(arr)), 2),
            "p95_ms": round(float(np.percentile(arr, 95)), 2),
            "max_ms": round(float(np.max(arr)), 2),
        }

    return {
        "benchmark_mode": "SYNTHETIC" if synthetic else "PHYSICAL_WEBCAM",
        "preset": preset,
        "is_valid": is_valid,
        "validation_status": validation_status,
        "frames_warmup_discarded": warmup_count,
        "frames_evaluated": measured_count,
        "frames_with_hand": hands_detected_count,
        "hand_detection_pct": round(hand_pct, 1),
        "elapsed_eval_seconds": round(elapsed_eval_s, 2),
        "sustained_processed_fps": round(processed_fps, 1),
        "camera_acquisition_fps": round(acquisition_fps, 1),
        "frames_dropped_in_queue": queue.dropped_count,
        "worker_exceptions": worker_exceptions,
        "camera_reconnections": 0,
        "hardware_settings": {
            "device_index": camera_index,
            "requested_width": config.camera.width,
            "requested_height": config.camera.height,
            "requested_fps": config.camera.target_fps,
            "requested_exposure": exposure,
            "actual_width": cam_settings.get("width"),
            "actual_height": cam_settings.get("height"),
            "actual_fps": cam_settings.get("fps"),
            "actual_fourcc": cam_settings.get("fourcc"),
            "actual_exposure": cam_settings.get("exposure"),
        },
        "metrics": {
            "pipeline_motion_to_action_latency": _stats(pipeline_latencies),
            "inference_latency_overall": _stats(infer_latencies_overall),
            "inference_latency_with_hand": {
                **_stats(infer_latencies_with_hand),
                "count": len(infer_latencies_with_hand),
            },
            "inference_latency_without_hand": {
                **_stats(infer_latencies_without_hand),
                "count": len(infer_latencies_without_hand),
            },
            "frame_read_wait": _stats(frame_read_waits),
            "queue_wait": _stats(queue_waits),
            "action_dispatch": _stats(dispatch_latencies),
            "loop_latency": _stats(loop_latencies),
        },
    }


def main() -> int:
    configure_logging()
    parser = argparse.ArgumentParser(description="AirControl AI Milestone 2.1 Benchmark Harness")
    parser.add_argument("--camera", type=int, default=0, help="Camera device index (default: 0)")
    parser.add_argument("--exposure", type=float, default=None, help="Camera exposure setting")
    parser.add_argument("--frames", type=int, default=1000, help="Number of evaluation frames (default: 1000)")
    parser.add_argument("--warmup", type=int, default=30, help="Number of warmup frames to discard (default: 30)")
    parser.add_argument("--synthetic", action="store_true", help="Run benchmark in synthetic video mode")
    parser.add_argument("--preset", type=str, default="m2_default", choices=["baseline_raw", "m2_default"], help="Preset")
    parser.add_argument("--output", type=str, default="logs/benchmark_milestone2.json", help="Summary JSON output path")
    parser.add_argument("--allow-invalid", action="store_true", help="Do not exit with error code if hand detection < 80 percent")
    args = parser.parse_args()

    logger.info("Executing AirControl AI Milestone 2.1 Benchmarks...")

    print("================================================================================")
    print(" 1. Action Latency Benchmark (Coordinate Mapping + Pinch + Scroll + Dispatch)")
    print("================================================================================")
    action_res = benchmark_action_latency(iterations=2000, preset=args.preset)
    print(json.dumps(action_res, indent=2))

    print("\n================================================================================")
    print(" 2. Synthetic Tremor Sanity Test (Simulated Gaussian Noise Sweep sigma=[0.01, 0.20])")
    print("================================================================================")
    tremor_res = synthetic_tremor_sanity_test(
        rng_seed=42,
        sigma_min=0.01,
        sigma_max=0.20,
        sigma_step=0.01,
        frames_per_level=500,
    )
    print(json.dumps(tremor_res, indent=2))

    print("\n================================================================================")
    print(f" 3. Threaded Pipeline Benchmark ({'SYNTHETIC' if args.synthetic else 'PHYSICAL CAMERA'})")
    print("================================================================================")
    try:
        pipeline_res = run_pipeline_benchmark(
            camera_index=args.camera,
            exposure=args.exposure,
            target_frames=args.frames,
            warmup_frames=args.warmup,
            synthetic=args.synthetic,
            preset=args.preset,
            allow_invalid=args.allow_invalid,
        )
        print(json.dumps(pipeline_res, indent=2))
    except Exception as e:
        logger.error(f"Pipeline benchmark failure: {e}", exc_info=True)
        pipeline_res = {"error": str(e), "is_valid": False, "validation_status": f"FAILED: {e}"}

    # Environment metadata
    env_info = {
        "os": f"{platform.system()} {platform.release()} ({platform.version()})",
        "python": sys.version,
        "numpy": np.__version__,
        "opencv": cv2.__version__,
        "mediapipe": mp.__version__,
        "pyside6": PySide6.__version__,
        "pydantic": pydantic.__version__,
    }

    full_report = {
        "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
        "environment": env_info,
        "action_latency": action_res,
        "synthetic_tremor_test": tremor_res,
        "pipeline_benchmark": pipeline_res,
    }

    out_path = Path(args.output)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(full_report, f, indent=2)
    logger.info(f"Complete benchmark report saved to {out_path.resolve()}")

    # Section F.8 validation enforcement
    if not pipeline_res.get("is_valid", False) and not args.allow_invalid and not args.synthetic:
        print(f"\n[ALERT] Benchmark marked as {pipeline_res.get('validation_status')}")
        print("Run with a hand visible in the camera frame, or use --synthetic for headless testing.")
        return 1

    return 0


if __name__ == "__main__":
    sys.exit(main())
