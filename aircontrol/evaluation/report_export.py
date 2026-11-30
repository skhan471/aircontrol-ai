"""Deterministic Single-Session & Paired A/B Benchmark Report Exporter (Milestone 7 Step 7.2).

Generates reproducible, self-contained Markdown (`.md`) and offline HTML (`.html`, print-to-PDF ready)
reports directly from AirControl AI `.jsonl` session recordings with zero external network dependencies.

Reuses core AirControl modules (`SessionRecorder`, `DeterministicReplayer`, `ActionDispatcher`,
`compute_file_sha256`, `ACCEPTED_CANDIDATE3_SHA256`, `ARBITER_TELEMETRY_SCHEMA_VERSION`) and handles
malformed/truncated JSONL lines or missing optional sections (non-canary / non-task logs) gracefully.

CLI usage:
    python -m aircontrol.evaluation.report_export --session logs/session_a.jsonl --format both
    python -m aircontrol.evaluation.report_export --session logs/arm_a.jsonl --compare logs/arm_b.jsonl --format both --output-dir logs/reports
"""

from __future__ import annotations

import argparse
import collections
from dataclasses import dataclass
from datetime import datetime, timezone
import html
import json
import math
from pathlib import Path
import sys
from typing import Any, Dict, List, Literal, Optional, Sequence, Tuple
import numpy as np

from aircontrol.control.dispatcher import ActionDispatcher
from aircontrol.core.logger import get_logger
from aircontrol.intent.arbiter import ARBITER_TELEMETRY_SCHEMA_VERSION
from aircontrol.intent.shadow import (
    ACCEPTED_CANDIDATE3_SHA256,
    compute_file_sha256,
)
from aircontrol.recording.replay import DeterministicReplayer

logger = get_logger("evaluation.report_export")

ReportFormat = Literal["md", "html", "both"]


@dataclass(frozen=True)
class ExportResult:
    """Result returned after exporting a single-session or paired A/B benchmark report."""

    mode: Literal["single", "paired_ab"]
    output_paths: Tuple[Path, ...]
    report_data: Dict[str, Any]
    markdown_text: Optional[str] = None
    html_text: Optional[str] = None


def _dist_stats(vals: Sequence[float]) -> Dict[str, Any]:
    """Compute canonical summary distribution statistics (mean, P50, P95, P99, max)."""
    if not vals:
        return {"count": 0, "mean": 0.0, "p50": 0.0, "p95": 0.0, "p99": 0.0, "max": 0.0}
    arr = np.asarray(vals, dtype=np.float64)
    return {
        "count": int(len(arr)),
        "mean": round(float(np.mean(arr)), 4),
        "p50": round(float(np.percentile(arr, 50)), 4),
        "p95": round(float(np.percentile(arr, 95)), 4),
        "p99": round(float(np.percentile(arr, 99)), 4),
        "max": round(float(np.max(arr)), 4),
    }


def load_session_resilient(
    file_path: Path,
) -> Tuple[Dict[str, Any], List[Dict[str, Any]], List[Dict[str, Any]], Dict[str, int]]:
    """Parse a JSONL session file safely, skipping malformed/truncated/non-object lines without crashing."""
    header: Dict[str, Any] = {}
    frames: List[Dict[str, Any]] = []
    events: List[Dict[str, Any]] = []
    stats = {"total_lines": 0, "total_records": 0, "malformed_lines": 0}

    path = Path(file_path)
    if not path.is_file():
        raise FileNotFoundError(f"Session file not found: {path}")

    with path.open("r", encoding="utf-8", errors="replace") as fh:
        for line_no, raw_line in enumerate(fh, start=1):
            clean = raw_line.strip()
            if not clean:
                continue
            stats["total_lines"] += 1
            try:
                record = json.loads(clean)
            except Exception as exc:
                stats["malformed_lines"] += 1
                logger.warning("Skipping malformed JSONL line %d in %s: %s", line_no, path.name, exc)
                continue

            if not isinstance(record, dict):
                stats["malformed_lines"] += 1
                logger.warning(
                    "Skipping non-object JSONL line %d (%s) in %s",
                    line_no,
                    type(record).__name__,
                    path.name,
                )
                continue

            stats["total_records"] += 1
            rec_type = record.get("type")
            if rec_type == "session_header":
                header = record
            elif rec_type == "frame":
                frames.append(record)
            else:
                events.append(record)

    return header, frames, events, stats


def _audit_os_button_balance(
    session_path: Path,
    header: Dict[str, Any],
    frames: List[Dict[str, Any]],
    run_replay_audit: bool = True,
) -> Dict[str, Any]:
    """Audit OS button press/release balance via DeterministicReplayer when possible, with frame telemetry fallback."""
    can_replay = (
        run_replay_audit
        and header.get("type") == "session_header"
        and bool(header.get("preset"))
        and len(frames) > 0
        and any(isinstance((lm := fr.get("landmarks")), list) and len(lm) == 21 for fr in frames[:50])
    )

    if can_replay:
        orig_process = ActionDispatcher.process_frame
        backend_ref: List[Any] = []
        os_unauth_down = 0
        os_dup_down = 0
        depth = 0

        def _audited_process(
            self_disp: ActionDispatcher,
            packet: Any,
            timestamp_s: Optional[float] = None,
        ) -> Any:
            nonlocal os_unauth_down, os_dup_down, depth
            if not backend_ref:
                backend_ref.append(self_disp.backend)
            backend_events: List[Any] = getattr(self_disp.backend, "events", [])
            before = len(backend_events)
            res = orig_process(self_disp, packet, timestamp_s=timestamp_s)
            new_evts = backend_events[before:]
            non_move = [e[0] for e in new_evts if e[0] != "move"]
            for ename in non_move:
                if ename == "mouse_down":
                    is_auth_dwell = (res.gesture_name == "DWELL_CLICK" and "click" in non_move)
                    if res.control_state.name != "ACTIVE_CONTROL" or (
                        res.pinch_event.name != "PINCH_DOWN" and not is_auth_dwell
                    ):
                        os_unauth_down += 1
                    if depth > 0:
                        os_dup_down += 1
                    depth += 1
                elif ename in ("mouse_up", "release_all"):
                    depth = 0
            return res

        ActionDispatcher.process_frame = _audited_process  # type: ignore[method-assign,assignment]
        try:
            rep = DeterministicReplayer().replay_session(session_path)
            if backend_ref:
                be = backend_ref[0]
                ev_counts = collections.Counter(e[0] for e in be.events)
                md = int(ev_counts.get("mouse_down", 0))
                mu = int(ev_counts.get("mouse_up", 0))
                held_list = sorted(list(be.held_buttons))
                return {
                    "source": "deterministic_replay",
                    "replay_deterministic": bool(rep.is_deterministic),
                    "mouse_down_count": md,
                    "mouse_up_count": mu,
                    "click_count": int(ev_counts.get("click", 0)),
                    "scroll_count": int(ev_counts.get("scroll", 0)),
                    "release_all_count": int(ev_counts.get("release_all", 0)),
                    "unauthorized_mouse_down": os_unauth_down,
                    "duplicate_mouse_down": os_dup_down,
                    "held_buttons_at_end": held_list,
                    "balanced_mouse_down_up": (md == mu and len(held_list) == 0),
                }
        except Exception as exc:
            logger.debug("Replay OS audit unavailable for %s (%s); falling back to telemetry scan.", session_path.name, exc)
        finally:
            ActionDispatcher.process_frame = orig_process  # type: ignore[method-assign]

    # Telemetry-derived OS button balance fallback (for synthetic/minimal JSONL logs without 21 landmarks)
    mouse_down = 0
    mouse_up = 0
    dwell_clicks = 0
    held_flag = False
    unauthorized = 0
    for fr in frames:
        ctrl = str(fr.get("control_state", "DISABLED"))
        act = bool(fr.get("action_dispatched", False))
        gest = str(fr.get("gesture", "NONE"))
        pinch_evt = str((fr.get("pinch") or {}).get("event", "NONE"))
        ia = fr.get("intent_arbiter") or {}
        vetoed = bool(ia.get("veto_click", False))

        if ctrl != "ACTIVE_CONTROL":
            if held_flag:
                mouse_up += 1
                held_flag = False
            if act and pinch_evt == "PINCH_DOWN":
                unauthorized += 1
            continue

        if gest == "DWELL_CLICK" and act:
            dwell_clicks += 1
            mouse_down += 1
            mouse_up += 1
        elif pinch_evt == "PINCH_DOWN" and act and not vetoed:
            mouse_down += 1
            held_flag = True
        elif pinch_evt == "PINCH_UP" and held_flag:
            mouse_up += 1
            held_flag = False

    return {
        "source": "frame_telemetry",
        "replay_deterministic": None,
        "mouse_down_count": mouse_down,
        "mouse_up_count": mouse_up,
        "click_count": dwell_clicks,
        "scroll_count": 0,
        "release_all_count": 0,
        "unauthorized_mouse_down": unauthorized,
        "duplicate_mouse_down": 0,
        "held_buttons_at_end": ["LEFT"] if held_flag else [],
        "balanced_mouse_down_up": (mouse_down == mouse_up and not held_flag),
    }


def _analyze_canary_section(
    frames: List[Dict[str, Any]],
    error_count: int,
    os_audit: Dict[str, Any],
    expected_sha: str = ACCEPTED_CANDIDATE3_SHA256,
) -> Dict[str, Any]:
    """Extract Canary arbiter accounting when `intent_arbiter` records exist."""
    arbiter_frames = [fr for fr in frames if isinstance(fr.get("intent_arbiter"), dict)]
    if not arbiter_frames:
        return {"present": False}

    expected_clean = expected_sha.strip().lower()
    decisions: collections.Counter[str] = collections.Counter()
    fallback_reasons: collections.Counter[str] = collections.Counter()
    clf_active: List[float] = []
    ovh_active: List[float] = []
    static_remapped = 0
    schema_violations = 0
    sha_mismatches = 0
    non_active_leaks = 0
    drag_frames = 0
    drag_interrupted = 0
    allow_without_pinch = 0
    model_version: Optional[str] = None
    observed_sha: Optional[str] = None

    for fr in arbiter_frames:
        ia = fr["intent_arbiter"]
        if ia.get("schema_version") != ARBITER_TELEMETRY_SCHEMA_VERSION:
            schema_violations += 1
        if model_version is None and ia.get("model_version"):
            model_version = str(ia.get("model_version"))
        sha = str(ia.get("model_sha256", "")).strip().lower()
        if sha:
            if observed_sha is None:
                observed_sha = sha
            if sha != expected_clean:
                sha_mismatches += 1
        else:
            sha_mismatches += 1

        dec = str(ia.get("arbitration_decision", "UNKNOWN"))
        decisions[dec] += 1
        is_fb = bool(ia.get("is_fallback", False))
        if is_fb:
            fallback_reasons[str(ia.get("fallback_reason") or "unknown")] += 1

        timing = ia.get("timing_ms") or {}
        c_ms = float(timing.get("classifier_ms", 0.0) or 0.0)
        o_ms = float(timing.get("arbiter_overhead_ms", 0.0) or 0.0)
        if not is_fb:
            clf_active.append(c_ms)
            ovh_active.append(o_ms)

        ac = ia.get("active_closing") or {}
        if ac.get("static_hover_remapped"):
            static_remapped += 1

        ctrl = str(fr.get("control_state", "DISABLED"))
        gest = str(fr.get("gesture", "NONE"))
        pinch_evt = str((fr.get("pinch") or {}).get("event", "NONE"))
        act_disp = bool(fr.get("action_dispatched", False))

        if ctrl != "ACTIVE_CONTROL" and act_disp:
            non_active_leaks += 1
        if dec == "ALLOW_CLICK" and pinch_evt != "PINCH_DOWN":
            allow_without_pinch += 1
        if ctrl == "ACTIVE_CONTROL" and gest in ("PINCH_LATCH", "PINCH_DRAG", "PINCH_RELEASE"):
            drag_frames += 1
            if bool(ia.get("veto_click", False)) or dec != "PRESERVE_DRAG":
                drag_interrupted += 1

    allow_clicks = int(decisions.get("ALLOW_CLICK", 0))
    veto_clicks = int(decisions.get("VETO_CLICK", 0))
    total_pd = allow_clicks + veto_clicks
    retention_pct = round((allow_clicks / total_pd) * 100.0, 2) if total_pd > 0 else 100.0

    safety_zero_errors = (
        error_count == 0
        and schema_violations == 0
        and non_active_leaks == 0
        and drag_interrupted == 0
        and allow_without_pinch == 0
        and int(os_audit.get("unauthorized_mouse_down", 0)) == 0
        and len(os_audit.get("held_buttons_at_end", [])) == 0
    )

    return {
        "present": True,
        "arbiter_frames": len(arbiter_frames),
        "active_frames": len(clf_active),
        "fallback_and_lockout_frames": len(arbiter_frames) - len(clf_active),
        "model_version": model_version or "unknown",
        "model_sha256": observed_sha or "missing",
        "model_sha256_expected": expected_clean,
        "model_sha256_verified": (sha_mismatches == 0 and observed_sha == expected_clean),
        "schema_violations": schema_violations,
        "sha_mismatches": sha_mismatches,
        "decisions": {
            "ALLOW_CLICK": allow_clicks,
            "VETO_CLICK": veto_clicks,
            "PRESERVE_DRAG": int(decisions.get("PRESERVE_DRAG", 0)),
            "OBSERVE_HOVER": int(decisions.get("OBSERVE_HOVER", 0)),
            "SAFETY_LOCKOUT": int(decisions.get("SAFETY_LOCKOUT", 0)),
            "FALLBACK_ZERO_AUTHORITY": int(decisions.get("FALLBACK_ZERO_AUTHORITY", 0)),
        },
        "click_retention_pct": retention_pct,
        "static_hover_remapped": static_remapped,
        "fallback_reason_counts": dict(fallback_reasons),
        "classifier_ms": _dist_stats(clf_active),
        "arbiter_overhead_ms": _dist_stats(ovh_active),
        "non_active_action_leaks": non_active_leaks,
        "drag_frames": drag_frames,
        "drag_interrupted": drag_interrupted,
        "allow_click_without_pinch_down": allow_without_pinch,
        "pipeline_error_records": error_count,
        "os_button_audit": os_audit,
        "zero_error_verified": safety_zero_errors,
    }


def _analyze_task_section(
    frames: List[Dict[str, Any]],
    events: List[Dict[str, Any]],
) -> Dict[str, Any]:
    """Extract canonical Milestone 4 Fitts' / completion / overshoot / jitter / false-click metrics."""
    trial_ends = [
        e for e in events
        if e.get("type") == "task_event" and e.get("event_subtype") == "trial_end"
    ]
    if not trial_ends:
        return {"present": False}

    # Group tracked cursor positions by trial_id for HOLD_STILL stationary RMS jitter
    positions_by_trial: Dict[str, List[Tuple[float, float]]] = {}
    for fr in frames:
        if not fr.get("has_tracking", False):
            continue
        t_info = fr.get("task_info") or fr.get("task_ground_truth")
        if not isinstance(t_info, dict):
            continue
        tid = str(t_info.get("trial_id", ""))
        cur = fr.get("cursor_screen")
        if tid and isinstance(cur, list) and len(cur) == 2:
            positions_by_trial.setdefault(tid, []).append((float(cur[0]), float(cur[1])))

    target_trials = 0
    target_success = 0
    target_miss = 0
    target_timeout = 0
    missed_clicks_total = 0

    all_target_acq_ms: List[float] = []
    fitts_acq_ms: List[float] = []
    fitts_throughputs: List[float] = []
    fitts_distances: List[float] = []
    fitts_mt_s: List[float] = []
    fitts_sel_errors: List[float] = []
    fitts_success = 0
    fitts_total = 0

    overshoot_px_vals: List[float] = []
    overshoot_flags: List[float] = []
    jitter_rms_vals: List[float] = []
    slow_trace_rms_vals: List[float] = []

    false_by_task: collections.Counter[str] = collections.Counter()
    non_click_false_total = 0
    non_click_duration_s = 0.0
    diagnostic_dwell_outcomes: List[Dict[str, Any]] = []
    trials_by_id: Dict[str, Dict[str, Any]] = {}

    for te in trial_ends:
        t_name = str(te.get("task_name", ""))
        t_id = str(te.get("trial_id", ""))
        outcome = str(te.get("outcome", ""))
        acq_s = max(1e-3, float(te.get("acquisition_time_s", 0.0) or 0.0))
        acq_ms = float(te.get("acquisition_time_ms", acq_s * 1000.0) or (acq_s * 1000.0))
        f_id = float(te.get("fitts_id", 0.0) or 0.0)
        width_px = float(te.get("target_width_px", 64.0) or 64.0)
        dist_px = float(te.get("movement_distance_px", 0.0) or 0.0)
        overshoot_val = float(te.get("max_overshoot_px", 0.0) or 0.0)
        missed_cnt = int(te.get("missed_clicks_count", 0) or 0)
        false_cnt = int(te.get("false_clicks_count", 0) or 0)
        sel_err = te.get("selection_error_px")

        tp_val: Optional[float] = None
        if t_name in ("TARGET_ACQUISITION", "PINCH_ON_TARGET"):
            target_trials += 1
            missed_clicks_total += missed_cnt
            overshoot_px_vals.append(overshoot_val)
            overshoot_flags.append(100.0 if overshoot_val > (width_px * 0.5) else 0.0)

            is_succ = (outcome == "SUCCESS")
            if is_succ:
                target_success += 1
                all_target_acq_ms.append(acq_ms)
            elif outcome == "TIMEOUT":
                target_timeout += 1
            else:
                target_miss += 1

            if t_name == "TARGET_ACQUISITION":
                fitts_total += 1
                tp_val = (f_id / acq_s) if (is_succ and f_id > 0.0) else 0.0
                fitts_throughputs.append(tp_val)
                if is_succ:
                    fitts_success += 1
                    fitts_acq_ms.append(acq_ms)
                    fitts_distances.append(dist_px)
                    fitts_mt_s.append(acq_s)
                    if sel_err is not None:
                        fitts_sel_errors.append(float(sel_err))

        elif t_name == "HOLD_STILL":
            non_click_false_total += false_cnt
            non_click_duration_s += acq_s
            false_by_task["HOLD_STILL"] += false_cnt
            pts = positions_by_trial.get(t_id, [])
            if len(pts) > 10:
                pts_settled = np.asarray(pts[10:], dtype=np.float64)
            elif len(pts) >= 2:
                pts_settled = np.asarray(pts, dtype=np.float64)
            else:
                pts_settled = None
            if pts_settled is not None and len(pts_settled) >= 2:
                mean_pt = np.mean(pts_settled, axis=0)
                rms_px = float(np.sqrt(np.mean(np.sum((pts_settled - mean_pt) ** 2, axis=1))))
                jitter_rms_vals.append(rms_px)
            elif te.get("jitter_rms_px") is not None:
                jitter_rms_vals.append(float(te["jitter_rms_px"]))

        elif t_name == "SLOW_TRACE":
            non_click_false_total += false_cnt
            non_click_duration_s += acq_s
            false_by_task["SLOW_TRACE"] += false_cnt
            if te.get("trace_rms_error_px") is not None:
                slow_trace_rms_vals.append(float(te["trace_rms_error_px"]))

        elif t_name == "DISTRACTORS":
            non_click_false_total += false_cnt
            non_click_duration_s += acq_s
            false_by_task["DISTRACTORS"] += false_cnt

        elif t_name == "DIAGNOSTIC_DWELL":
            diagnostic_dwell_outcomes.append({
                "trial_id": t_id,
                "outcome": outcome,
                "acquisition_time_ms": round(acq_ms, 2),
                "false_clicks": false_cnt,
            })

        trials_by_id[t_id] = {
            "trial_id": t_id,
            "task_name": t_name,
            "outcome": outcome,
            "acquisition_time_ms": round(acq_ms, 2),
            "fitts_id": round(f_id, 4),
            "throughput_bits_s": round(tp_val, 4) if tp_val is not None else None,
            "max_overshoot_px": round(overshoot_val, 2),
            "missed_clicks": missed_cnt,
            "false_clicks": false_cnt,
        }

    # ISO 9241-411 Effective Throughput (ID_e / MT_e) when Fitts' successes and errors are logged
    iso_tp: Optional[float] = None
    if len(fitts_sel_errors) >= 2 and fitts_distances and fitts_mt_s:
        sd_err = float(np.std(np.asarray(fitts_sel_errors, dtype=np.float64), ddof=1))
        we = max(1.0, 4.133 * sd_err)
        mean_d = float(np.mean(fitts_distances))
        mean_mt_s = max(1e-3, float(np.mean(fitts_mt_s)))
        id_e = math.log2(mean_d / we + 1.0)
        iso_tp = round(id_e / mean_mt_s, 4)

    completion_pct = round((target_success / target_trials) * 100.0, 2) if target_trials > 0 else None
    error_pct = round(((target_miss + target_timeout) / target_trials) * 100.0, 2) if target_trials > 0 else None
    false_per_min = (
        round((non_click_false_total / non_click_duration_s) * 60.0, 2)
        if non_click_duration_s > 0.0
        else None
    )

    return {
        "present": True,
        "total_trials": len(trial_ends),
        "target_trials": target_trials,
        "target_success": target_success,
        "target_miss": target_miss,
        "target_timeout": target_timeout,
        "completion_rate_pct": completion_pct,
        "target_error_rate_pct": error_pct,
        "missed_clicks_total": missed_clicks_total,
        "all_target_acq_time_ms_mean": round(float(np.mean(all_target_acq_ms)), 2) if all_target_acq_ms else None,
        "fitts_trials": fitts_total,
        "fitts_success": fitts_success,
        "fitts_acq_time_ms_mean": round(float(np.mean(fitts_acq_ms)), 2) if fitts_acq_ms else None,
        "fitts_throughput_bits_s_mean": round(float(np.mean(fitts_throughputs)), 4) if fitts_throughputs else None,
        "iso_effective_throughput_bits_s": iso_tp,
        "overshoot_px_mean": round(float(np.mean(overshoot_px_vals)), 2) if overshoot_px_vals else None,
        "overshoot_rate_pct": round(float(np.mean(overshoot_flags)), 2) if overshoot_flags else None,
        "stationary_jitter_rms_px_mean": round(float(np.mean(jitter_rms_vals)), 2) if jitter_rms_vals else None,
        "slow_trace_rms_px_mean": round(float(np.mean(slow_trace_rms_vals)), 2) if slow_trace_rms_vals else None,
        "false_activations_total": non_click_false_total,
        "false_activations_per_min": false_per_min,
        "false_activations_by_task": {
            "HOLD_STILL": int(false_by_task.get("HOLD_STILL", 0)),
            "SLOW_TRACE": int(false_by_task.get("SLOW_TRACE", 0)),
            "DISTRACTORS": int(false_by_task.get("DISTRACTORS", 0)),
        },
        "diagnostic_dwell_outcomes": diagnostic_dwell_outcomes,
        "trials_by_id": trials_by_id,
    }


def analyze_session(
    session_path: Path,
    run_os_audit: bool = True,
) -> Dict[str, Any]:
    """Compute complete provenance, pacing, Gate 7 continuity, Canary safety, and task metrics for one session."""
    path = Path(session_path)
    header, frames, events, parse_stats = load_session_resilient(path)
    n_frames = len(frames)

    fids = [int(fr.get("frame_id", idx + 1)) for idx, fr in enumerate(frames)]
    gaps: List[int] = []
    dups = 0
    for i in range(1, len(fids)):
        d = fids[i] - fids[i - 1]
        if d == 0:
            dups += 1
        elif d > 1:
            gaps.append(d - 1)
    total_captured = (fids[-1] - fids[0] + 1) if fids else 0
    total_gaps = sum(gaps)
    gap_pct_processed = round((total_gaps / max(1, n_frames)) * 100.0, 4) if n_frames else 0.0
    gap_pct_captured = round((total_gaps / max(1, total_captured)) * 100.0, 4) if total_captured else 0.0

    # Duration from capture timestamps (falling back to dispatch timestamps)
    cap_ns = [
        int((fr.get("timestamps") or {}).get("capture_end_ns") or 0)
        for fr in frames
        if (fr.get("timestamps") or {}).get("capture_end_ns")
    ]
    disp_ns = [
        int((fr.get("timestamps") or {}).get("dispatch_end_ns") or 0)
        for fr in frames
        if (fr.get("timestamps") or {}).get("dispatch_end_ns")
    ]
    ts_ref = cap_ns if len(cap_ns) >= 2 else disp_ns
    dur_s = max(0.0, (ts_ref[-1] - ts_ref[0]) / 1e9) if len(ts_ref) >= 2 else 0.0

    cap_dt_ms = [(cap_ns[i] - cap_ns[i - 1]) / 1e6 for i in range(1, len(cap_ns)) if cap_ns[i] > cap_ns[i - 1]]
    stalls_cap = sum(1 for dt in cap_dt_ms if dt > 100.0)

    def _lat_vals(key: str) -> List[float]:
        out: List[float] = []
        for fr in frames:
            val = (fr.get("latency_ms") or {}).get(key)
            if val is not None:
                try:
                    out.append(float(val))
                except (TypeError, ValueError):
                    pass
        return out

    cap_stats = _dist_stats(_lat_vals("capture_ms"))
    inf_stats = _dist_stats(_lat_vals("infer_ms"))
    qw_stats = _dist_stats(_lat_vals("queue_wait_ms"))
    loop_stats = _dist_stats(_lat_vals("loop_ms"))

    processed_fps = round(n_frames / dur_s, 2) if dur_s > 0.0 else 0.0
    capture_fps = round(total_captured / dur_s, 2) if dur_s > 0.0 else (
        round(1000.0 / cap_stats["mean"], 2) if cap_stats["mean"] > 0.0 else 0.0
    )

    infer_mean = float(inf_stats["mean"])
    auto_exposure_bottleneck = (
        (0.0 < capture_fps < 25.0)
        and (inf_stats["count"] > 0 and infer_mean < 25.0)
    )
    if auto_exposure_bottleneck:
        exposure_diag_status = "WARN"
        exposure_diag_msg = (
            f"DirectShow Auto-Exposure Bottleneck detected: Capture FPS {capture_fps:.2f} (<25.0) "
            f"while infer_ms mean is {infer_mean:.2f} ms (<25.0 ms, zero CPU bottleneck)."
        )
    elif capture_fps >= 25.0:
        exposure_diag_status = "PASS"
        exposure_diag_msg = f"Healthy capture cadence ({capture_fps:.2f} FPS >= 25.0 FPS)."
    else:
        exposure_diag_status = "INFO"
        exposure_diag_msg = (
            f"Capture FPS {capture_fps:.2f} FPS (infer_ms mean {infer_mean:.2f} ms)."
            if n_frames > 0
            else "No frame timestamps available."
        )

    tracked_frames = sum(1 for fr in frames if fr.get("has_tracking", False))
    tracking_coverage_pct = round((tracked_frames / n_frames) * 100.0, 2) if n_frames > 0 else 0.0

    state_transitions = [e for e in events if e.get("type") == "state_transition"]
    suspensions = [e for e in state_transitions if e.get("new_state") == "SUSPENDED"]
    error_records = [e for e in events if e.get("type") == "error"]

    cfg = header.get("config") or {}
    cam = cfg.get("camera") or {}
    intent_cfg = cfg.get("intent") or {}
    mapping_cfg = cfg.get("mapping") or {}

    os_audit = _audit_os_button_balance(path, header, frames, run_replay_audit=run_os_audit)
    canary = _analyze_canary_section(frames, len(error_records), os_audit)
    tasks = _analyze_task_section(frames, events)

    gate7_pass = (gap_pct_processed < 5.0) and (dups == 0)

    return {
        "provenance": {
            "filename": path.name,
            "file_path": str(path.resolve()),
            "bytes": path.stat().st_size,
            "sha256": compute_file_sha256(path),
            "session_id": header.get("session_id") or "N/A",
            "session_tag": header.get("session_tag") or "N/A",
            "created_at": header.get("created_at") or "N/A",
            "source": header.get("source") or "N/A",
            "preset": header.get("preset") or "unknown",
            "intent_mode": intent_cfg.get("mode") or ("shadow" if intent_cfg.get("shadow_mode") else "rule"),
            "calibration_file": mapping_cfg.get("calibration_file") or None,
            "calibration_valid": bool(mapping_cfg.get("calibration_valid", False)),
            "camera_resolution": header.get("camera_resolution"),
            "actual_fourcc": header.get("actual_fourcc") or "N/A",
            "camera_exposure": cam.get("exposure"),
            "queue_size": cam.get("queue_size"),
            "total_records": parse_stats["total_records"],
            "total_frames": n_frames,
            "tracked_frames": tracked_frames,
            "malformed_lines": parse_stats["malformed_lines"],
            "duration_s": round(dur_s, 2),
        },
        "pacing_and_exposure": {
            "capture_fps": capture_fps,
            "processed_fps": processed_fps,
            "capture_ms": cap_stats,
            "infer_ms": inf_stats,
            "queue_wait_ms": qw_stats,
            "loop_ms": loop_stats,
            "auto_exposure_bottleneck": auto_exposure_bottleneck,
            "exposure_diagnostic_status": exposure_diag_status,
            "exposure_diagnostic_message": exposure_diag_msg,
        },
        "gate7_continuity": {
            "frame_id_gaps": total_gaps,
            "gap_pct_processed": gap_pct_processed,
            "gap_pct_captured": gap_pct_captured,
            "max_gap": max(gaps) if gaps else 0,
            "duplicate_frames": dups,
            "tracking_coverage_pct": tracking_coverage_pct,
            "tracking_loss_suspensions": len(suspensions),
            "stalls_gt_100ms_capture": stalls_cap,
            "pipeline_error_records": len(error_records),
            "gate7_pass": gate7_pass,
        },
        "os_button_audit": os_audit,
        "canary_safety": canary,
        "task_metrics": tasks,
    }


def _safe_delta(val_b: Optional[float], val_a: Optional[float], ndigits: int = 4) -> Optional[float]:
    if val_a is None or val_b is None:
        return None
    return round(float(val_b) - float(val_a), ndigits)


def analyze_paired_ab(
    arm_a_path: Path,
    arm_b_path: Path,
    run_os_audit: bool = True,
) -> Dict[str, Any]:
    """Build a complete Paired A/B report comparing Baseline Arm A vs. Candidate Arm B."""
    arm_a = analyze_session(arm_a_path, run_os_audit=run_os_audit)
    arm_b = analyze_session(arm_b_path, run_os_audit=run_os_audit)

    pa, pb = arm_a["pacing_and_exposure"], arm_b["pacing_and_exposure"]
    ga, gb = arm_a["gate7_continuity"], arm_b["gate7_continuity"]
    ta, tb = arm_a["task_metrics"], arm_b["task_metrics"]

    pacing_deltas = {
        "capture_fps_delta": _safe_delta(pb["capture_fps"], pa["capture_fps"], 2),
        "processed_fps_delta": _safe_delta(pb["processed_fps"], pa["processed_fps"], 2),
        "capture_ms_mean_delta": _safe_delta(pb["capture_ms"]["mean"], pa["capture_ms"]["mean"], 2),
        "infer_ms_mean_delta": _safe_delta(pb["infer_ms"]["mean"], pa["infer_ms"]["mean"], 2),
        "loop_ms_mean_delta": _safe_delta(pb["loop_ms"]["mean"], pa["loop_ms"]["mean"], 2),
        "queue_wait_p50_delta": _safe_delta(pb["queue_wait_ms"]["p50"], pa["queue_wait_ms"]["p50"], 4),
        "gap_pct_delta": _safe_delta(gb["gap_pct_processed"], ga["gap_pct_processed"], 4),
        "suspensions_delta": int(gb["tracking_loss_suspensions"]) - int(ga["tracking_loss_suspensions"]),
    }

    task_deltas: Optional[Dict[str, Any]] = None
    if ta.get("present") and tb.get("present"):
        ids_a = set((ta.get("trials_by_id") or {}).keys())
        ids_b = set((tb.get("trials_by_id") or {}).keys())
        matched_ids = sorted(ids_a.intersection(ids_b))
        fa = ta.get("false_activations_by_task") or {}
        fb = tb.get("false_activations_by_task") or {}
        task_deltas = {
            "matched_trial_count": len(matched_ids),
            "completion_rate_pct_delta": _safe_delta(tb["completion_rate_pct"], ta["completion_rate_pct"], 2),
            "target_error_rate_pct_delta": _safe_delta(tb["target_error_rate_pct"], ta["target_error_rate_pct"], 2),
            "missed_clicks_delta": int(tb["missed_clicks_total"]) - int(ta["missed_clicks_total"]),
            "all_target_acq_time_ms_delta": _safe_delta(tb["all_target_acq_time_ms_mean"], ta["all_target_acq_time_ms_mean"], 2),
            "fitts_acq_time_ms_delta": _safe_delta(tb["fitts_acq_time_ms_mean"], ta["fitts_acq_time_ms_mean"], 2),
            "fitts_throughput_bits_s_delta": _safe_delta(tb["fitts_throughput_bits_s_mean"], ta["fitts_throughput_bits_s_mean"], 4),
            "iso_effective_throughput_delta": _safe_delta(tb["iso_effective_throughput_bits_s"], ta["iso_effective_throughput_bits_s"], 4),
            "overshoot_px_delta": _safe_delta(tb["overshoot_px_mean"], ta["overshoot_px_mean"], 2),
            "stationary_jitter_rms_px_delta": _safe_delta(tb["stationary_jitter_rms_px_mean"], ta["stationary_jitter_rms_px_mean"], 2),
            "false_activations_total_delta": int(tb["false_activations_total"]) - int(ta["false_activations_total"]),
            "hold_still_false_clicks_delta": int(fb.get("HOLD_STILL", 0)) - int(fa.get("HOLD_STILL", 0)),
            "distractors_false_clicks_delta": int(fb.get("DISTRACTORS", 0)) - int(fa.get("DISTRACTORS", 0)),
        }

    return {
        "mode": "paired_ab",
        "generated_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC"),
        "arm_a": arm_a,
        "arm_b": arm_b,
        "deltas_b_minus_a": {
            "pacing": pacing_deltas,
            "tasks": task_deltas,
        },
    }


def _fmt(val: Any, suffix: str = "", digits: int = 2, signed: bool = False) -> str:
    if val is None:
        return "N/A"
    if isinstance(val, bool):
        return "Yes" if val else "No"
    if isinstance(val, int):
        return f"{val:+d}{suffix}" if signed else f"{val:,}{suffix}"
    if isinstance(val, float):
        fmt_str = f"{{:{'+' if signed else ''}.{digits}f}}"
        return f"{fmt_str.format(val)}{suffix}"
    return f"{val}{suffix}"


def _render_single_markdown_body(session: Dict[str, Any], heading_prefix: str = "") -> List[str]:
    prov = session["provenance"]
    pace = session["pacing_and_exposure"]
    g7 = session["gate7_continuity"]
    canary = session["canary_safety"]
    tasks = session["task_metrics"]
    os_audit = session["os_button_audit"]

    p = f"{heading_prefix} — " if heading_prefix else ""
    lines: List[str] = []

    # 1. Provenance
    lines.append(f"## {p}1. Immutable Provenance")
    lines.append("")
    lines.append("| Field | Value |")
    lines.append("| :--- | :--- |")
    lines.append(f"| **Filename** | `{prov['filename']}` |")
    lines.append(f"| **Byte Size** | `{prov['bytes']:,}` bytes |")
    lines.append(f"| **SHA-256 Digest** | `{prov['sha256']}` |")
    lines.append(f"| **Session ID / Tag** | `{prov['session_id']}` / `{prov['session_tag']}` |")
    lines.append(f"| **Created At / Source** | `{prov['created_at']}` / `{prov['source']}` |")
    lines.append(f"| **Preset / Intent Mode** | `{prov['preset']}` / `{prov['intent_mode']}` |")
    cal_label = (
        f"`{Path(prov['calibration_file']).name}` ({'Valid' if prov['calibration_valid'] else 'Invalid'})"
        if prov["calibration_file"]
        else "Default (None)"
    )
    lines.append(f"| **Calibration** | {cal_label} |")
    exp_label = "Auto (`None`)" if prov["camera_exposure"] is None else f"Manual (`{prov['camera_exposure']}`)"
    lines.append(f"| **Camera Exposure / FOURCC / Queue** | {exp_label} / `{prov['actual_fourcc']}` / `Q={prov['queue_size']}` |")
    lines.append(
        f"| **Duration / Records / Frames** | `{prov['duration_s']:.2f} s` / `{prov['total_records']:,}` records / `{prov['total_frames']:,}` frames (`{prov['malformed_lines']}` malformed skipped) |"
    )
    lines.append("")

    # 2. Pacing & Exposure Diagnostics
    lines.append(f"## {p}2. Capture vs. Inference Pacing & Exposure Diagnostics")
    lines.append("")
    lines.append(f"- **Capture FPS:** `{pace['capture_fps']:.2f} FPS` | **Processed FPS:** `{pace['processed_fps']:.2f} FPS`")
    lines.append(
        f"- **Exposure Diagnostic (`{pace['exposure_diagnostic_status']}`):** {pace['exposure_diagnostic_message']}"
    )
    lines.append("")
    lines.append("| Stage Metric (ms) | Count | Mean | P50 | P95 | P99 | Max |")
    lines.append("| :--- | :---: | :---: | :---: | :---: | :---: | :---: |")
    for label, key in (
        ("`capture_ms`", "capture_ms"),
        ("`infer_ms`", "infer_ms"),
        ("`queue_wait_ms`", "queue_wait_ms"),
        ("`loop_ms`", "loop_ms"),
    ):
        st = pace[key]
        lines.append(
            f"| {label} | `{st['count']:,}` | `{st['mean']:.2f}` | `{st['p50']:.2f}` | `{st['p95']:.2f}` | `{st['p99']:.2f}` | `{st['max']:.2f}` |"
        )
    lines.append("")

    # 3. Gate 7 Continuity & Stability
    lines.append(f"## {p}3. Gate 7 Continuity & Stability")
    lines.append("")
    g7_badge = "PASS" if g7["gate7_pass"] else "WARN"
    lines.append(f"- **Gate 7 Continuity Status:** **`{g7_badge}`** (`< 5.0%` gaps and `0` duplicates)")
    lines.append("")
    lines.append("| Metric | Value |")
    lines.append("| :--- | :---: |")
    lines.append(f"| **`frame_id` Gaps (Count / % / Max Gap)** | `{g7['frame_id_gaps']:,}` (`{g7['gap_pct_processed']:.4f}%`, max `{g7['max_gap']}`) |")
    lines.append(f"| **Duplicate Frames** | `{g7['duplicate_frames']:,}` |")
    lines.append(f"| **Tracking Coverage** | `{g7['tracking_coverage_pct']:.2f}%` (`{prov['tracked_frames']:,} / {prov['total_frames']:,}`) |")
    lines.append(f"| **Tracking-Loss Suspensions** | `{g7['tracking_loss_suspensions']:,}` |")
    lines.append(f"| **Capture Stalls `> 100 ms` / Pipeline Errors** | `{g7['stalls_gt_100ms_capture']:,}` / `{g7['pipeline_error_records']:,}` |")
    lines.append(
        f"| **OS Button Balance (`{os_audit['source']}`)** | `mouse_down={os_audit['mouse_down_count']}`, `mouse_up={os_audit['mouse_up_count']}`, `held={os_audit['held_buttons_at_end']}`, `balanced={os_audit['balanced_mouse_down_up']}` |"
    )
    lines.append("")

    # 4. Canary Arbiter & Safety Accounting (optional)
    if canary.get("present"):
        lines.append(f"## {p}4. Canary Arbiter & Safety Accounting")
        lines.append("")
        sha_badge = "PASS" if canary["model_sha256_verified"] else "WARN"
        err_badge = "PASS" if canary["zero_error_verified"] else "WARN"
        lines.append(
            f"- **Model Version:** `{canary['model_version']}` | **SHA-256 Check (`{sha_badge}`):** `{canary['model_sha256']}`"
        )
        lines.append(
            f"- **Zero-Error Safety Verification (`{err_badge}`):** errors=`{canary['pipeline_error_records']}`, "
            f"non-active leaks=`{canary['non_active_action_leaks']}`, drag interruptions=`{canary['drag_interrupted']}/{canary['drag_frames']}`, "
            f"OS balance `mouse_down={os_audit['mouse_down_count']}` / `mouse_up={os_audit['mouse_up_count']}` (held=`{os_audit['held_buttons_at_end']}`)"
        )
        lines.append("")
        dec = canary["decisions"]
        lines.append("| Canary Metric | Value |")
        lines.append("| :--- | :---: |")
        lines.append(f"| **Active / Fallback+Lockout Frames** | `{canary['active_frames']:,}` / `{canary['fallback_and_lockout_frames']:,}` |")
        lines.append(f"| **`ALLOW_CLICK` / `VETO_CLICK` (Retention)** | `{dec['ALLOW_CLICK']:,}` / `{dec['VETO_CLICK']:,}` (`{canary['click_retention_pct']:.2f}%`) |")
        lines.append(f"| **`PRESERVE_DRAG` / `OBSERVE_HOVER`** | `{dec['PRESERVE_DRAG']:,}` / `{dec['OBSERVE_HOVER']:,}` |")
        lines.append(f"| **`SAFETY_LOCKOUT` / `FALLBACK_ZERO_AUTHORITY`** | `{dec['SAFETY_LOCKOUT']:,}` / `{dec['FALLBACK_ZERO_AUTHORITY']:,}` |")
        lines.append(f"| **`static_hover_remapped`** | `{canary['static_hover_remapped']:,}` |")
        lines.append(
            f"| **Nested `classifier_ms` (Mean / P95)** | `{canary['classifier_ms']['mean']:.4f} ms` / `{canary['classifier_ms']['p95']:.4f} ms` |"
        )
        lines.append(
            f"| **Nested `arbiter_overhead_ms` (Mean / P95)** | `{canary['arbiter_overhead_ms']['mean']:.4f} ms` / `{canary['arbiter_overhead_ms']['p95']:.4f} ms` |"
        )
        lines.append("")

    # 5. Task & Usability Metrics (optional)
    if tasks.get("present"):
        lines.append(f"## {p}5. Task & Usability Metrics")
        lines.append("")
        fb = tasks["false_activations_by_task"]
        lines.append("| Task / Usability Metric | Value |")
        lines.append("| :--- | :---: |")
        lines.append(
            f"| **Target Completion Rate** | `{_fmt(tasks['completion_rate_pct'], '%')}` (`{tasks['target_success']}/{tasks['target_trials']}`, miss=`{tasks['target_miss']}`, timeout=`{tasks['target_timeout']}`) |"
        )
        lines.append(f"| **Target Error Rate / Missed Clicks** | `{_fmt(tasks['target_error_rate_pct'], '%')}` / `{tasks['missed_clicks_total']}` |")
        lines.append(f"| **Mean Acquisition Time (All Target / Fitts)** | `{_fmt(tasks['all_target_acq_time_ms_mean'], ' ms')}` / `{_fmt(tasks['fitts_acq_time_ms_mean'], ' ms')}` |")
        lines.append(
            f"| **Fitts' Throughput (Per-Trial / ISO Effective)** | `{_fmt(tasks['fitts_throughput_bits_s_mean'], ' bits/s', 4)}` / `{_fmt(tasks['iso_effective_throughput_bits_s'], ' bits/s', 4)}` |"
        )
        lines.append(f"| **Overshoot (Mean px / Rate %)** | `{_fmt(tasks['overshoot_px_mean'], ' px')}` / `{_fmt(tasks['overshoot_rate_pct'], '%')}` |")
        lines.append(
            f"| **Stationary Jitter RMS / Slow Trace RMS** | `{_fmt(tasks['stationary_jitter_rms_px_mean'], ' px')}` / `{_fmt(tasks['slow_trace_rms_px_mean'], ' px')}` |"
        )
        lines.append(
            f"| **Non-Click False Clicks (`HOLD_STILL` / `SLOW_TRACE` / `DISTRACTORS`)** | `{tasks['false_activations_total']}` total (`{_fmt(tasks['false_activations_per_min'], '/min')}`) — `{fb['HOLD_STILL']}` / `{fb['SLOW_TRACE']}` / `{fb['DISTRACTORS']}` |"
        )
        lines.append("")

    return lines


def render_markdown_report(report: Dict[str, Any]) -> str:
    """Render single-session or paired A/B report dictionary to clean GitHub-flavored Markdown."""
    mode = report["mode"]
    lines: List[str] = []

    if mode == "single":
        session = report["session"]
        lines.append(f"# AirControl AI — Session Benchmark Report: `{session['provenance']['filename']}`")
        lines.append("")
        lines.append(f"**Generated:** {report['generated_at_utc']}  ")
        lines.append("**Mode:** Single-Session Benchmark Report")
        lines.append("")
        lines.extend(_render_single_markdown_body(session))
    else:
        arm_a = report["arm_a"]
        arm_b = report["arm_b"]
        deltas = report["deltas_b_minus_a"]
        pd = deltas["pacing"]
        td = deltas["tasks"]

        lines.append("# AirControl AI — Paired A/B Comparison Report")
        lines.append("")
        lines.append(f"**Generated:** {report['generated_at_utc']}  ")
        lines.append(f"**Baseline Arm A:** `{arm_a['provenance']['filename']}` (`{arm_a['provenance']['preset']}` / `{arm_a['provenance']['intent_mode']}`)  ")
        lines.append(f"**Candidate Arm B:** `{arm_b['provenance']['filename']}` (`{arm_b['provenance']['preset']}` / `{arm_b['provenance']['intent_mode']}`)")
        lines.append("")
        lines.append("## Paired A/B Executive Summary (`Arm B - Arm A`)")
        lines.append("")
        lines.append("| Metric | Arm A (Baseline) | Arm B (Candidate) | Delta (`B - A`) |")
        lines.append("| :--- | :---: | :---: | :---: |")
        lines.append(
            f"| **Capture FPS** | `{arm_a['pacing_and_exposure']['capture_fps']:.2f}` | `{arm_b['pacing_and_exposure']['capture_fps']:.2f}` | `{_fmt(pd['capture_fps_delta'], ' FPS', 2, True)}` |"
        )
        lines.append(
            f"| **Processed FPS** | `{arm_a['pacing_and_exposure']['processed_fps']:.2f}` | `{arm_b['pacing_and_exposure']['processed_fps']:.2f}` | `{_fmt(pd['processed_fps_delta'], ' FPS', 2, True)}` |"
        )
        lines.append(
            f"| **`infer_ms` Mean** | `{arm_a['pacing_and_exposure']['infer_ms']['mean']:.2f} ms` | `{arm_b['pacing_and_exposure']['infer_ms']['mean']:.2f} ms` | `{_fmt(pd['infer_ms_mean_delta'], ' ms', 2, True)}` |"
        )
        lines.append(
            f"| **`loop_ms` Mean** | `{arm_a['pacing_and_exposure']['loop_ms']['mean']:.2f} ms` | `{arm_b['pacing_and_exposure']['loop_ms']['mean']:.2f} ms` | `{_fmt(pd['loop_ms_mean_delta'], ' ms', 2, True)}` |"
        )
        lines.append(
            f"| **Gate 7 Gaps (%)** | `{arm_a['gate7_continuity']['gap_pct_processed']:.4f}%` | `{arm_b['gate7_continuity']['gap_pct_processed']:.4f}%` | `{_fmt(pd['gap_pct_delta'], '%', 4, True)}` |"
        )
        lines.append(
            f"| **Tracking-Loss Suspensions** | `{arm_a['gate7_continuity']['tracking_loss_suspensions']}` | `{arm_b['gate7_continuity']['tracking_loss_suspensions']}` | `{_fmt(pd['suspensions_delta'], '', 0, True)}` |"
        )

        if td is not None:
            ta, tb = arm_a["task_metrics"], arm_b["task_metrics"]
            lines.append(
                f"| **Target Completion Rate** | `{_fmt(ta['completion_rate_pct'], '%')}` | `{_fmt(tb['completion_rate_pct'], '%')}` | `{_fmt(td['completion_rate_pct_delta'], '%', 2, True)}` |"
            )
            lines.append(
                f"| **Target Error Rate** | `{_fmt(ta['target_error_rate_pct'], '%')}` | `{_fmt(tb['target_error_rate_pct'], '%')}` | `{_fmt(td['target_error_rate_pct_delta'], '%', 2, True)}` |"
            )
            lines.append(
                f"| **Missed Clicks** | `{ta['missed_clicks_total']}` | `{tb['missed_clicks_total']}` | `{_fmt(td['missed_clicks_delta'], '', 0, True)}` |"
            )
            lines.append(
                f"| **Fitts' Acquisition Time (Mean)** | `{_fmt(ta['fitts_acq_time_ms_mean'], ' ms')}` | `{_fmt(tb['fitts_acq_time_ms_mean'], ' ms')}` | `{_fmt(td['fitts_acq_time_ms_delta'], ' ms', 2, True)}` |"
            )
            lines.append(
                f"| **Fitts' Throughput (Per-Trial)** | `{_fmt(ta['fitts_throughput_bits_s_mean'], ' bits/s', 4)}` | `{_fmt(tb['fitts_throughput_bits_s_mean'], ' bits/s', 4)}` | `{_fmt(td['fitts_throughput_bits_s_delta'], ' bits/s', 4, True)}` |"
            )
            lines.append(
                f"| **ISO Effective Throughput** | `{_fmt(ta['iso_effective_throughput_bits_s'], ' bits/s', 4)}` | `{_fmt(tb['iso_effective_throughput_bits_s'], ' bits/s', 4)}` | `{_fmt(td['iso_effective_throughput_delta'], ' bits/s', 4, True)}` |"
            )
            lines.append(
                f"| **Non-Click False Clicks Total** | `{ta['false_activations_total']}` | `{tb['false_activations_total']}` | `{_fmt(td['false_activations_total_delta'], '', 0, True)}` |"
            )
            lines.append(
                f"| **`DISTRACTORS` False Clicks** | `{ta['false_activations_by_task']['DISTRACTORS']}` | `{tb['false_activations_by_task']['DISTRACTORS']}` | `{_fmt(td['distractors_false_clicks_delta'], '', 0, True)}` |"
            )
        lines.append("")
        lines.append("---")
        lines.append("")
        lines.extend(_render_single_markdown_body(arm_a, heading_prefix="Arm A (Baseline)"))
        lines.append("---")
        lines.append("")
        lines.extend(_render_single_markdown_body(arm_b, heading_prefix="Arm B (Candidate)"))

    return "\n".join(lines).rstrip() + "\n"


def _e(value: Any) -> str:
    """Escape any value strictly for safe HTML interpolation."""
    return html.escape(str(value), quote=True)


def _badge_html(status: str, label: Optional[str] = None) -> str:
    st = status.upper()
    cls = "badge-info"
    if st == "PASS":
        cls = "badge-pass"
    elif st == "WARN":
        cls = "badge-warn"
    elif st == "FAIL":
        cls = "badge-fail"
    return f'<span class="badge {cls}">{_e(label or st)}</span>'


def _render_single_html_sections(session: Dict[str, Any], prefix: str = "") -> str:
    prov = session["provenance"]
    pace = session["pacing_and_exposure"]
    g7 = session["gate7_continuity"]
    canary = session["canary_safety"]
    tasks = session["task_metrics"]
    os_audit = session["os_button_audit"]

    title_prefix = f"{_e(prefix)} — " if prefix else ""
    parts: List[str] = []

    cal_text = (
        f"{Path(prov['calibration_file']).name} ({'Valid' if prov['calibration_valid'] else 'Invalid'})"
        if prov["calibration_file"]
        else "Default (None)"
    )
    exp_text = "Auto (None)" if prov["camera_exposure"] is None else f"Manual ({prov['camera_exposure']})"

    # 1. Provenance card
    parts.append(
        f"""
        <section class="card">
          <h2>{title_prefix}1. Immutable Provenance</h2>
          <table>
            <tbody>
              <tr><th>Filename</th><td><code>{_e(prov['filename'])}</code></td><th>Byte Size</th><td><code>{prov['bytes']:,} B</code></td></tr>
              <tr><th>SHA-256</th><td colspan="3"><code>{_e(prov['sha256'])}</code></td></tr>
              <tr><th>Session ID / Tag</th><td><code>{_e(prov['session_id'])}</code> / <code>{_e(prov['session_tag'])}</code></td><th>Created / Source</th><td>{_e(prov['created_at'])} ({_e(prov['source'])})</td></tr>
              <tr><th>Preset / Intent</th><td><code>{_e(prov['preset'])}</code> / <code>{_e(prov['intent_mode'])}</code></td><th>Calibration</th><td>{_e(cal_text)}</td></tr>
              <tr><th>Exposure / FOURCC</th><td>{_e(exp_text)} / <code>{_e(prov['actual_fourcc'])}</code> (Q={_e(prov['queue_size'])})</td><th>Duration / Frames</th><td><code>{prov['duration_s']:.2f} s</code> / <code>{prov['total_frames']:,}</code> frames ({prov['total_records']:,} records, {prov['malformed_lines']} malformed skipped)</td></tr>
            </tbody>
          </table>
        </section>
        """
    )

    # 2. Pacing & Exposure Diagnostics
    lat_rows = []
    for label, key in (
        ("capture_ms", "capture_ms"),
        ("infer_ms", "infer_ms"),
        ("queue_wait_ms", "queue_wait_ms"),
        ("loop_ms", "loop_ms"),
    ):
        st = pace[key]
        lat_rows.append(
            f"<tr><td><code>{label}</code></td><td>{st['count']:,}</td><td>{st['mean']:.2f}</td>"
            f"<td>{st['p50']:.2f}</td><td>{st['p95']:.2f}</td><td>{st['p99']:.2f}</td><td>{st['max']:.2f}</td></tr>"
        )

    parts.append(
        f"""
        <section class="card">
          <h2>{title_prefix}2. Capture vs. Inference Pacing &amp; Exposure Diagnostics {_badge_html(pace['exposure_diagnostic_status'])}</h2>
          <p class="callout callout-{_e(pace['exposure_diagnostic_status'].lower())}">
            <strong>Capture FPS:</strong> {pace['capture_fps']:.2f} FPS &nbsp;|&nbsp;
            <strong>Processed FPS:</strong> {pace['processed_fps']:.2f} FPS &nbsp;&mdash;&nbsp;
            {_e(pace['exposure_diagnostic_message'])}
          </p>
          <table>
            <thead>
              <tr><th>Stage Metric (ms)</th><th>Count</th><th>Mean</th><th>P50</th><th>P95</th><th>P99</th><th>Max</th></tr>
            </thead>
            <tbody>{''.join(lat_rows)}</tbody>
          </table>
        </section>
        """
    )

    # 3. Gate 7 Continuity & Stability
    g7_status = "PASS" if g7["gate7_pass"] else "WARN"
    os_status = "PASS" if os_audit["balanced_mouse_down_up"] and os_audit["unauthorized_mouse_down"] == 0 else "WARN"
    parts.append(
        f"""
        <section class="card">
          <h2>{title_prefix}3. Gate 7 Continuity &amp; Stability {_badge_html(g7_status)}</h2>
          <table>
            <tbody>
              <tr><th>frame_id Gaps</th><td><code>{g7['frame_id_gaps']:,}</code> ({g7['gap_pct_processed']:.4f}%, max gap {g7['max_gap']})</td><th>Duplicate Frames</th><td><code>{g7['duplicate_frames']:,}</code></td></tr>
              <tr><th>Tracking Coverage</th><td><code>{g7['tracking_coverage_pct']:.2f}%</code> ({prov['tracked_frames']:,} / {prov['total_frames']:,})</td><th>Tracking-Loss Suspensions</th><td><code>{g7['tracking_loss_suspensions']:,}</code></td></tr>
              <tr><th>Capture Stalls &gt; 100 ms</th><td><code>{g7['stalls_gt_100ms_capture']:,}</code></td><th>Pipeline Error Records</th><td><code>{g7['pipeline_error_records']:,}</code></td></tr>
              <tr><th>OS Button Balance ({_e(os_audit['source'])})</th><td colspan="3">{_badge_html(os_status)} <code>mouse_down={os_audit['mouse_down_count']}</code>, <code>mouse_up={os_audit['mouse_up_count']}</code>, <code>held={_e(os_audit['held_buttons_at_end'])}</code>, <code>unauthorized={os_audit['unauthorized_mouse_down']}</code></td></tr>
            </tbody>
          </table>
        </section>
        """
    )

    # 4. Canary Arbiter & Safety Accounting
    if canary.get("present"):
        dec = canary["decisions"]
        sha_st = "PASS" if canary["model_sha256_verified"] else "WARN"
        err_st = "PASS" if canary["zero_error_verified"] else "WARN"
        parts.append(
            f"""
            <section class="card">
              <h2>{title_prefix}4. Canary Arbiter &amp; Safety Accounting {_badge_html(err_st)}</h2>
              <p class="meta">
                <strong>Model:</strong> <code>{_e(canary['model_version'])}</code> &nbsp;|&nbsp;
                <strong>SHA-256:</strong> {_badge_html(sha_st)} <code>{_e(canary['model_sha256'])}</code>
              </p>
              <table>
                <tbody>
                  <tr><th>Active / Fallback Frames</th><td>{canary['active_frames']:,} / {canary['fallback_and_lockout_frames']:,}</td><th>Click Retention</th><td><code>{canary['click_retention_pct']:.2f}%</code></td></tr>
                  <tr><th>ALLOW_CLICK / VETO_CLICK</th><td><code>{dec['ALLOW_CLICK']:,}</code> / <code>{dec['VETO_CLICK']:,}</code></td><th>PRESERVE_DRAG / OBSERVE_HOVER</th><td><code>{dec['PRESERVE_DRAG']:,}</code> / <code>{dec['OBSERVE_HOVER']:,}</code></td></tr>
                  <tr><th>SAFETY_LOCKOUT / FALLBACK</th><td><code>{dec['SAFETY_LOCKOUT']:,}</code> / <code>{dec['FALLBACK_ZERO_AUTHORITY']:,}</code></td><th>static_hover_remapped</th><td><code>{canary['static_hover_remapped']:,}</code></td></tr>
                  <tr><th>Nested classifier_ms (Mean / P95)</th><td><code>{canary['classifier_ms']['mean']:.4f} ms</code> / <code>{canary['classifier_ms']['p95']:.4f} ms</code></td><th>arbiter_overhead_ms (Mean / P95)</th><td><code>{canary['arbiter_overhead_ms']['mean']:.4f} ms</code> / <code>{canary['arbiter_overhead_ms']['p95']:.4f} ms</code></td></tr>
                  <tr><th>Non-Active Leaks / Drag Interrupts</th><td><code>{canary['non_active_action_leaks']}</code> / <code>{canary['drag_interrupted']}</code></td><th>Schema / SHA Mismatches</th><td><code>{canary['schema_violations']}</code> / <code>{canary['sha_mismatches']}</code></td></tr>
                </tbody>
              </table>
            </section>
            """
        )

    # 5. Task & Usability Metrics
    if tasks.get("present"):
        fb = tasks["false_activations_by_task"]
        parts.append(
            f"""
            <section class="card">
              <h2>{title_prefix}5. Task &amp; Usability Metrics {_badge_html('INFO', f"{tasks['total_trials']} TRIALS")}</h2>
              <table>
                <tbody>
                  <tr><th>Target Completion Rate</th><td><code>{_e(_fmt(tasks['completion_rate_pct'], '%'))}</code> ({tasks['target_success']}/{tasks['target_trials']}, miss={tasks['target_miss']}, timeout={tasks['target_timeout']})</td><th>Target Error Rate</th><td><code>{_e(_fmt(tasks['target_error_rate_pct'], '%'))}</code> (missed={tasks['missed_clicks_total']})</td></tr>
                  <tr><th>Acquisition Time (All / Fitts)</th><td><code>{_e(_fmt(tasks['all_target_acq_time_ms_mean'], ' ms'))}</code> / <code>{_e(_fmt(tasks['fitts_acq_time_ms_mean'], ' ms'))}</code></td><th>Fitts' TP (Per-Trial / ISO)</th><td><code>{_e(_fmt(tasks['fitts_throughput_bits_s_mean'], ' bits/s', 4))}</code> / <code>{_e(_fmt(tasks['iso_effective_throughput_bits_s'], ' bits/s', 4))}</code></td></tr>
                  <tr><th>Overshoot (Mean px / Rate %)</th><td><code>{_e(_fmt(tasks['overshoot_px_mean'], ' px'))}</code> / <code>{_e(_fmt(tasks['overshoot_rate_pct'], '%'))}</code></td><th>Jitter / Slow Trace RMS</th><td><code>{_e(_fmt(tasks['stationary_jitter_rms_px_mean'], ' px'))}</code> / <code>{_e(_fmt(tasks['slow_trace_rms_px_mean'], ' px'))}</code></td></tr>
                  <tr><th>Non-Click False Clicks</th><td colspan="3"><code>{tasks['false_activations_total']}</code> total ({_e(_fmt(tasks['false_activations_per_min'], '/min'))}) &mdash; HOLD_STILL: <code>{fb['HOLD_STILL']}</code>, SLOW_TRACE: <code>{fb['SLOW_TRACE']}</code>, DISTRACTORS: <code>{fb['DISTRACTORS']}</code></td></tr>
                </tbody>
              </table>
            </section>
            """
        )

    return "\n".join(parts)


def render_html_report(report: Dict[str, Any]) -> str:
    """Render self-contained offline HTML5 report with embedded CSS, zero external URLs, and @media print rules."""
    mode = report["mode"]
    if mode == "single":
        title = f"AirControl AI — Session Report: {report['session']['provenance']['filename']}"
        subtitle = f"Single-Session Benchmark Report | Generated {_e(report['generated_at_utc'])}"
        body_html = _render_single_html_sections(report["session"])
    else:
        arm_a = report["arm_a"]
        arm_b = report["arm_b"]
        deltas = report["deltas_b_minus_a"]
        pd = deltas["pacing"]
        td = deltas["tasks"]
        title = f"AirControl AI — Paired A/B Report: {arm_a['provenance']['filename']} vs {arm_b['provenance']['filename']}"
        subtitle = f"Paired A/B Comparison Report | Generated {_e(report['generated_at_utc'])}"

        ab_rows = [
            f"<tr><th>Capture FPS</th><td>{arm_a['pacing_and_exposure']['capture_fps']:.2f}</td><td>{arm_b['pacing_and_exposure']['capture_fps']:.2f}</td><td><code>{_e(_fmt(pd['capture_fps_delta'], ' FPS', 2, True))}</code></td></tr>",
            f"<tr><th>Processed FPS</th><td>{arm_a['pacing_and_exposure']['processed_fps']:.2f}</td><td>{arm_b['pacing_and_exposure']['processed_fps']:.2f}</td><td><code>{_e(_fmt(pd['processed_fps_delta'], ' FPS', 2, True))}</code></td></tr>",
            f"<tr><th>infer_ms Mean</th><td>{arm_a['pacing_and_exposure']['infer_ms']['mean']:.2f} ms</td><td>{arm_b['pacing_and_exposure']['infer_ms']['mean']:.2f} ms</td><td><code>{_e(_fmt(pd['infer_ms_mean_delta'], ' ms', 2, True))}</code></td></tr>",
            f"<tr><th>loop_ms Mean</th><td>{arm_a['pacing_and_exposure']['loop_ms']['mean']:.2f} ms</td><td>{arm_b['pacing_and_exposure']['loop_ms']['mean']:.2f} ms</td><td><code>{_e(_fmt(pd['loop_ms_mean_delta'], ' ms', 2, True))}</code></td></tr>",
            f"<tr><th>Gate 7 Gaps (%)</th><td>{arm_a['gate7_continuity']['gap_pct_processed']:.4f}%</td><td>{arm_b['gate7_continuity']['gap_pct_processed']:.4f}%</td><td><code>{_e(_fmt(pd['gap_pct_delta'], '%', 4, True))}</code></td></tr>",
            f"<tr><th>Tracking-Loss Suspensions</th><td>{arm_a['gate7_continuity']['tracking_loss_suspensions']}</td><td>{arm_b['gate7_continuity']['tracking_loss_suspensions']}</td><td><code>{_e(_fmt(pd['suspensions_delta'], '', 0, True))}</code></td></tr>",
        ]
        if td is not None:
            ta, tb = arm_a["task_metrics"], arm_b["task_metrics"]
            ab_rows.extend([
                f"<tr><th>Target Completion Rate</th><td>{_e(_fmt(ta['completion_rate_pct'], '%'))}</td><td>{_e(_fmt(tb['completion_rate_pct'], '%'))}</td><td><code>{_e(_fmt(td['completion_rate_pct_delta'], '%', 2, True))}</code></td></tr>",
                f"<tr><th>Target Error Rate</th><td>{_e(_fmt(ta['target_error_rate_pct'], '%'))}</td><td>{_e(_fmt(tb['target_error_rate_pct'], '%'))}</td><td><code>{_e(_fmt(td['target_error_rate_pct_delta'], '%', 2, True))}</code></td></tr>",
                f"<tr><th>Missed Clicks</th><td>{ta['missed_clicks_total']}</td><td>{tb['missed_clicks_total']}</td><td><code>{_e(_fmt(td['missed_clicks_delta'], '', 0, True))}</code></td></tr>",
                f"<tr><th>Fitts' Acquisition Time (Mean)</th><td>{_e(_fmt(ta['fitts_acq_time_ms_mean'], ' ms'))}</td><td>{_e(_fmt(tb['fitts_acq_time_ms_mean'], ' ms'))}</td><td><code>{_e(_fmt(td['fitts_acq_time_ms_delta'], ' ms', 2, True))}</code></td></tr>",
                f"<tr><th>Fitts' Throughput (Per-Trial)</th><td>{_e(_fmt(ta['fitts_throughput_bits_s_mean'], ' bits/s', 4))}</td><td>{_e(_fmt(tb['fitts_throughput_bits_s_mean'], ' bits/s', 4))}</td><td><code>{_e(_fmt(td['fitts_throughput_bits_s_delta'], ' bits/s', 4, True))}</code></td></tr>",
                f"<tr><th>ISO Effective Throughput</th><td>{_e(_fmt(ta['iso_effective_throughput_bits_s'], ' bits/s', 4))}</td><td>{_e(_fmt(tb['iso_effective_throughput_bits_s'], ' bits/s', 4))}</td><td><code>{_e(_fmt(td['iso_effective_throughput_delta'], ' bits/s', 4, True))}</code></td></tr>",
                f"<tr><th>Non-Click False Clicks Total</th><td>{ta['false_activations_total']}</td><td>{tb['false_activations_total']}</td><td><code>{_e(_fmt(td['false_activations_total_delta'], '', 0, True))}</code></td></tr>",
                f"<tr><th>DISTRACTORS False Clicks</th><td>{ta['false_activations_by_task']['DISTRACTORS']}</td><td>{tb['false_activations_by_task']['DISTRACTORS']}</td><td><code>{_e(_fmt(td['distractors_false_clicks_delta'], '', 0, True))}</code></td></tr>",
            ])

        summary_card = f"""
        <section class="card">
          <h2>Paired A/B Executive Summary (Arm B &minus; Arm A)</h2>
          <p class="meta">
            <strong>Arm A (Baseline):</strong> <code>{_e(arm_a['provenance']['filename'])}</code> ({_e(arm_a['provenance']['preset'])} / {_e(arm_a['provenance']['intent_mode'])})<br>
            <strong>Arm B (Candidate):</strong> <code>{_e(arm_b['provenance']['filename'])}</code> ({_e(arm_b['provenance']['preset'])} / {_e(arm_b['provenance']['intent_mode'])})
          </p>
          <table>
            <thead><tr><th>Metric</th><th>Arm A (Baseline)</th><th>Arm B (Candidate)</th><th>Delta (B &minus; A)</th></tr></thead>
            <tbody>{''.join(ab_rows)}</tbody>
          </table>
        </section>
        """
        body_html = (
            summary_card
            + _render_single_html_sections(arm_a, prefix="Arm A (Baseline)")
            + _render_single_html_sections(arm_b, prefix="Arm B (Candidate)")
        )

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{_e(title)}</title>
  <style>
    :root {{
      --bg: #0f1117;
      --card: #171a23;
      --border: #2a2f3d;
      --text: #e6e9f2;
      --muted: #9aa3b8;
      --accent: #60a5fa;
      --pass-bg: #113421;
      --pass-fg: #6ee7b7;
      --warn-bg: #3d2807;
      --warn-fg: #fcd34d;
      --fail-bg: #451014;
      --fail-fg: #fca5a5;
      --info-bg: #172542;
      --info-fg: #93c5fd;
    }}
    * {{ box-sizing: border-box; }}
    body {{
      margin: 0;
      padding: 24px;
      background: var(--bg);
      color: var(--text);
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
      line-height: 1.45;
    }}
    .container {{ max-width: 1080px; margin: 0 auto; }}
    header {{
      border-bottom: 1px solid var(--border);
      padding-bottom: 14px;
      margin-bottom: 20px;
    }}
    h1 {{ margin: 0 0 6px 0; font-size: 22px; color: #ffffff; }}
    h2 {{ margin: 0 0 12px 0; font-size: 16px; color: var(--accent); display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }}
    .subtitle, .meta {{ color: var(--muted); font-size: 13px; margin: 0 0 10px 0; }}
    .card {{
      background: var(--card);
      border: 1px solid var(--border);
      border-radius: 8px;
      padding: 16px;
      margin-bottom: 16px;
      break-inside: avoid;
    }}
    table {{ width: 100%; border-collapse: collapse; font-size: 13px; }}
    th, td {{
      border: 1px solid var(--border);
      padding: 7px 10px;
      text-align: left;
      vertical-align: top;
    }}
    thead th {{ background: #1e2330; color: #dbe4ff; font-weight: 600; }}
    tbody th {{ background: #1a1f2b; color: #c4cde0; width: 22%; font-weight: 600; }}
    code {{
      font-family: Consolas, "Courier New", monospace;
      font-size: 12px;
      background: rgba(255, 255, 255, 0.06);
      padding: 1px 4px;
      border-radius: 3px;
    }}
    .badge {{
      display: inline-block;
      padding: 2px 8px;
      border-radius: 999px;
      font-size: 11px;
      font-weight: 700;
      letter-spacing: 0.4px;
    }}
    .badge-pass {{ background: var(--pass-bg); color: var(--pass-fg); border: 1px solid #10b981; }}
    .badge-warn {{ background: var(--warn-bg); color: var(--warn-fg); border: 1px solid #f59e0b; }}
    .badge-fail {{ background: var(--fail-bg); color: var(--fail-fg); border: 1px solid #ef4444; }}
    .badge-info {{ background: var(--info-bg); color: var(--info-fg); border: 1px solid #3b82f6; }}
    .callout {{
      margin: 0 0 12px 0;
      padding: 10px 12px;
      border-radius: 6px;
      font-size: 13px;
    }}
    .callout-pass {{ background: var(--pass-bg); color: var(--pass-fg); border: 1px solid #10b981; }}
    .callout-warn {{ background: var(--warn-bg); color: var(--warn-fg); border: 1px solid #f59e0b; }}
    .callout-info {{ background: var(--info-bg); color: var(--info-fg); border: 1px solid #3b82f6; }}
    @media print {{
      body {{ background: #ffffff; color: #111827; padding: 0; font-size: 11pt; }}
      h1, h2 {{ color: #111827; }}
      .subtitle, .meta {{ color: #4b5563; }}
      .card {{ background: #ffffff; border: 1px solid #d1d5db; box-shadow: none; page-break-inside: avoid; }}
      th, td {{ border-color: #d1d5db; }}
      thead th, tbody th {{ background: #f3f4f6; color: #111827; }}
      code {{ background: #f3f4f6; color: #111827; }}
      .badge-pass {{ background: #dcfce7; color: #166534; border-color: #16a34a; }}
      .badge-warn {{ background: #fef3c7; color: #92400e; border-color: #d97706; }}
      .badge-fail {{ background: #fee2e2; color: #991b1b; border-color: #dc2626; }}
      .badge-info {{ background: #dbeafe; color: #1e40af; border-color: #2563eb; }}
      .callout-pass {{ background: #f0fdf4; color: #166534; }}
      .callout-warn {{ background: #fffbeb; color: #92400e; }}
      .callout-info {{ background: #eff6ff; color: #1e40af; }}
    }}
  </style>
</head>
<body>
  <div class="container">
    <header>
      <h1>{_e(title)}</h1>
      <p class="subtitle">{subtitle}</p>
    </header>
    {body_html}
  </div>
</body>
</html>
"""


def _safe_filename_stem(raw: str, max_len: int = 64) -> str:
    cleaned = "".join(ch if (ch.isalnum() or ch in ("-", "_")) else "_" for ch in raw).strip("_")
    cleaned = cleaned or "session"
    return cleaned[:max_len]


def export_session_report(
    session_path: Path,
    compare_path: Optional[Path] = None,
    output_dir: Optional[Path] = None,
    fmt: ReportFormat = "both",
    run_os_audit: bool = True,
) -> ExportResult:
    """Analyze one session or a paired A/B session pair and write Markdown and/or HTML reports."""
    if fmt not in ("md", "html", "both"):
        raise ValueError(f"Unsupported report format: {fmt!r}. Expected 'md', 'html', or 'both'.")

    s_path = Path(session_path)
    if not s_path.is_file():
        raise FileNotFoundError(f"Session file not found: {s_path}")

    c_path: Optional[Path] = Path(compare_path) if compare_path is not None else None
    if c_path is not None and not c_path.is_file():
        raise FileNotFoundError(f"Comparison session file not found: {c_path}")

    out_dir = Path(output_dir) if output_dir is not None else (s_path.parent / "reports")
    out_dir.mkdir(parents=True, exist_ok=True)

    if c_path is None:
        session_data = analyze_session(s_path, run_os_audit=run_os_audit)
        report_data: Dict[str, Any] = {
            "mode": "single",
            "generated_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC"),
            "session": session_data,
        }
        base_name = f"report_{_safe_filename_stem(s_path.stem)}"
        mode: Literal["single", "paired_ab"] = "single"
    else:
        report_data = analyze_paired_ab(s_path, c_path, run_os_audit=run_os_audit)
        stem_a = _safe_filename_stem(s_path.stem, max_len=36)
        stem_b = _safe_filename_stem(c_path.stem, max_len=36)
        base_name = f"report_ab_{stem_a}_vs_{stem_b}"
        mode = "paired_ab"

    written: List[Path] = []
    md_text: Optional[str] = None
    html_text: Optional[str] = None

    if fmt in ("md", "both"):
        md_text = render_markdown_report(report_data)
        md_path = out_dir / f"{base_name}.md"
        md_path.write_text(md_text, encoding="utf-8")
        written.append(md_path)

    if fmt in ("html", "both"):
        html_text = render_html_report(report_data)
        html_path = out_dir / f"{base_name}.html"
        html_path.write_text(html_text, encoding="utf-8")
        written.append(html_path)

    return ExportResult(
        mode=mode,
        output_paths=tuple(written),
        report_data=report_data,
        markdown_text=md_text,
        html_text=html_text,
    )


def find_latest_session_jsonl(logs_dir: Path = Path("logs")) -> Optional[Path]:
    """Return the most recently modified `.jsonl` file in logs_dir without reading file contents."""
    if not logs_dir.is_dir():
        return None
    candidates = [p for p in logs_dir.iterdir() if p.is_file() and p.suffix.lower() == ".jsonl"]
    if not candidates:
        return None
    candidates.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    return candidates[0]


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Thin CLI entrypoint (`python -m aircontrol.evaluation.report_export`)."""
    parser = argparse.ArgumentParser(
        description="AirControl AI — Single-Session & Paired A/B Benchmark Report Exporter"
    )
    parser.add_argument(
        "--session",
        type=Path,
        required=True,
        help="Path to primary (or Arm A baseline) recorded .jsonl session file",
    )
    parser.add_argument(
        "--compare",
        type=Path,
        default=None,
        help="Optional Arm B candidate .jsonl session file for Paired A/B comparison",
    )
    parser.add_argument(
        "--format",
        dest="fmt",
        choices=["md", "html", "both"],
        default="both",
        help="Output report format (default: both)",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path("logs/reports"),
        help="Output directory for exported report file(s) (default: logs/reports)",
    )
    parser.add_argument(
        "--no-os-audit",
        action="store_true",
        default=False,
        help="Skip DeterministicReplayer OS button audit and use lightweight frame telemetry balance",
    )
    args = parser.parse_args(argv)

    try:
        res = export_session_report(
            session_path=args.session,
            compare_path=args.compare,
            output_dir=args.output_dir,
            fmt=args.fmt,
            run_os_audit=not args.no_os_audit,
        )
    except Exception as exc:
        print(f"[ERROR] Report export failed: {exc}", file=sys.stderr)
        return 1

    print(f"AirControl AI Report Export ({res.mode}) succeeded:")
    for out_p in res.output_paths:
        print(f"  - {out_p} ({out_p.stat().st_size:,} bytes)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
