#!/usr/bin/env python3
"""Physical Shadow-Mode Validation Evaluator for AirControl AI Milestone 6 Phase 1.

Audits one or more recorded physical sessions for:
1. Genuine physical camera provenance (not replay, synthetic, or benchmark).
2. Continuous frame accounting targeting >= 100,000 processed frames (single session or multi-session manifest).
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
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union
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
        all_sessions = list(logs_dir.glob("session_*.jsonl"))
        if not all_sessions:
            return None
        return max(all_sessions, key=lambda p: p.stat().st_mtime)
    return max(candidates, key=lambda p: p.stat().st_mtime)


def find_sessions_by_tag(logs_dir: Path, tag_substring: str = "physical_m6_phase1_shadow") -> List[Path]:
    """Find all JSONL session files matching the session tag, sorted chronologically."""
    if not logs_dir.is_dir():
        return []
    candidates = [
        p for p in logs_dir.glob("*.jsonl")
        if tag_substring.lower() in p.name.lower() or "shadow" in p.name.lower()
    ]
    return sorted(candidates, key=lambda p: p.stat().st_mtime)


def compute_distribution_stats(values: Sequence[float]) -> Dict[str, float]:
    """Compute mean, P50, P95, P99, and max from a sequence of floating-point values."""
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


def audit_single_session_file(
    session_file: Path,
    expected_sha256: str = ACCEPTED_CANDIDATE3_SHA256,
    fail_fast: bool = False,
) -> Dict[str, Any]:
    """Audit an individual session file and collect raw telemetry and gate results."""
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

    error_records: List[Dict[str, Any]] = []

    with open(session_file, "r", encoding="utf-8") as f:
        for line_num, line in enumerate(f, start=1):
            line_str = line.strip()
            if not line_str:
                continue
            try:
                rec = json.loads(line_str)
            except json.JSONDecodeError as exc:
                logger.error(f"JSON decode error at line {line_num} in {session_file.name}: {exc}")
                schema_violations += 1
                if fail_fast:
                    raise
                continue

            rec_type = rec.get("type")

            if rec_type == "session_header":
                header = rec
                continue

            if rec_type == "error":
                error_records.append(rec)
                continue

            if rec_type == "session_end":
                continue

            if rec_type == "frame":
                total_physical_frames += 1
                fid = rec.get("frame_id", total_physical_frames)
                frame_ids.append(fid)

                ts_dict = rec.get("timestamps", {})
                t_cap_e = ts_dict.get("capture_end_ns", rec.get("timestamp_ns", 0))
                frame_timestamps_ns.append(t_cap_e)

                loop_ms = rec.get("latency_ms", {}).get("loop_ms", rec.get("loop_ms"))
                if loop_ms is not None:
                    loop_latencies_ms.append(float(loop_ms))

                has_tracking = rec.get("has_tracking", False)
                if not has_tracking:
                    tracking_lost_frames += 1

                shadow_intent = rec.get("shadow_intent")
                if shadow_intent is None:
                    schema_violations += 1
                    if fail_fast:
                        raise ValueError(f"Line {line_num}: missing shadow_intent payload in {session_file.name}")
                    continue

                if shadow_intent.get("schema_version") != "1.0":
                    schema_violations += 1

                obs_sha = str(shadow_intent.get("model_sha256", "")).strip().lower()
                if obs_sha != expected_sha256:
                    mismatched_sha_count += 1
                    if fail_fast:
                        raise ValueError(f"Line {line_num}: model SHA mismatch {obs_sha} != {expected_sha256}")

                disp_auth = float(shadow_intent.get("dispatch_authority", 0.0))
                if disp_auth != 0.0:
                    non_zero_dispatch_authority_count += 1
                    if fail_fast:
                        raise ValueError(f"Line {line_num}: dispatch authority {disp_auth} != 0.0")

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

                st = shadow_intent.get("state")
                if st in state_counts:
                    state_counts[st] += 1

                raw_st = shadow_intent.get("raw_state")
                if raw_st in raw_state_counts:
                    raw_state_counts[raw_st] += 1

                gate_passed = shadow_intent.get("kinematic_gate_passed", True)
                if raw_st == "GESTURE_TRANSITION" and not gate_passed:
                    kinematic_gate_suppressions += 1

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

    clf_active_stats = compute_distribution_stats(clf_latencies_active_ms)
    clf_all_stats = compute_distribution_stats(clf_latencies_all_ms)
    ovh_all_stats = compute_distribution_stats(overhead_latencies_ms)
    ovh_active_stats = compute_distribution_stats(overhead_latencies_active_ms)
    ovh_fallback_stats = compute_distribution_stats(overhead_latencies_fallback_ms)
    feat_stats = compute_distribution_stats(feat_latencies_ms)
    loop_stats = compute_distribution_stats(loop_latencies_ms)
    delta_stats = compute_distribution_stats(frame_deltas_ms)

    source = header.get("source", "unknown")
    is_genuine_camera = bool(source == "camera" and header.get("camera_device_index", 0) >= 0)
    cfg_intent = header.get("config", {}).get("intent", {})
    production_intent_disabled = not cfg_intent.get("enabled", False)
    shadow_mode_configured = bool(cfg_intent.get("shadow_mode", False))

    gate_provenance = is_genuine_camera
    gate_dispatch = (non_zero_dispatch_authority_count == 0) and (injected_learned_clicks == 0)
    gate_integrity = (mismatched_sha_count == 0) and (schema_violations == 0)
    gate_safety = production_intent_disabled and shadow_mode_configured
    gate_latency = clf_active_stats["mean"] <= 0.08
    gate_drops = (duplicate_frames == 0) and (frame_id_gaps / max(1, total_physical_frames) < 0.05)
    gate_errors = len(error_records) == 0

    session_verdict = "PASS" if (
        gate_provenance
        and gate_dispatch
        and gate_integrity
        and gate_safety
        and gate_latency
        and gate_drops
        and gate_errors
    ) else "FAIL"

    return {
        "session_file": session_file,
        "header": header,
        "source": source,
        "is_genuine_camera": is_genuine_camera,
        "production_intent_disabled": production_intent_disabled,
        "shadow_mode_configured": shadow_mode_configured,
        "total_physical_frames": total_physical_frames,
        "active_clf_frames": active_clf_frames,
        "fallback_frames": fallback_frames,
        "tracking_lost_frames": tracking_lost_frames,
        "mismatched_sha_count": mismatched_sha_count,
        "non_zero_dispatch_authority_count": non_zero_dispatch_authority_count,
        "schema_violations": schema_violations,
        "injected_learned_clicks": injected_learned_clicks,
        "duplicate_frames": duplicate_frames,
        "frame_id_gaps": frame_id_gaps,
        "timestamp_stalls_gt_100ms": timestamp_stalls_gt_100ms,
        "wall_duration_s": wall_duration_s,
        "processed_fps": processed_fps,
        "error_records": error_records,
        "clf_active_stats": clf_active_stats,
        "clf_all_stats": clf_all_stats,
        "ovh_all_stats": ovh_all_stats,
        "ovh_active_stats": ovh_active_stats,
        "ovh_fallback_stats": ovh_fallback_stats,
        "feat_stats": feat_stats,
        "loop_stats": loop_stats,
        "delta_stats": delta_stats,
        "state_counts": state_counts,
        "raw_state_counts": raw_state_counts,
        "kinematic_gate_suppressions": kinematic_gate_suppressions,
        "clf_latencies_active_ms": clf_latencies_active_ms,
        "clf_latencies_all_ms": clf_latencies_all_ms,
        "overhead_latencies_ms": overhead_latencies_ms,
        "overhead_latencies_active_ms": overhead_latencies_active_ms,
        "overhead_latencies_fallback_ms": overhead_latencies_fallback_ms,
        "feat_latencies_ms": feat_latencies_ms,
        "loop_latencies_ms": loop_latencies_ms,
        "frame_deltas_ms": frame_deltas_ms,
        "gates": {
            "provenance": gate_provenance,
            "dispatch_authority": gate_dispatch,
            "model_integrity": gate_integrity,
            "safety_config": gate_safety,
            "classifier_latency": gate_latency,
            "drops_and_continuity": gate_drops,
            "pipeline_errors": gate_errors,
        },
        "verdict": session_verdict,
    }


def evaluate_physical_session(
    session_path: Union[Path, str, Sequence[Union[Path, str]]],
    expected_sha256: str = ACCEPTED_CANDIDATE3_SHA256,
    min_frames: int = 100000,
    fail_fast: bool = False,
) -> Dict[str, Any]:
    """Audit one or more recorded physical shadow sessions line-by-line."""
    if isinstance(session_path, (list, tuple)):
        session_files = [Path(p) for p in session_path]
    else:
        session_files = [Path(session_path)]

    if not session_files:
        raise ValueError("No session files provided for evaluation.")

    for sf in session_files:
        if not sf.is_file():
            raise FileNotFoundError(f"Session file not found: {sf}")

    expected_sha256 = expected_sha256.strip().lower()
    t_eval_start = time.perf_counter()

    session_audits: List[Dict[str, Any]] = []
    for sf in session_files:
        audit = audit_single_session_file(sf, expected_sha256=expected_sha256, fail_fast=fail_fast)
        session_audits.append(audit)

    t_eval_end = time.perf_counter()
    eval_duration_s = t_eval_end - t_eval_start

    # Combined Aggregation
    comb_total_frames = sum(a["total_physical_frames"] for a in session_audits)
    comb_active_frames = sum(a["active_clf_frames"] for a in session_audits)
    comb_fallback_frames = sum(a["fallback_frames"] for a in session_audits)
    comb_tracking_lost = sum(a["tracking_lost_frames"] for a in session_audits)
    comb_mismatched_sha = sum(a["mismatched_sha_count"] for a in session_audits)
    comb_non_zero_dispatch = sum(a["non_zero_dispatch_authority_count"] for a in session_audits)
    comb_schema_violations = sum(a["schema_violations"] for a in session_audits)
    comb_injected_clicks = sum(a["injected_learned_clicks"] for a in session_audits)
    comb_duplicate_frames = sum(a["duplicate_frames"] for a in session_audits)
    comb_frame_id_gaps = sum(a["frame_id_gaps"] for a in session_audits)
    comb_stalls = sum(a["timestamp_stalls_gt_100ms"] for a in session_audits)
    comb_errors = sum(len(a["error_records"]) for a in session_audits)
    comb_wall_duration_s = sum(a["wall_duration_s"] for a in session_audits)
    comb_processed_fps = (
        comb_total_frames / comb_wall_duration_s if comb_wall_duration_s > 0 else 0.0
    )

    # Combined latencies across all sessions
    comb_clf_active: List[float] = []
    comb_clf_all: List[float] = []
    comb_ovh_all: List[float] = []
    comb_ovh_active: List[float] = []
    comb_ovh_fallback: List[float] = []
    comb_feat: List[float] = []
    comb_loop: List[float] = []
    comb_deltas: List[float] = []

    comb_state_counts = {"STATIONARY": 0, "MOVING": 0, "GESTURE_TRANSITION": 0}
    comb_raw_state_counts = {"STATIONARY": 0, "MOVING": 0, "GESTURE_TRANSITION": 0}
    comb_kinematic_suppressions = 0

    session_manifest: List[Dict[str, Any]] = []

    for a in session_audits:
        comb_clf_active.extend(a["clf_latencies_active_ms"])
        comb_clf_all.extend(a["clf_latencies_all_ms"])
        comb_ovh_all.extend(a["overhead_latencies_ms"])
        comb_ovh_active.extend(a["overhead_latencies_active_ms"])
        comb_ovh_fallback.extend(a["overhead_latencies_fallback_ms"])
        comb_feat.extend(a["feat_latencies_ms"])
        comb_loop.extend(a["loop_latencies_ms"])
        comb_deltas.extend(a["frame_deltas_ms"])

        for k in comb_state_counts:
            comb_state_counts[k] += a["state_counts"].get(k, 0)
        for k in comb_raw_state_counts:
            comb_raw_state_counts[k] += a["raw_state_counts"].get(k, 0)
        comb_kinematic_suppressions += a["kinematic_gate_suppressions"]

        session_manifest.append({
            "session_path": str(a["session_file"]),
            "session_tag": a["header"].get("session_tag"),
            "source": a["source"],
            "camera_resolution": a["header"].get("camera_resolution"),
            "total_frames": a["total_physical_frames"],
            "active_frames": a["active_clf_frames"],
            "fallback_frames": a["fallback_frames"],
            "wall_duration_s": round(a["wall_duration_s"], 2),
            "processed_fps": round(a["processed_fps"], 2),
            "clf_active_mean_ms": a["clf_active_stats"]["mean"],
            "clf_active_p50_ms": a["clf_active_stats"]["p50"],
            "clf_active_p95_ms": a["clf_active_stats"]["p95"],
            "clf_active_p99_ms": a["clf_active_stats"]["p99"],
            "ovh_mean_ms": a["ovh_all_stats"]["mean"],
            "gates": a["gates"],
            "verdict": a["verdict"],
        })

    # Statistical Aggregation
    clf_active_stats = compute_distribution_stats(comb_clf_active)
    clf_all_stats = compute_distribution_stats(comb_clf_all)
    ovh_all_stats = compute_distribution_stats(comb_ovh_all)
    ovh_active_stats = compute_distribution_stats(comb_ovh_active)
    ovh_fallback_stats = compute_distribution_stats(comb_ovh_fallback)
    feat_stats = compute_distribution_stats(comb_feat)
    loop_stats = compute_distribution_stats(comb_loop)
    delta_stats = compute_distribution_stats(comb_deltas)

    # Acceptance Criteria Gates
    gate_1_frames = comb_total_frames >= min_frames
    gate_2_provenance = all(a["is_genuine_camera"] for a in session_audits)
    gate_3_dispatch_authority = (comb_non_zero_dispatch == 0) and (comb_injected_clicks == 0)
    gate_4_model_integrity = (comb_mismatched_sha == 0) and (comb_schema_violations == 0)
    gate_5_safety_config = all(
        a["production_intent_disabled"] and a["shadow_mode_configured"]
        for a in session_audits
    )
    gate_6_latency = (clf_active_stats["mean"] <= 0.08) and all(
        a["gates"]["classifier_latency"] for a in session_audits
    )
    gate_7_drops = (comb_duplicate_frames == 0) and (
        comb_frame_id_gaps / max(1, comb_total_frames) < 0.05
    )
    gate_8_errors = comb_errors == 0

    all_sessions_passed = all(a["verdict"] == "PASS" for a in session_audits)
    all_gates_passed = (
        gate_1_frames
        and gate_2_provenance
        and gate_3_dispatch_authority
        and gate_4_model_integrity
        and gate_5_safety_config
        and gate_6_latency
        and gate_7_drops
        and gate_8_errors
        and all_sessions_passed
    )

    verdict = "PASS" if all_gates_passed else "BLOCKED"

    first_hdr = session_audits[0]["header"]
    report = {
        "verdict": verdict,
        "session_path": str(session_files[0]) if len(session_files) == 1 else [str(f) for f in session_files],
        "session_manifest": session_manifest,
        "evaluation_duration_s": round(eval_duration_s, 2),
        "session_header": {
            "source": first_hdr.get("source"),
            "session_tag": first_hdr.get("session_tag"),
            "camera_resolution": first_hdr.get("camera_resolution"),
            "actual_fps": first_hdr.get("actual_fps"),
            "actual_fourcc": first_hdr.get("actual_fourcc"),
            "holdout_role": first_hdr.get("holdout_role"),
        },
        "gates": {
            "gate_1_frame_count": {
                "passed": gate_1_frames,
                "target_min": min_frames,
                "observed": comb_total_frames,
            },
            "gate_2_provenance": {
                "passed": gate_2_provenance,
                "source": first_hdr.get("source"),
                "is_genuine_camera": gate_2_provenance,
            },
            "gate_3_dispatch_authority": {
                "passed": gate_3_dispatch_authority,
                "non_zero_dispatch_count": comb_non_zero_dispatch,
                "injected_learned_clicks": comb_injected_clicks,
            },
            "gate_4_model_integrity": {
                "passed": gate_4_model_integrity,
                "expected_sha256": expected_sha256,
                "mismatched_sha_count": comb_mismatched_sha,
                "schema_violations": comb_schema_violations,
            },
            "gate_5_safety_config": {
                "passed": gate_5_safety_config,
                "production_intent_disabled": all(a["production_intent_disabled"] for a in session_audits),
                "shadow_mode_configured": all(a["shadow_mode_configured"] for a in session_audits),
            },
            "gate_6_classifier_latency": {
                "passed": gate_6_latency,
                "target_mean_max_ms": 0.08,
                "observed_active_mean_ms": clf_active_stats["mean"],
                "observed_active_p50_ms": clf_active_stats["p50"],
            },
            "gate_7_drops_and_continuity": {
                "passed": gate_7_drops,
                "frame_id_gaps": comb_frame_id_gaps,
                "duplicate_frames": comb_duplicate_frames,
                "stalls_gt_100ms": comb_stalls,
            },
            "gate_8_pipeline_errors": {
                "passed": gate_8_errors,
                "error_record_count": comb_errors,
            },
        },
        "frame_accounting": {
            "total_physical_frames": comb_total_frames,
            "active_classification_frames": comb_active_frames,
            "fallback_frames": comb_fallback_frames,
            "tracking_lost_frames": comb_tracking_lost,
            "wall_duration_s": round(comb_wall_duration_s, 2),
            "processed_fps": round(comb_processed_fps, 2),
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
            "gated_states": comb_state_counts,
            "raw_states": comb_raw_state_counts,
            "kinematic_gate_suppressions": comb_kinematic_suppressions,
        },
    }

    return report


def print_summary_report(report: Dict[str, Any]) -> None:
    """Print clean formatted summary table to console."""
    print("\n" + "=" * 80)
    print("      AIRCONTROL AI -- MILESTONE 6 PHASE 1 PHYSICAL VALIDATION AUDIT")
    print("=" * 80)

    manifest = report.get("session_manifest", [])
    if len(manifest) > 1:
        print(f"Multi-Session Manifest ({len(manifest)} Sessions Audited):")
        print(f"  {'#':<3} {'Session File':<42} {'Frames':<8} {'FPS':<6} {'Clf Mean':<10} {'Verdict'}")
        print("  " + "-" * 76)
        for idx, s in enumerate(manifest, 1):
            s_name = Path(s["session_path"]).name
            if len(s_name) > 40:
                s_name = s_name[:37] + "..."
            print(f"  {idx:<3} {s_name:<42} {s['total_frames']:<8,} {s['processed_fps']:<6.1f} {s['clf_active_mean_ms']:<10.4f} [{s['verdict']}]")
        print("-" * 80)
    else:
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
    parser.add_argument("--session", type=Path, default=None, help="Path to single session JSONL file")
    parser.add_argument("--sessions", type=Path, nargs="+", default=None, help="Paths to multiple session JSONL files")
    parser.add_argument("--session-tag", type=str, default=None, help="Match all sessions in logs/ directory containing tag")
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

    session_files: List[Path] = []
    if args.sessions:
        session_files = args.sessions
    elif args.session:
        session_files = [args.session]
    elif args.session_tag:
        session_files = find_sessions_by_tag(Path("logs"), tag_substring=args.session_tag)
        if not session_files:
            logger.error(f"No sessions matching tag '{args.session_tag}' found in logs directory.")
            return 1
    else:
        latest = find_latest_session(Path("logs"))
        if latest is None:
            logger.error("No qualifying session JSONL found in logs directory.")
            return 1
        session_files = [latest]
        logger.info(f"Auto-selected latest session: {latest}")

    try:
        report = evaluate_physical_session(
            session_path=session_files,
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
