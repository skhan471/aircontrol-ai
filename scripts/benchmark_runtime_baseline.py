"""Benchmark runtime baseline vs shadow-mode pipeline overhead (Milestone 6 Phase 1).

Measures:
1. Rule-only baseline: processed FPS, queue drops, loop latency, pipeline latency.
2. Shadow-mode runtime: feature latency, classifier-only latency, incremental overhead.
3. Control equivalence: bit-identical actions, clicks, cursor positions, and safety transitions.
"""

from __future__ import annotations

import argparse
import collections
import json
import logging
from pathlib import Path
import sys
import time
from typing import Any, Dict, List, Optional, Tuple

import numpy as np

from aircontrol.control.mock import MockActionBackend
from aircontrol.control.coordinator import ControlCoordinator, ControlState
from aircontrol.control.dispatcher import ActionDispatcher, ActionEvent
from aircontrol.control.mapping import CoordinateMapper
from aircontrol.core.config import AppConfig
from aircontrol.gestures.pinch import PinchDetector, PinchEvent
from aircontrol.gestures.scroll import ScrollDetector
from aircontrol.intent.classifier import RuleBasedIntentClassifier
from aircontrol.intent.shadow import (
    ACCEPTED_CANDIDATE3_SHA256,
    DEFAULT_SHADOW_MODEL_PATH,
    ShadowIntentEngine,
)
from aircontrol.recording.session import SessionRecorder
from aircontrol.vision.detector import HandLandmarks, LandmarkPacket, LandmarkPoint

logger = logging.getLogger("benchmark")


def load_session_packets(
    session_path: Union[str, Path], max_frames: Optional[int] = None
) -> Tuple[Dict[str, Any], List[LandmarkPacket]]:
    """Load frames from a JSONL session file and reconstruct LandmarkPackets."""
    session_file = Path(session_path)
    header, frames, _ = SessionRecorder.load_jsonl(session_file)
    packets: List[LandmarkPacket] = []

    cam_res = header.get("camera_resolution", [640, 480])
    cam_w, cam_h = int(cam_res[0]), int(cam_res[1])

    for fr in frames:
        if max_frames is not None and len(packets) >= max_frames:
            break
        frame_id = int(fr.get("frame_id", len(packets) + 1))
        ts_dict = fr.get("timestamps", {})
        t_cap_s = ts_dict.get("capture_start_ns", frame_id * 33_333_333)
        t_cap_e = ts_dict.get("capture_end_ns", t_cap_s + 5_000_000)
        t_inf_s = ts_dict.get("infer_start_ns", t_cap_e + 1_000_000)
        t_inf_e = ts_dict.get("infer_end_ns", t_inf_s + 9_000_000)

        hands: List[HandLandmarks] = []
        if fr.get("has_tracking", False) and fr.get("landmarks_2d"):
            lms_raw = fr["landmarks_2d"]
            lms: List[LandmarkPoint] = []
            for idx, lm in enumerate(lms_raw):
                lms.append(
                    LandmarkPoint(
                        index=idx,
                        name=f"LM_{idx}",
                        x=float(lm[0]),
                        y=float(lm[1]),
                        z=float(lm[2]),
                        visibility=float(lm[3]) if lm[3] is not None else 1.0,
                        presence=float(lm[4]) if len(lm) > 4 and lm[4] is not None else 1.0,
                    )
                )
            hands.append(
                HandLandmarks(
                    handedness=str(fr.get("handedness", "Right")),
                    score=float(fr.get("confidence", 0.95)),
                    landmarks=lms,
                )
            )

        pkt = LandmarkPacket(
            frame_id=frame_id,
            t_capture_start_ns=t_cap_s,
            t_capture_end_ns=t_cap_e,
            t_infer_start_ns=t_inf_s,
            t_infer_end_ns=t_inf_e,
            image=None,
            hands=hands,
            width=cam_w,
            height=cam_h,
        )
        packets.append(pkt)

    return header, packets


def run_pipeline_benchmark(
    packets: List[LandmarkPacket],
    shadow_enabled: bool = False,
    model_path: Path = Path(DEFAULT_SHADOW_MODEL_PATH),
    expected_sha256: str = ACCEPTED_CANDIDATE3_SHA256,
) -> Dict[str, Any]:
    """Execute full pipeline loop and capture detailed timing and action metrics."""
    config = AppConfig.from_preset("m4_calibrated")
    backend = MockActionBackend(screen_size=(1920, 1080))
    coordinator = ControlCoordinator(backend=backend)
    mapper = CoordinateMapper.from_config(
        config.mapping,
        screen_size=backend.get_screen_size(),
    )
    pinch_detector = PinchDetector(
        press_threshold=0.32,
        release_threshold=0.40,
        hysteresis_enabled=True,
        rearm_enabled=True,
    )
    scroll_detector = ScrollDetector()
    intent_classifier = RuleBasedIntentClassifier(config=config.intent)

    dispatcher = ActionDispatcher(
        backend=backend,
        coordinator=coordinator,
        mapper=mapper,
        pinch_detector=pinch_detector,
        scroll_detector=scroll_detector,
        latch_enabled=True,
        latch_radius_px=18,
        latch_timeout_s=0.20,
        intent_classifier=intent_classifier,
    )

    shadow_engine: Optional[ShadowIntentEngine] = None
    if shadow_enabled:
        shadow_engine = ShadowIntentEngine(
            model_path=model_path,
            expected_sha256=expected_sha256,
        )

    # Arm coordinator into ACTIVE_CONTROL
    coordinator.arm_control(trigger="benchmark_init", reason="testing")

    # Warmup passes over 50 packets to ensure steady-state CPU cache and instruction pipeline
    warmup_n = min(50, len(packets))
    for wpkt in packets[:warmup_n]:
        wts_s = wpkt.t_capture_end_ns / 1e9 if wpkt.t_capture_end_ns > 0 else None
        wevt = dispatcher.process_frame(wpkt, timestamp_s=wts_s)
        if shadow_engine is not None:
            wcur = (float(wevt.cursor_pos[0]), float(wevt.cursor_pos[1])) if wpkt.has_hand else None
            wfeats = (
                dispatcher.intent_classifier.feature_extractor.last_features
                if dispatcher.intent_classifier is not None
                else None
            )
            _ = shadow_engine.process_frame(
                timestamp_s=wevt.timestamp_ns / 1e9,
                cursor_pos=wcur,
                pinch_distance=wevt.pinch_distance,
                has_hand=wpkt.has_hand,
                existing_features=wfeats,
            )

    # Reset state cleanly after warmup
    coordinator.arm_control(trigger="benchmark_init", reason="testing")
    if dispatcher.filter is not None:
        dispatcher.filter.reset()
    if dispatcher.intent_classifier is not None:
        dispatcher.intent_classifier.reset()
    if shadow_engine is not None:
        shadow_engine.reset()

    loop_times_ms: List[float] = []
    serialization_times_ms: List[float] = []
    actions_recorded: List[Dict[str, Any]] = []
    shadow_records: List[Dict[str, Any]] = []

    t_run_start = time.perf_counter()

    for pkt in packets:
        t_loop_start_ns = time.perf_counter_ns()
        ts_s = pkt.t_capture_end_ns / 1e9 if pkt.t_capture_end_ns > 0 else None

        # 1. Action dispatcher execution (rule-based)
        action_evt = dispatcher.process_frame(pkt, timestamp_s=ts_s)

        # 2. Shadow inference execution (if enabled)
        shadow_res = None
        if shadow_engine is not None:
            cursor_pt = (
                (float(action_evt.cursor_pos[0]), float(action_evt.cursor_pos[1]))
                if pkt.has_hand
                else None
            )
            existing_feats = (
                dispatcher.intent_classifier.feature_extractor.last_features
                if dispatcher.intent_classifier is not None
                else None
            )
            shadow_res = shadow_engine.process_frame(
                timestamp_s=action_evt.timestamp_ns / 1e9,
                cursor_pos=cursor_pt,
                pinch_distance=action_evt.pinch_distance,
                has_hand=pkt.has_hand,
                existing_features=existing_feats,
            )

        t_loop_end_ns = time.perf_counter_ns()
        loop_ms = (t_loop_end_ns - t_loop_start_ns) / 1e6
        loop_times_ms.append(loop_ms)

        # 3. Telemetry dictionary serialization (measured separately)
        if shadow_res is not None:
            t_ser_s = time.perf_counter_ns()
            shadow_dict = shadow_res.to_dict()
            t_ser_e = time.perf_counter_ns()
            serialization_times_ms.append((t_ser_e - t_ser_s) / 1e6)
            shadow_records.append(shadow_dict)

        actions_recorded.append(
            {
                "frame_id": pkt.frame_id,
                "cursor_pos": action_evt.cursor_pos,
                "gesture_name": action_evt.gesture_name,
                "pinch_event": action_evt.pinch_event.value,
                "action_dispatched": action_evt.action_dispatched,
                "control_state": action_evt.control_state.value,
                "intent_state": action_evt.intent_state,
            }
        )

    t_run_end = time.perf_counter()
    total_duration_s = t_run_end - t_run_start
    total_frames = len(packets)
    fps = total_frames / total_duration_s if total_duration_s > 0 else 0.0

    loop_arr = np.array(loop_times_ms, dtype=np.float64)
    ser_arr = np.array(serialization_times_ms, dtype=np.float64) if serialization_times_ms else None

    res = {
        "shadow_enabled": shadow_enabled,
        "total_frames": total_frames,
        "duration_s": round(total_duration_s, 4),
        "fps": round(fps, 2),
        "loop_latency_ms": {
            "mean": round(float(np.mean(loop_arr)), 4),
            "p50": round(float(np.median(loop_arr)), 4),
            "p95": round(float(np.percentile(loop_arr, 95)), 4),
            "p99": round(float(np.percentile(loop_arr, 99)), 4),
            "max": round(float(np.max(loop_arr)), 4),
        },
        "serialization_latency_ms": {
            "mean": round(float(np.mean(ser_arr)), 4) if ser_arr is not None else 0.0,
            "p50": round(float(np.median(ser_arr)), 4) if ser_arr is not None else 0.0,
            "p95": round(float(np.percentile(ser_arr, 95)), 4) if ser_arr is not None else 0.0,
            "p99": round(float(np.percentile(ser_arr, 99)), 4) if ser_arr is not None else 0.0,
        } if ser_arr is not None else None,
        "actions_dispatched_count": sum(1 for a in actions_recorded if a["action_dispatched"]),
        "clicks_injected_count": sum(1 for e in backend.events if e[0] in ("click", "mouse_down")),
        "total_backend_events": len(backend.events),
        "actions": actions_recorded,
    }

    if shadow_engine is not None:
        res["shadow_stats"] = shadow_engine.get_latency_summary()

    return res


def run_benchmark_comparison(
    session_path: Path,
    json_out: Optional[Path] = None,
) -> Dict[str, Any]:
    """Execute side-by-side benchmark comparison between rule-only and shadow mode."""
    header, packets = load_session_packets(session_path)
    print(f"Loaded {len(packets)} frames from {session_path}")

    # Condition A: Rule-Only Baseline
    print("Executing Condition A: Rule-Only Baseline...")
    base_res = run_pipeline_benchmark(packets, shadow_enabled=False)

    # Condition B: Shadow Mode Runtime
    print("Executing Condition B: Shadow-Mode Runtime (Candidate 3)...")
    shad_res = run_pipeline_benchmark(packets, shadow_enabled=True)

    # Equivalence Verification
    print("Verifying bit-identical control equivalence...")
    base_actions = base_res.pop("actions")
    shad_actions = shad_res.pop("actions")

    assert len(base_actions) == len(shad_actions), "Frame counts must match exactly"
    mismatches: List[str] = []
    for idx, (ba, sa) in enumerate(zip(base_actions, shad_actions)):
        if ba["cursor_pos"] != sa["cursor_pos"]:
            mismatches.append(f"Frame {idx}: cursor mismatch {ba['cursor_pos']} vs {sa['cursor_pos']}")
        if ba["gesture_name"] != sa["gesture_name"]:
            mismatches.append(f"Frame {idx}: gesture mismatch {ba['gesture_name']} vs {sa['gesture_name']}")
        if ba["pinch_event"] != sa["pinch_event"]:
            mismatches.append(f"Frame {idx}: pinch mismatch {ba['pinch_event']} vs {sa['pinch_event']}")
        if ba["action_dispatched"] != sa["action_dispatched"]:
            mismatches.append(f"Frame {idx}: dispatch mismatch {ba['action_dispatched']} vs {sa['action_dispatched']}")
        if ba["control_state"] != sa["control_state"]:
            mismatches.append(f"Frame {idx}: control_state mismatch {ba['control_state']} vs {sa['control_state']}")
        if ba["intent_state"] != sa["intent_state"]:
            mismatches.append(f"Frame {idx}: intent_state mismatch {ba['intent_state']} vs {sa['intent_state']}")

    equivalence_pass = len(mismatches) == 0

    fps_delta = round(shad_res["fps"] - base_res["fps"], 2)
    p50_overhead_ms = round(shad_res["loop_latency_ms"]["p50"] - base_res["loop_latency_ms"]["p50"], 4)
    mean_overhead_ms = round(shad_res["loop_latency_ms"]["mean"] - base_res["loop_latency_ms"]["mean"], 4)

    summary = {
        "status": "PASS" if equivalence_pass else "FAIL",
        "session_path": str(session_path),
        "total_frames": len(packets),
        "equivalence": {
            "control_equivalence_pass": equivalence_pass,
            "mismatch_count": len(mismatches),
            "sample_mismatches": mismatches[:5],
            "dispatched_actions_base": base_res["actions_dispatched_count"],
            "dispatched_actions_shadow": shad_res["actions_dispatched_count"],
            "mouse_clicks_base": base_res["clicks_injected_count"],
            "mouse_clicks_shadow": shad_res["clicks_injected_count"],
        },
        "baseline": base_res,
        "shadow": shad_res,
        "delta": {
            "fps_delta": fps_delta,
            "mean_loop_overhead_ms": mean_overhead_ms,
            "p50_loop_overhead_ms": p50_overhead_ms,
        },
    }

    if json_out is not None:
        json_out.parent.mkdir(parents=True, exist_ok=True)
        json_out.write_text(json.dumps(summary, indent=2), encoding="utf-8")
        print(f"Saved benchmark summary to {json_out}")

    return summary


def main() -> int:
    parser = argparse.ArgumentParser(description="Benchmark AirControl AI Shadow Mode Overhead")
    parser.add_argument(
        "--session",
        type=Path,
        default=Path("logs/session_physical_m5_confirmation_B_03_01.jsonl"),
        help="Path to recorded session JSONL",
    )
    parser.add_argument(
        "--json-out",
        type=Path,
        default=Path("logs/milestone6_phase1_benchmark.json"),
        help="Output path for benchmark JSON report",
    )
    args = parser.parse_args()

    summary = run_benchmark_comparison(args.session, json_out=args.json_out)

    print("\n" + "=" * 80)
    print("      AIRCONTROL AI — MILESTONE 6 PHASE 1 RUNTIME BENCHMARK REPORT")
    print("=" * 80)
    print(f"Status:                      {summary['status']}")
    print(f"Total Frames Evaluated:      {summary['total_frames']}")
    print(f"Control Equivalence:         {'100% BIT-IDENTICAL PASS' if summary['equivalence']['control_equivalence_pass'] else 'FAILED'}")
    print(f"Dispatched OS Clicks:        Base: {summary['equivalence']['mouse_clicks_base']} | Shadow: {summary['equivalence']['mouse_clicks_shadow']}")
    print("-" * 80)
    print(f"Baseline Throughput:         {summary['baseline']['fps']:.1f} FPS")
    print(f"Shadow-Mode Throughput:      {summary['shadow']['fps']:.1f} FPS (Delta: {summary['delta']['fps_delta']:+.1f} FPS)")
    print("-" * 80)
    print("Loop Latency (ms):           Mean      P50       P95       P99       Max")
    b = summary["baseline"]["loop_latency_ms"]
    s = summary["shadow"]["loop_latency_ms"]
    print(f"  Baseline:                  {b['mean']:<9.4f} {b['p50']:<9.4f} {b['p95']:<9.4f} {b['p99']:<9.4f} {b['max']:<9.4f}")
    print(f"  Shadow Mode:               {s['mean']:<9.4f} {s['p50']:<9.4f} {s['p95']:<9.4f} {s['p99']:<9.4f} {s['max']:<9.4f}")
    print(f"  Incremental Overhead:      {summary['delta']['mean_loop_overhead_ms']:<+9.4f} {summary['delta']['p50_loop_overhead_ms']:<+9.4f}")
    print("-" * 80)
    sh = summary["shadow"].get("shadow_stats", {})
    if sh:
        c = sh.get("classifier_latency", {})
        f = sh.get("feature_latency", {})
        o = sh.get("total_overhead", {})
        print("Shadow Internal Latencies (ms):")
        print(f"  Classifier-Only:           Mean: {c.get('mean_ms', 0):.4f} | P50: {c.get('p50_ms', 0):.4f} | P95: {c.get('p95_ms', 0):.4f} | P99: {c.get('p99_ms', 0):.4f}")
        print(f"  Feature Re-extraction:     Mean: {f.get('mean_ms', 0):.4f} | P50: {f.get('p50_ms', 0):.4f} | P95: {f.get('p95_ms', 0):.4f} | P99: {f.get('p99_ms', 0):.4f}")
        print(f"  Total Shadow Overhead:     Mean: {o.get('mean_ms', 0):.4f} | P50: {o.get('p50_ms', 0):.4f} | P95: {o.get('p95_ms', 0):.4f} | P99: {o.get('p99_ms', 0):.4f}")
    print("=" * 80)

    return 0 if summary["status"] == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
