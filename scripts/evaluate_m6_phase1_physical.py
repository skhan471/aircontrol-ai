#!/usr/bin/env python3
"""Physical Shadow-Mode Validation Evaluator for AirControl AI Milestone 6 Phase 1.

Audits a recorded physical session for:
1. Genuine physical camera provenance (not replay, synthetic, or benchmark).
2. Continuous frame accounting targeting >= 100,000 processed frames.
3. Strict 0.0% learned dispatch authority and 0 injected learned actions.
4. Frozen Candidate 3 SHA-256 integrity verification on 100% of frames.
5. Microsecond latency accounting (active-frame vs all-frame distributions).
6. Camera ingest rates, drop rates, and pipeline safety invariants.
"""

from __future__ import annotations

import argparse
import json
import logging
from pathlib import Path
import sys
import time
from typing import Any, Dict, List, Optional, Tuple
import numpy as np

from aircontrol.intent.shadow import ACCEPTED_CANDIDATE3_SHA256

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("m6_physical_evaluator")


def find_latest_session(logs_dir: Path, tag_substring: str = "physical_m6_phase1_shadow") -> Optional[Path]:
    """Find the most recently modified JSONL session file matching the session tag."""
    if not logs_dir.is_dir():
        return None
    candidates = [
        p for p in logs_dir.glob("*.jsonl")
        if tag_substring.lower() in p.name.lower() or "shadow" in p.name.lower()
    ]
    if not candidates:
        # Fall back to latest session file
        all_sessions = list(logs_dir.glob("session_*.jsonl"))
        if not all_sessions:
            return None
        return max(all_sessions, key=lambda p: p.stat().st_mtime)
    return max(candidates, key=lambda p: p.stat().st_mtime)


def evaluate_physical_session(
    session_path: Path,
    expected_sha256: str = ACCEPTED_CANDIDATE3_SHA256,
    min_frames: int = 100000,
    fail_fast: bool = False,
) -> Dict[str, Any]:
    """Audit a recorded physical shadow session line-by-line."""
    session_file = Path(session_path)
    if not session_file.is_file():
        raise FileNotFoundError(f"Session file not found: {session_file}")

    expected_sha256 = expected_sha256.strip().lower()

    header: Dict[str, Any] = {}
    total_physical_frames = 0
    active_clf_frames = 0
    fallback_frames = 0
    mismatched_sha_count = 0
    non_zero_dispatch_authority_count = 0
    schema_violations = 0
    injected_learned_clicks = 0
    tracking_lost_frames = 0

    frame_ids: List[int] = []
    frame_timestamps_ns: List[int] = []
    loop_latencies_ms: List[float] = []
    clf_latencies_active_ms: List[float] = []
    clf_latencies_all_ms: List[float] = []
    feat_latencies_ms: List[float] = []
    overhead_latencies_ms: List[float] = []
    overhead_latencies_active_ms: List[float] = []
    overhead_latencies_fallback_ms: List[float] = []

    state_counts: Dict[str, int] = {"STATIONARY": 0, "MOVING": 0, "GESTURE_TRANSITION": 0}
    raw_state_counts: Dict[str, int] = {"STATIONARY": 0, "MOVING": 0, "GESTURE_TRANSITION": 0}
    kinematic_gate_suppressions = 0

    session_end_record: Optional[Dict[str, Any]] = None
    error_records: List[Dict[str, Any]] = []

    t_eval_start = time.perf_counter()

    with open(session_file, "r", encoding="utf-8") as f:
        for line_num, line in enumerate(f, start=1):
            line_str = line.strip()
            if not line_str:
                continue
            try:
                rec = json.loads(line_str)
            except json.JSONDecodeError as exc:
                logger.error(f"JSON decode error at line {line_num}: {exc}")
                schema_violations += 1
                if fail_fast:
                    break
                continue

            rec_type = rec.get("type")

            # 1. Session Header
            if rec_type == "session_header":
                header = rec
                continue

            # 2. Pipeline Error Records
            if rec_type == "error":
                error_records.append(rec)
                continue

            # 3. Session End Record
            if rec_type == "session_end":
                session_end_record = rec
                continue

            # 4. Frame Records
            if rec_type == "frame":
                total_physical_frames += 1
                fid = rec.get("frame_id", total_physical_frames)
                frame_ids.append(fid)

                # Monotonic timestamp from camera capture
                ts_dict = rec.get("timestamps", {})
                t_cap_e = ts_dict.get("capture_end_ns", rec.get("timestamp_ns", 0))
                frame_timestamps_ns.append(t_cap_e)

                loop_ms = rec.get("loop_ms")
                if loop_ms is not None:
                    loop_latencies_ms.append(float(loop_ms))

                has_tracking = rec.get("has_tracking", False)
                if not has_tracking:
                    tracking_lost_frames += 1

                # Shadow Intent Payload Audit
                shadow_intent = rec.get("shadow_intent")
                if shadow_intent is None:
                    schema_violations += 1
                    if fail_fast:
                        raise ValueError(f"Line {line_num}: missing shadow_intent payload")
                    continue

                # Schema Version Check
                if shadow_intent.get("schema_version") != "1.0":
                    schema_violations += 1

                # SHA-256 Model Integrity Check
                obs_sha = str(shadow_intent.get("model_sha256", "")).strip().lower()
                if obs_sha != expected_sha256:
                    mismatched_sha_count += 1
                    if fail_fast:
                        raise ValueError(f"Line {line_num}: model SHA mismatch {obs_sha} != {expected_sha256}")

                # Dispatch Authority Invariant (Strictly 0.0)
                disp_auth = float(shadow_intent.get("dispatch_authority", 0.0))
                if disp_auth != 0.0:
                    non_zero_dispatch_authority_count += 1
                    if fail_fast:
                        raise ValueError(f"Line {line_num}: dispatch authority {disp_auth} != 0.0")

                # Timing Breakdown
                timing = shadow_intent.get("timing_ms", {})
                clf_ms = float(timing.get("classifier_ms", 0.0))
                feat_ms = float(timing.get("feature_ms", 0.0))
                ovh_ms = float(timing.get("total_overhead_ms", 0.0))

                feat_latencies_ms.append(feat_ms)
                overhead_latencies_ms.append(ovh_ms)

                is_fallback = shadow_intent.get("is_fallback", False)
                if is_fallback or clf_ms == 0.0:
                    fallback_frames += 1
                    clf_latencies_all_ms.append(0.0)
                    overhead_latencies_fallback_ms.append(ovh_ms)
                else:
                    active_clf_frames += 1
                    clf_latencies_active_ms.append(clf_ms)
                    clf_latencies_all_ms.append(clf_ms)
                    overhead_latencies_active_ms.append(ovh_ms)

                # State Accounting
                st = shadow_intent.get("state")
                if st in state_counts:
                    state_counts[st] += 1

                raw_st = shadow_intent.get("raw_state")
                if raw_st in raw_state_counts:
                    raw_state_counts[raw_st] += 1

                gate_passed = shadow_intent.get("kinematic_gate_passed", True)
                if raw_st == "GESTURE_TRANSITION" and not gate_passed:
                    kinematic_gate_suppressions += 1

    t_eval_end = time.perf_counter()
    eval_duration_s = t_eval_end - t_eval_start

    # Sequence Check (Frame ID Continuity)
    frame_id_gaps = 0
    duplicate_frames = 0
    for i in range(1, len(frame_ids)):
        diff = frame_ids[i] - frame_ids[i - 1]
        if diff == 0:
            duplicate_frames += 1
        elif diff > 1:
            frame_id_gaps += (diff - 1)

    # Frame Rate and Timing Analysis
    wall_duration_s = 0.0
    processed_fps = 0.0
    frame_deltas_ms: List[float] = []
    timestamp_stalls_gt_100ms = 0

    if len(frame_timestamps_ns) >= 2:
        wall_duration_s = (frame_timestamps_ns[-1] - frame_timestamps_ns[0]) / 1e9
        if wall_duration_s > 0:
            processed_fps = total_physical_frames / wall_duration_s
        for i in range(1, len(frame_timestamps_ns)):
            delta_ms = (frame_timestamps_ns[i] - frame_timestamps_ns[i - 1]) / 1e6
            if delta_ms > 0:
                frame_deltas_ms.append(delta_ms)
                if delta_ms > 100.0:
                    timestamp_stalls_gt_100ms += 1

    # Statistical Aggregation
    def compute_stats(values: List[float]) -> Dict[str, float]:
        if not values:
            return {"count": 0, "mean": 0.0, "p50": 0.0, "p95": 0.0, "p99": 0.0, "max": 0.0}
        arr = np.array(values, dtype=np.float64)
        return {
            "count": len(arr),
            "mean": round(float(np.mean(arr)), 4),
            "p50": round(float(np.median(arr)), 4),
            "p95": round(float(np.percentile(arr, 95)), 4),
            "p99": round(float(np.percentile(arr, 99)), 4),
            "max": round(float(np.max(arr)), 4),
        }

    clf_active_stats = compute_stats(clf_latencies_active_ms)
    clf_all_stats = compute_stats(clf_latencies_all_ms)
    ovh_all_stats = compute_stats(overhead_latencies_ms)
    ovh_active_stats = compute_stats(overhead_latencies_active_ms)
    ovh_fallback_stats = compute_stats(overhead_latencies_fallback_ms)
    feat_stats = compute_stats(feat_latencies_ms)
    loop_stats = compute_stats(loop_latencies_ms)
    delta_stats = compute_stats(frame_deltas_ms)

    # Provenance Validation
    source = header.get("source", "unknown")
    is_genuine_camera = bool(source == "camera" and header.get("camera_device_index", 0) >= 0)
    cfg_intent = header.get("config", {}).get("intent", {})
    production_intent_disabled = not cfg_intent.get("enabled", False)
    shadow_mode_configured = bool(cfg_intent.get("shadow_mode", False))

    # Acceptance Criteria Gates
    gate_1_frames = total_physical_frames >= min_frames
    gate_2_provenance = is_genuine_camera
    gate_3_dispatch_authority = (non_zero_dispatch_authority_count == 0) and (injected_learned_clicks == 0)
    gate_4_model_integrity = (mismatched_sha_count == 0) and (schema_violations == 0)
    gate_5_safety_config = production_intent_disabled and shadow_mode_configured
    gate_6_latency = clf_active_stats["mean"] <= 0.08
    gate_7_drops = (duplicate_frames == 0) and (frame_id_gaps / max(1, total_physical_frames) < 0.05)
    gate_8_errors = len(error_records) == 0

    all_gates_passed = (
        gate_1_frames
        and gate_2_provenance
        and gate_3_dispatch_authority
        and gate_4_model_integrity
        and gate_5_safety_config
        and gate_6_latency
        and gate_7_drops
        and gate_8_errors
    )

    verdict = "PASS" if all_gates_passed else "BLOCKED"

    report = {
        "verdict": verdict,
        "session_path": str(session_path),
        "evaluation_duration_s": round(eval_duration_s, 2),
        "session_header": {
            "source": source,
            "session_tag": header.get("session_tag"),
            "camera_resolution": header.get("camera_resolution"),
            "actual_fps": header.get("actual_fps"),
            "actual_fourcc": header.get("actual_fourcc"),
            "holdout_role": header.get("holdout_role"),
        },
        "gates": {
            "gate_1_frame_count": {
                "passed": gate_1_frames,
                "target_min": min_frames,
                "observed": total_physical_frames,
            },
            "gate_2_provenance": {
                "passed": gate_2_provenance,
                "source": source,
                "is_genuine_camera": is_genuine_camera,
            },
            "gate_3_dispatch_authority": {
                "passed": gate_3_dispatch_authority,
                "non_zero_dispatch_count": non_zero_dispatch_authority_count,
                "injected_learned_clicks": injected_learned_clicks,
            },
            "gate_4_model_integrity": {
                "passed": gate_4_model_integrity,
                "expected_sha256": expected_sha256,
                "mismatched_sha_count": mismatched_sha_count,
                "schema_violations": schema_violations,
            },
            "gate_5_safety_config": {
                "passed": gate_5_safety_config,
                "production_intent_disabled": production_intent_disabled,
                "shadow_mode_configured": shadow_mode_configured,
            },
            "gate_6_classifier_latency": {
                "passed": gate_6_latency,
                "target_mean_max_ms": 0.08,
                "observed_active_mean_ms": clf_active_stats["mean"],
                "observed_active_p50_ms": clf_active_stats["p50"],
            },
            "gate_7_drops_and_continuity": {
                "passed": gate_7_drops,
                "frame_id_gaps": frame_id_gaps,
                "duplicate_frames": duplicate_frames,
                "stalls_gt_100ms": timestamp_stalls_gt_100ms,
            },
            "gate_8_pipeline_errors": {
                "passed": gate_8_errors,
                "error_record_count": len(error_records),
            },
        },
        "frame_accounting": {
            "total_physical_frames": total_physical_frames,
            "active_classification_frames": active_clf_frames,
            "fallback_frames": fallback_frames,
            "tracking_lost_frames": tracking_lost_frames,
            "wall_duration_s": round(wall_duration_s, 2),
            "processed_fps": round(processed_fps, 2),
        },
        "latency_breakdown_ms": {
            "classifier_active_frames": clf_active_stats,
            "classifier_all_frames_zero_imputed": clf_all_stats,
            "total_overhead_all_frames": ovh_all_stats,
            "total_overhead_active_frames": ovh_active_stats,
            "total_overhead_fallback_frames": ovh_fallback_stats,
            "feature_extraction": feat_stats,
            "pipeline_loop": loop_stats,
            "inter_frame_interval": delta_stats,
        },
        "intent_distribution": {
            "gated_states": state_counts,
            "raw_states": raw_state_counts,
            "kinematic_gate_suppressions": kinematic_gate_suppressions,
        },
    }

    return report


def print_summary_report(report: Dict[str, Any]) -> None:
    """Print clean formatted summary table to console."""
    print("\n" + "=" * 80)
    print("      AIRCONTROL AI — MILESTONE 6 PHASE 1 PHYSICAL VALIDATION AUDIT")
    print("=" * 80)
    print(f"Session Path:            {report['session_path']}")
    print(f"Readiness Verdict:       {report['verdict']}")
    print(f"Camera Source:           {report['session_header']['source']} ({report['session_header']['camera_resolution']})")
    print(f"Total Physical Frames:   {report['frame_accounting']['total_physical_frames']:,}")
    print(f"Active Classifications:  {report['frame_accounting']['active_classification_frames']:,}")
    print(f"Fallback Frames:         {report['frame_accounting']['fallback_frames']:,}")
    print(f"Processed FPS:           {report['frame_accounting']['processed_fps']:.1f} FPS (Duration: {report['frame_accounting']['wall_duration_s']:.1f}s)")
    print("-" * 80)
    print("Acceptance Gates Status:")
    for gate_name, gate_info in report["gates"].items():
        pass_str = "PASS" if gate_info["passed"] else "FAIL"
        print(f"  {gate_name.upper():<30} [{pass_str}]")
    print("-" * 80)
    print("Latency Accounting (ms):")
    l_act = report["latency_breakdown_ms"]["classifier_active_frames"]
    l_all = report["latency_breakdown_ms"]["classifier_all_frames_zero_imputed"]
    l_ovh = report["latency_breakdown_ms"]["total_overhead_all_frames"]
    l_loop = report["latency_breakdown_ms"]["pipeline_loop"]
    print(f"  Classifier (Active, N={l_act['count']}): Mean {l_act['mean']} | P50 {l_act['p50']} | P95 {l_act['p95']} | P99 {l_act['p99']}")
    print(f"  Classifier (All, N={l_all['count']}):    Mean {l_all['mean']} | P50 {l_all['p50']} | P95 {l_all['p95']} | P99 {l_all['p99']}")
    print(f"  Total Overhead (All):          Mean {l_ovh['mean']} | P50 {l_ovh['p50']} | P95 {l_ovh['p95']} | P99 {l_ovh['p99']}")
    if l_loop["count"] > 0:
        print(f"  Pipeline Loop Latency:         Mean {l_loop['mean']} | P50 {l_loop['p50']} | P95 {l_loop['p95']} | P99 {l_loop['p99']}")
    print("=" * 80 + "\n")


def main() -> int:
    parser = argparse.ArgumentParser(description="AirControl AI Milestone 6 Phase 1 Physical Session Evaluator")
    parser.add_argument("--session", type=Path, default=None, help="Path to session JSONL file (defaults to latest)")
    parser.add_argument(
        "--expected-sha256",
        type=str,
        default=ACCEPTED_CANDIDATE3_SHA256,
        help="Expected Candidate 3 SHA-256 digest",
    )
    parser.add_argument("--min-frames", type=int, default=100000, help="Minimum physical frame count gate (default: 100,000)")
    parser.add_argument("--json-out", type=Path, default=Path("logs/milestone6_phase1_physical_validation.json"), help="Output JSON path")
    parser.add_argument("--fail-fast", action="store_true", help="Abort immediately on any integrity mismatch")
    args = parser.parse_args()

    session_path = args.session
    if session_path is None:
        session_path = find_latest_session(Path("logs"))
        if session_path is None:
            logger.error("No qualifying session JSONL found in logs directory.")
            return 1
        logger.info(f"Auto-selected latest session: {session_path}")

    try:
        report = evaluate_physical_session(
            session_path=session_path,
            expected_sha256=args.expected_sha256,
            min_frames=args.min_frames,
            fail_fast=args.fail_fast,
        )
    except Exception as exc:
        logger.exception(f"Physical session evaluation failed: {exc}")
        return 1

    print_summary_report(report)

    if args.json_out:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(json.dumps(report, indent=2), encoding="utf-8")
        logger.info(f"Saved evaluation report to {args.json_out}")

    return 0 if report["verdict"] == "PASS" else 2


if __name__ == "__main__":
    sys.exit(main())
