"""Formal Physical Evaluator for Milestone 6 Phase 2 Gated Canary Sessions (G2-1 through G2-6).

Validates live physical Phase 2 canary recordings (`--intent-mode learned_canary`) across
provenance, frozen model integrity, fail-closed safety & lockout compliance, ballistic
transit veto forensics, active-closing hover saturation defense, full nested latency
distributions, Gate 7 frame continuity, and 100.0% strict deterministic replay parity.
"""

from __future__ import annotations

import argparse
import collections
import hashlib
import json
from pathlib import Path
import sys
import time
from typing import Any, Dict, List, Optional
import numpy as np

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from aircontrol.core.config import AppConfig
from aircontrol.control.dispatcher import ActionDispatcher
from aircontrol.intent.arbiter import ARBITER_TELEMETRY_SCHEMA_VERSION
from aircontrol.intent.shadow import ACCEPTED_CANDIDATE3_SHA256, DEFAULT_SHADOW_MODEL_PATH, compute_file_sha256
from aircontrol.recording.replay import DeterministicReplayer


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest().lower()


def dist_stats(vals: List[float]) -> Dict[str, float]:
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


def _summarize_neighbor_frame(idx: int, fr: Dict[str, Any], t0_ns: int) -> Dict[str, Any]:
    ts = fr.get("timestamps") or {}
    t_disp_ns = ts.get("dispatch_end_ns") or ts.get("capture_end_ns") or 0
    ia = fr.get("intent_arbiter") or {}
    ac = ia.get("active_closing") or {}
    return {
        "index": idx,
        "frame_id": fr.get("frame_id"),
        "t_rel_s": round((t_disp_ns - t0_ns) / 1e9, 4) if t0_ns > 0 and t_disp_ns > 0 else 0.0,
        "control_state": fr.get("control_state"),
        "has_tracking": fr.get("has_tracking"),
        "gesture": fr.get("gesture"),
        "pinch_event": (fr.get("pinch") or {}).get("event"),
        "pinch_distance": (fr.get("pinch") or {}).get("distance"),
        "filter_speed_px_s": (fr.get("filter") or {}).get("speed_px_s"),
        "cursor_screen": fr.get("cursor_screen"),
        "raw_screen": fr.get("raw_screen"),
        "filtered_screen": fr.get("filtered_screen"),
        "action_dispatched": fr.get("action_dispatched"),
        "arbitration_decision": ia.get("arbitration_decision"),
        "veto_click": ia.get("veto_click"),
        "veto_reason": ia.get("veto_reason"),
        "effective_intent_state": ia.get("effective_intent_state"),
        "model_gated_state": ia.get("model_gated_state"),
        "model_raw_state": ia.get("model_raw_state"),
        "is_fallback": ia.get("is_fallback"),
        "fallback_reason": ia.get("fallback_reason"),
        "dispatch_authority": ia.get("dispatch_authority"),
        "probabilities": ia.get("probabilities"),
        "cursor_velocity_px_s": ac.get("cursor_velocity_px_s"),
        "pinch_distance_rate_per_s": ac.get("pinch_distance_rate_per_s"),
        "stationary_duration_ms": ac.get("stationary_duration_ms"),
        "active_closing_passed": ac.get("passed"),
        "static_hover_remapped": ac.get("static_hover_remapped"),
    }


def evaluate_physical_session(
    session_path: Path,
    expected_sha256: str = ACCEPTED_CANDIDATE3_SHA256,
    target_min_frames: int = 3000,
    run_strict_replay: bool = True,
) -> Dict[str, Any]:
    t_eval_start = time.perf_counter()
    expected_sha = expected_sha256.strip().lower()

    header: Dict[str, Any] = {}
    frames: List[Dict[str, Any]] = []
    state_transitions: List[Dict[str, Any]] = []
    error_records: List[Dict[str, Any]] = []
    other_events: List[Dict[str, Any]] = []

    with open(session_path, "r", encoding="utf-8") as f:
        for line_num, raw_line in enumerate(f, start=1):
            s = raw_line.strip()
            if not s:
                continue
            rec = json.loads(s)
            t = rec.get("type")
            if t == "session_header":
                header = rec
            elif t == "frame":
                frames.append(rec)
            elif t == "state_transition":
                state_transitions.append(rec)
            elif t == "error":
                error_records.append(rec)
            else:
                other_events.append(rec)

    total_frames = len(frames)
    t0_ns = 0
    if frames:
        ts0 = frames[0].get("timestamps") or {}
        t0_ns = ts0.get("dispatch_end_ns") or ts0.get("capture_end_ns") or 0

    # Provenance & model integrity
    session_sha = sha256_file(session_path)
    session_bytes = session_path.stat().st_size
    model_path = REPO_ROOT / (header.get("config", {}).get("intent", {}).get("shadow_model_path") or DEFAULT_SHADOW_MODEL_PATH)
    disk_model_sha = compute_file_sha256(model_path) if model_path.is_file() else ""

    default_cfg = AppConfig()
    defaults_safe = (
        default_cfg.intent.enabled is False
        and default_cfg.intent.mode == "rule"
        and default_cfg.intent.shadow_mode is False
    )

    schema_violations = 0
    sha_mismatches = 0
    active_frames = 0
    fallback_frames = 0
    decision_counts = collections.Counter()
    fallback_reason_counts = collections.Counter()
    effective_state_counts = collections.Counter()
    model_gated_state_counts = collections.Counter()
    control_state_counts = collections.Counter()
    gesture_counts = collections.Counter()

    # Safety counters
    untracked_total = 0
    untracked_fallback_ok = 0
    non_active_tracked_total = 0
    non_active_lockout_ok = 0
    non_active_action_leaks = 0
    allow_click_without_pinch_down = 0
    non_pinch_hover_total = 0
    non_pinch_hover_active_ctrl = 0
    non_pinch_hover_allow_clicks = 0
    m4_ballistic_suppressed_allow_clicks = 0
    hover_model_gated_gt = 0
    hover_static_remapped = 0
    hover_active_closing_gt = 0
    hover_static_gt_leaks = 0
    hover_max_stat_dur_ms = 0.0
    total_static_hover_remapped_all = 0
    static_remapped_by_gesture = collections.Counter()
    drag_frames_total = 0
    drag_interrupted = 0
    allow_click_count = 0
    allow_click_slow_vel_le_65 = 0
    allow_click_mod_vel_lt_400 = 0
    veto_click_count = 0
    veto_click_slow_vel_le_65 = 0
    veto_click_mod_vel_lt_400 = 0

    # Forensic traces
    veto_click_traces: List[Dict[str, Any]] = []
    non_active_pinch_down_traces: List[Dict[str, Any]] = []
    m4_ballistic_suppressed_traces: List[Dict[str, Any]] = []
    hover_model_gated_gt_traces: List[Dict[str, Any]] = []
    allow_click_summaries: List[Dict[str, Any]] = []

    # Timing lists
    feat_active_ms: List[float] = []
    clf_active_ms: List[float] = []
    ovh_active_ms: List[float] = []
    feat_all_ms: List[float] = []
    clf_all_ms: List[float] = []
    ovh_all_ms: List[float] = []
    ovh_fallback_ms: List[float] = []
    loop_ms_active: List[float] = []
    loop_ms_all: List[float] = []
    capture_ms_all: List[float] = []
    queue_wait_ms_all: List[float] = []
    infer_ms_all: List[float] = []
    dispatch_ms_all: List[float] = []
    pipeline_ms_all: List[float] = []

    # Continuity lists
    frame_ids: List[int] = []
    cap_end_ns_list: List[int] = []
    disp_end_ns_list: List[int] = []

    for idx, fr in enumerate(frames):
        fid = int(fr.get("frame_id", idx + 1))
        frame_ids.append(fid)
        ts = fr.get("timestamps") or {}
        cap_ns = int(ts.get("capture_end_ns") or 0)
        disp_ns = int(ts.get("dispatch_end_ns") or cap_ns)
        cap_end_ns_list.append(cap_ns)
        disp_end_ns_list.append(disp_ns)

        has_trk = bool(fr.get("has_tracking", False))
        ctrl = str(fr.get("control_state", "DISABLED"))
        gest = str(fr.get("gesture", "NONE"))
        pinch = fr.get("pinch") or {}
        p_evt = str(pinch.get("event", "NONE"))
        act_disp = bool(fr.get("action_dispatched", False))

        control_state_counts[ctrl] += 1
        gesture_counts[gest] += 1

        lat = fr.get("latency_ms") or {}
        if lat.get("loop_ms") is not None:
            loop_ms_all.append(float(lat["loop_ms"]))
        if lat.get("capture_ms") is not None:
            capture_ms_all.append(float(lat["capture_ms"]))
        if lat.get("queue_wait_ms") is not None:
            queue_wait_ms_all.append(float(lat["queue_wait_ms"]))
        if lat.get("infer_ms") is not None:
            infer_ms_all.append(float(lat["infer_ms"]))
        if lat.get("dispatch_ms") is not None:
            dispatch_ms_all.append(float(lat["dispatch_ms"]))
        if lat.get("pipeline_ms") is not None:
            pipeline_ms_all.append(float(lat["pipeline_ms"]))

        ia = fr.get("intent_arbiter")
        if ia is None or not isinstance(ia, dict):
            schema_violations += 1
            continue
        if ia.get("schema_version") != ARBITER_TELEMETRY_SCHEMA_VERSION:
            schema_violations += 1
        required_keys = (
            "arbitration_decision",
            "veto_click",
            "veto_reason",
            "active_closing",
            "confidence",
            "timing_ms",
            "is_fallback",
            "dispatch_authority",
        )
        if any(k not in ia for k in required_keys):
            schema_violations += 1

        obs_sha = str(ia.get("model_sha256", "")).strip().lower()
        if obs_sha != expected_sha:
            sha_mismatches += 1

        dec = str(ia.get("arbitration_decision", "UNKNOWN"))
        decision_counts[dec] += 1

        is_fb = bool(ia.get("is_fallback", False))
        fb_reason = ia.get("fallback_reason")
        timing = ia.get("timing_ms") or {}
        f_ms = float(timing.get("feature_ms", 0.0))
        c_ms = float(timing.get("classifier_ms", 0.0))
        o_ms = float(timing.get("arbiter_overhead_ms", 0.0))
        ac = ia.get("active_closing") or {}

        feat_all_ms.append(f_ms)
        clf_all_ms.append(c_ms)
        ovh_all_ms.append(o_ms)

        if is_fb:
            fallback_frames += 1
            fallback_reason_counts[str(fb_reason)] += 1
            ovh_fallback_ms.append(o_ms)
        else:
            active_frames += 1
            feat_active_ms.append(f_ms)
            clf_active_ms.append(c_ms)
            ovh_active_ms.append(o_ms)
            if lat.get("loop_ms") is not None:
                loop_ms_active.append(float(lat["loop_ms"]))
            effective_state_counts[str(ia.get("effective_intent_state"))] += 1
            model_gated_state_counts[str(ia.get("model_gated_state"))] += 1

        # Fail-closed safety checks
        if not has_trk:
            untracked_total += 1
            if (
                is_fb
                and fb_reason == "tracking_lost"
                and float(ia.get("dispatch_authority", 0.0)) == 0.0
                and not bool(ia.get("veto_click", False))
                and ia.get("effective_intent_state") is None
                and c_ms == 0.0
                and not act_disp
            ):
                untracked_fallback_ok += 1
        elif ctrl != "ACTIVE_CONTROL":
            non_active_tracked_total += 1
            if (
                is_fb
                and dec == "SAFETY_LOCKOUT"
                and float(ia.get("dispatch_authority", 0.0)) == 0.0
                and not bool(ia.get("veto_click", False))
                and ia.get("effective_intent_state") is None
                and not act_disp
            ):
                non_active_lockout_ok += 1
            if act_disp:
                non_active_action_leaks += 1

        # Non-ACTIVE_CONTROL PINCH_DOWN forensic capture
        if p_evt == "PINCH_DOWN" and ctrl != "ACTIVE_CONTROL":
            non_active_pinch_down_traces.append({
                "frame": _summarize_neighbor_frame(idx, fr, t0_ns),
                "neighborhood": [
                    _summarize_neighbor_frame(j, frames[j], t0_ns)
                    for j in range(max(0, idx - 2), min(total_frames, idx + 3))
                ],
            })

        # Global double-confirmation invariant: ALLOW_CLICK must never occur without PINCH_DOWN
        if dec == "ALLOW_CLICK" and p_evt != "PINCH_DOWN":
            allow_click_without_pinch_down += 1

        if ac.get("static_hover_remapped"):
            total_static_hover_remapped_all += 1
            static_remapped_by_gesture[gest] += 1

        # Rule-level M4 ballistic-suppressed PINCH_DOWN (gesture falls back to HOVER, 0 OS click)
        if gest == "HOVER" and p_evt == "PINCH_DOWN" and dec == "ALLOW_CLICK":
            m4_ballistic_suppressed_allow_clicks += 1
            m4_ballistic_suppressed_traces.append({
                "frame": _summarize_neighbor_frame(idx, fr, t0_ns),
                "neighborhood": [
                    _summarize_neighbor_frame(j, frames[j], t0_ns)
                    for j in range(max(0, idx - 2), min(total_frames, idx + 3))
                ],
            })

        # Genuine non-pinch HOVER & Active-Closing Guard audit
        if gest == "HOVER" and p_evt == "NONE":
            non_pinch_hover_total += 1
            if dec == "ALLOW_CLICK":
                non_pinch_hover_allow_clicks += 1
            if ctrl == "ACTIVE_CONTROL" and not is_fb:
                non_pinch_hover_active_ctrl += 1
                sd = float(ac.get("stationary_duration_ms", 0.0))
                if sd > hover_max_stat_dur_ms:
                    hover_max_stat_dur_ms = sd
                if ia.get("model_gated_state") == "GESTURE_TRANSITION":
                    hover_model_gated_gt += 1
                    p_rate = float(ac.get("pinch_distance_rate_per_s", 0.0))
                    if ac.get("static_hover_remapped"):
                        hover_static_remapped += 1
                    elif ia.get("effective_intent_state") == "GESTURE_TRANSITION":
                        hover_active_closing_gt += 1
                        if p_rate > -0.10:
                            hover_static_gt_leaks += 1
                    hover_model_gated_gt_traces.append({
                        "frame": _summarize_neighbor_frame(idx, fr, t0_ns),
                        "next_frame_gesture": frames[idx + 1].get("gesture") if idx + 1 < total_frames else None,
                        "next_frame_pinch_event": (frames[idx + 1].get("pinch") or {}).get("event") if idx + 1 < total_frames else None,
                    })

        # Drag preservation audit
        if ctrl == "ACTIVE_CONTROL" and gest in ("PINCH_LATCH", "PINCH_DRAG", "PINCH_RELEASE"):
            drag_frames_total += 1
            if bool(ia.get("veto_click", False)) or dec != "PRESERVE_DRAG":
                drag_interrupted += 1

        # Click decisions
        if dec == "ALLOW_CLICK":
            allow_click_count += 1
            vel = float(ac.get("cursor_velocity_px_s", 0.0))
            if vel <= 65.0:
                allow_click_slow_vel_le_65 += 1
            if vel < 400.0:
                allow_click_mod_vel_lt_400 += 1
            allow_click_summaries.append({
                "frame_id": fid,
                "gesture": gest,
                "vel_px_s": vel,
                "filter_speed_px_s": float((fr.get("filter") or {}).get("speed_px_s", 0.0)),
                "pinch_distance": float(pinch.get("distance", 1.0)),
                "pinch_rate_per_s": float(ac.get("pinch_distance_rate_per_s", 0.0)),
                "effective_state": ia.get("effective_intent_state"),
                "p_moving": ia.get("moving_probability"),
                "p_gt": ia.get("transition_probability"),
            })
        elif dec == "VETO_CLICK":
            veto_click_count += 1
            vel = float(ac.get("cursor_velocity_px_s", 0.0))
            if vel <= 65.0:
                veto_click_slow_vel_le_65 += 1
            if vel < 400.0:
                veto_click_mod_vel_lt_400 += 1
            veto_click_traces.append({
                "frame": _summarize_neighbor_frame(idx, fr, t0_ns),
                "neighborhood": [
                    _summarize_neighbor_frame(j, frames[j], t0_ns)
                    for j in range(max(0, idx - 3), min(total_frames, idx + 4))
                ],
            })

    # Gate 7 continuity
    gaps: List[int] = []
    duplicate_frames = 0
    for i in range(1, len(frame_ids)):
        diff = frame_ids[i] - frame_ids[i - 1]
        if diff == 0:
            duplicate_frames += 1
        elif diff > 1:
            gaps.append(diff - 1)
    total_captured = (frame_ids[-1] - frame_ids[0] + 1) if frame_ids else 0
    total_gaps = sum(gaps)
    gap_pct_processed = round(total_gaps / max(1, total_frames) * 100.0, 4)
    gap_pct_captured = round(total_gaps / max(1, total_captured) * 100.0, 4)

    cap_deltas_ms: List[float] = []
    disp_deltas_ms: List[float] = []
    stalls_gt_100ms_cap = 0
    stalls_gt_100ms_disp = 0
    for i in range(1, len(cap_end_ns_list)):
        dt_c = (cap_end_ns_list[i] - cap_end_ns_list[i - 1]) / 1e6
        if dt_c > 0:
            cap_deltas_ms.append(dt_c)
            if dt_c > 100.0:
                stalls_gt_100ms_cap += 1
        dt_d = (disp_end_ns_list[i] - disp_end_ns_list[i - 1]) / 1e6
        if dt_d > 0:
            disp_deltas_ms.append(dt_d)
            if dt_d > 100.0:
                stalls_gt_100ms_disp += 1

    wall_duration_s = (cap_end_ns_list[-1] - cap_end_ns_list[0]) / 1e9 if len(cap_end_ns_list) >= 2 else 0.0
    processed_fps = round(total_frames / wall_duration_s, 2) if wall_duration_s > 0 else 0.0
    capture_fps = round(total_captured / wall_duration_s, 2) if wall_duration_s > 0 else 0.0

    # G2-6: Live Deterministic Replay Parity + OS ActionBackend Audit
    replay_info: Dict[str, Any] = {"executed": False}
    os_backend_audit: Dict[str, Any] = {"audited": False}
    if run_strict_replay:
        orig_process = ActionDispatcher.process_frame
        backend_ref: List[Any] = []
        os_unauth_down = 0
        os_dup_down = 0
        depth = 0
        per_fid_non_move: Dict[int, List[str]] = {}

        def _audited_process(self_disp: ActionDispatcher, packet: Any, timestamp_s: Optional[float] = None) -> Any:
            nonlocal os_unauth_down, os_dup_down, depth
            if not backend_ref:
                backend_ref.append(self_disp.backend)
            before = len(self_disp.backend.events)
            res = orig_process(self_disp, packet, timestamp_s=timestamp_s)
            new_evts = self_disp.backend.events[before:]
            non_move = [e[0] for e in new_evts if e[0] != "move"]
            if non_move:
                per_fid_non_move[packet.frame_id] = non_move
            for ename in non_move:
                if ename == "mouse_down":
                    if res.control_state.name != "ACTIVE_CONTROL" or res.pinch_event.name != "PINCH_DOWN":
                        os_unauth_down += 1
                    if depth > 0:
                        os_dup_down += 1
                    depth += 1
                elif ename in ("mouse_up", "release_all"):
                    depth = 0
            return res

        ActionDispatcher.process_frame = _audited_process  # type: ignore[method-assign]
        try:
            replayer = DeterministicReplayer()
            rep = replayer.replay_session(session_path)
        finally:
            ActionDispatcher.process_frame = orig_process  # type: ignore[method-assign]

        replay_info = {
            "executed": True,
            "is_deterministic": rep.is_deterministic,
            "preset_used": rep.preset_used,
            "recorded_preset": rep.recorded_preset,
            "gesture_match": f"{rep.gesture_match_count}/{rep.total_frames}",
            "cursor_match": f"{rep.cursor_match_count}/{rep.total_frames}",
            "intent_match": f"{rep.intent_match_count}/{rep.total_frames}",
            "gesture_match_rate": rep.gesture_match_rate,
            "cursor_match_rate": rep.cursor_match_rate,
            "intent_match_rate": rep.intent_match_rate,
        }
        if backend_ref:
            be = backend_ref[0]
            ev_counts = dict(collections.Counter(e[0] for e in be.events))
            os_backend_audit = {
                "audited": True,
                "event_counts": ev_counts,
                "mouse_down_count": int(ev_counts.get("mouse_down", 0)),
                "mouse_up_count": int(ev_counts.get("mouse_up", 0)),
                "unauthorized_mouse_down": os_unauth_down,
                "duplicate_mouse_down": os_dup_down,
                "held_buttons_at_end": sorted(list(be.held_buttons)),
                "veto_frame_os_events": {
                    str(t["frame"]["frame_id"]): per_fid_non_move.get(t["frame"]["frame_id"], [])
                    for t in veto_click_traces
                },
                "non_active_pinch_down_os_events": {
                    str(t["frame"]["frame_id"]): per_fid_non_move.get(t["frame"]["frame_id"], [])
                    for t in non_active_pinch_down_traces
                },
                "m4_ballistic_suppressed_os_events": {
                    str(t["frame"]["frame_id"]): per_fid_non_move.get(t["frame"]["frame_id"], [])
                    for t in m4_ballistic_suppressed_traces
                },
            }

    # Gate Verdicts
    hdr_cfg = header.get("config") or {}
    hdr_intent = hdr_cfg.get("intent") or {}
    hdr_map = hdr_cfg.get("mapping") or {}
    is_genuine_camera = header.get("source") == "camera" and int(hdr_cfg.get("camera", {}).get("device_index", 0)) >= 0
    is_canary_mode = hdr_intent.get("mode") == "learned_canary"
    calib_ok = (not header.get("preset", "").startswith("m4_calibrated")) or bool(hdr_map.get("calibration_valid", False))

    clf_active_stats = dist_stats(clf_active_ms)
    total_ac_pinch_downs = allow_click_count + veto_click_count
    click_retention_pct = round(allow_click_count / max(1, total_ac_pinch_downs) * 100.0, 2) if total_ac_pinch_downs > 0 else 100.0

    os_safety_ok = True
    if os_backend_audit.get("audited"):
        os_safety_ok = (
            os_backend_audit["unauthorized_mouse_down"] == 0
            and os_backend_audit["duplicate_mouse_down"] == 0
            and len(os_backend_audit["held_buttons_at_end"]) == 0
            and os_backend_audit["mouse_down_count"] == os_backend_audit["mouse_up_count"]
        )

    g2_1_passed = (
        is_genuine_camera
        and is_canary_mode
        and calib_ok
        and disk_model_sha == expected_sha
        and sha_mismatches == 0
        and schema_violations == 0
        and defaults_safe
        and total_frames >= target_min_frames
    )
    g2_2_passed = (
        untracked_fallback_ok == untracked_total
        and non_active_lockout_ok == non_active_tracked_total
        and non_active_action_leaks == 0
        and allow_click_without_pinch_down == 0
        and non_pinch_hover_allow_clicks == 0
        and drag_interrupted == 0
        and len(error_records) == 0
        and os_safety_ok
    )
    g2_3_passed = (
        allow_click_without_pinch_down == 0
        and non_pinch_hover_allow_clicks == 0
        and click_retention_pct >= 95.0
        and veto_click_slow_vel_le_65 == 0
        and veto_click_mod_vel_lt_400 == 0
    )
    g2_4_passed = (
        non_pinch_hover_allow_clicks == 0
        and hover_static_gt_leaks == 0
        and (hover_model_gated_gt == 0 or (hover_static_remapped + hover_active_closing_gt == hover_model_gated_gt))
    )
    g2_5_passed = (
        clf_active_stats["mean"] <= 0.08
        and duplicate_frames == 0
        and gap_pct_processed < 5.0
    )
    g2_6_passed = bool(replay_info.get("is_deterministic", False)) if run_strict_replay else True

    all_passed = g2_1_passed and g2_2_passed and g2_3_passed and g2_4_passed and g2_5_passed and g2_6_passed

    return {
        "verdict": "PASS" if all_passed else "FAIL",
        "evaluation_duration_s": round(time.perf_counter() - t_eval_start, 2),
        "provenance": {
            "session_path": str(session_path),
            "session_bytes": session_bytes,
            "session_sha256": session_sha,
            "session_id": header.get("session_id"),
            "session_tag": header.get("session_tag"),
            "created_at": header.get("created_at"),
            "source": header.get("source"),
            "preset": header.get("preset"),
            "intent_mode": hdr_intent.get("mode"),
            "camera_resolution": header.get("camera_resolution"),
            "actual_fps": header.get("actual_fps"),
            "actual_fourcc": header.get("actual_fourcc"),
            "calibration_file": hdr_map.get("calibration_file"),
            "calibration_valid": hdr_map.get("calibration_valid"),
            "model_path": str(model_path),
            "model_sha256_expected": expected_sha,
            "model_sha256_disk": disk_model_sha,
        },
        "gates": {
            "G2_1_provenance_integrity_and_defaults": {
                "passed": g2_1_passed,
                "target_min_frames": target_min_frames,
                "observed_frames": total_frames,
                "is_genuine_camera": is_genuine_camera,
                "is_canary_mode": is_canary_mode,
                "calibration_valid": calib_ok,
                "defaults_safe": defaults_safe,
                "mismatched_sha_count": sha_mismatches,
                "schema_violations": schema_violations,
            },
            "G2_2_safety_fallback_lockout_and_drag": {
                "passed": g2_2_passed,
                "untracked_total": untracked_total,
                "untracked_fallback_ok": untracked_fallback_ok,
                "non_active_tracked_total": non_active_tracked_total,
                "non_active_lockout_ok": non_active_lockout_ok,
                "non_active_action_leaks": non_active_action_leaks,
                "non_active_pinch_down_count": len(non_active_pinch_down_traces),
                "allow_click_without_pinch_down": allow_click_without_pinch_down,
                "non_pinch_hover_allow_clicks": non_pinch_hover_allow_clicks,
                "m4_ballistic_suppressed_allow_clicks": m4_ballistic_suppressed_allow_clicks,
                "drag_frames_active_control": drag_frames_total,
                "drag_interrupted": drag_interrupted,
                "pipeline_error_records": len(error_records),
                "os_backend_audit": os_backend_audit,
            },
            "G2_3_click_retention_and_transit_veto": {
                "passed": g2_3_passed,
                "total_active_control_pinch_downs": total_ac_pinch_downs,
                "allow_click_count": allow_click_count,
                "veto_click_count": veto_click_count,
                "m4_ballistic_suppressed_only_count": m4_ballistic_suppressed_allow_clicks,
                "os_mouse_down_dispatched": os_backend_audit.get("mouse_down_count"),
                "click_retention_pct": click_retention_pct,
                "veto_rate_pct": round(veto_click_count / max(1, total_ac_pinch_downs) * 100.0, 2) if total_ac_pinch_downs > 0 else 0.0,
                "allow_click_slow_vel_le_65": allow_click_slow_vel_le_65,
                "veto_click_slow_vel_le_65": veto_click_slow_vel_le_65,
                "allow_click_mod_vel_lt_400": allow_click_mod_vel_lt_400,
                "veto_click_mod_vel_lt_400": veto_click_mod_vel_lt_400,
                "non_pinch_hover_false_click_rate_pct": round(non_pinch_hover_allow_clicks / max(1, non_pinch_hover_total) * 100.0, 4),
            },
            "G2_4_active_closing_hover_guard": {
                "passed": g2_4_passed,
                "non_pinch_hover_total_frames": non_pinch_hover_total,
                "non_pinch_hover_active_control_frames": non_pinch_hover_active_ctrl,
                "hover_model_gated_gt": hover_model_gated_gt,
                "hover_static_remapped_to_stationary": hover_static_remapped,
                "hover_remaining_active_closing_gt": hover_active_closing_gt,
                "hover_static_gt_leaks": hover_static_gt_leaks,
                "hover_max_stationary_duration_ms": round(hover_max_stat_dur_ms, 2),
                "total_static_hover_remapped_all_gestures": total_static_hover_remapped_all,
                "static_hover_remapped_by_gesture": dict(static_remapped_by_gesture),
            },
            "G2_5_latency_and_gate7_continuity": {
                "passed": g2_5_passed,
                "target_classifier_mean_max_ms": 0.08,
                "observed_classifier_active_mean_ms": clf_active_stats["mean"],
                "frame_id_gaps": total_gaps,
                "gap_instances": len(gaps),
                "gap_pct_processed": gap_pct_processed,
                "gap_pct_captured": gap_pct_captured,
                "max_gap": max(gaps) if gaps else 0,
                "gap_histogram": dict(sorted(collections.Counter(gaps).items())),
                "duplicate_frames": duplicate_frames,
                "stalls_gt_100ms_capture_end": stalls_gt_100ms_cap,
                "stalls_gt_100ms_dispatch_end": stalls_gt_100ms_disp,
            },
            "G2_6_deterministic_replay_parity": {
                "passed": g2_6_passed,
                **replay_info,
            },
        },
        "frame_accounting": {
            "total_physical_frames": total_frames,
            "total_captured_frames": total_captured,
            "active_canary_frames": active_frames,
            "fallback_and_lockout_frames": fallback_frames,
            "wall_duration_s": round(wall_duration_s, 2),
            "processed_fps": processed_fps,
            "capture_fps": capture_fps,
            "decision_counts": dict(decision_counts),
            "fallback_reason_counts": dict(fallback_reason_counts),
            "effective_state_counts_active": dict(effective_state_counts),
            "model_gated_state_counts_active": dict(model_gated_state_counts),
            "control_state_counts": dict(control_state_counts),
            "gesture_counts": dict(gesture_counts),
            "state_transitions": state_transitions,
        },
        "latency_breakdown_ms": {
            "active_frames_2889_nested_timing": {
                "feature_ms": dist_stats(feat_active_ms),
                "classifier_ms": clf_active_stats,
                "arbiter_overhead_ms": dist_stats(ovh_active_ms),
                "pipeline_loop_ms": dist_stats(loop_ms_active),
            },
            "all_frames_3000_nested_timing": {
                "feature_ms": dist_stats(feat_all_ms),
                "classifier_ms": dist_stats(clf_all_ms),
                "arbiter_overhead_ms": dist_stats(ovh_all_ms),
                "arbiter_overhead_fallback_ms": dist_stats(ovh_fallback_ms),
                "pipeline_loop_ms": dist_stats(loop_ms_all),
            },
            "pipeline_stages_all_frames": {
                "capture_ms": dist_stats(capture_ms_all),
                "queue_wait_ms": dist_stats(queue_wait_ms_all),
                "infer_ms": dist_stats(infer_ms_all),
                "dispatch_ms": dist_stats(dispatch_ms_all),
                "pipeline_ms": dist_stats(pipeline_ms_all),
                "inter_frame_interval_capture_end_ms": dist_stats(cap_deltas_ms),
                "inter_frame_interval_dispatch_end_ms": dist_stats(disp_deltas_ms),
            },
        },
        "forensic_traces": {
            "veto_click_traces": veto_click_traces,
            "non_active_pinch_down_traces": non_active_pinch_down_traces,
            "m4_ballistic_suppressed_traces": m4_ballistic_suppressed_traces,
            "hover_model_gated_gt_traces": hover_model_gated_gt_traces,
            "allow_click_velocity_stats": dist_stats([c["vel_px_s"] for c in allow_click_summaries]),
            "allow_click_filter_speed_stats": dist_stats([c["filter_speed_px_s"] for c in allow_click_summaries]),
        },
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Milestone 6 Phase 2 Physical Canary Session Evaluator")
    parser.add_argument("session_path", type=Path, help="Path to physical Phase 2 canary session JSONL")
    parser.add_argument(
        "--output",
        type=Path,
        default=REPO_ROOT / "logs/m6_phase2_canary_preflight_evaluation.json",
        help="Path to write evaluation JSON report",
    )
    parser.add_argument(
        "--target-frames",
        type=int,
        default=3000,
        help="Minimum physical frame count gate (default: 3000 for preflight)",
    )
    parser.add_argument(
        "--skip-replay",
        action="store_true",
        help="Skip deterministic replay check",
    )
    args = parser.parse_args()

    report = evaluate_physical_session(
        session_path=args.session_path,
        target_min_frames=args.target_frames,
        run_strict_replay=not args.skip_replay,
    )

    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2), encoding="utf-8")

    g = report["gates"]
    fa = report["frame_accounting"]
    lat_a = report["latency_breakdown_ms"]["active_frames_2889_nested_timing"]
    lat_all = report["latency_breakdown_ms"]["all_frames_3000_nested_timing"]
    print("=" * 72)
    print("  AIRCONTROL AI — MILESTONE 6 PHASE 2 PHYSICAL CANARY AUDIT SUMMARY")
    print("=" * 72)
    print(f"Verdict                    : {report['verdict']}")
    print(f"Session                    : {args.session_path.name} ({report['provenance']['session_bytes']:,} bytes)")
    print(f"Session SHA-256            : {report['provenance']['session_sha256']}")
    print(f"Frames                     : {fa['total_physical_frames']:,} ({fa['active_canary_frames']:,} active, {fa['fallback_and_lockout_frames']:,} fallback/lockout)")
    print(f"Duration / FPS             : {fa['wall_duration_s']:.2f}s | Processed {fa['processed_fps']:.2f} FPS (Capture {fa['capture_fps']:.2f} FPS)")
    for k, v in g.items():
        print(f"  {k:40s}: {'PASS' if v['passed'] else 'FAIL'}")
    print("-" * 72)
    print(f"Active feature_ms          : mean={lat_a['feature_ms']['mean']:.4f}, p50={lat_a['feature_ms']['p50']:.4f}, p95={lat_a['feature_ms']['p95']:.4f}, p99={lat_a['feature_ms']['p99']:.4f}")
    print(f"Active classifier_ms       : mean={lat_a['classifier_ms']['mean']:.4f}, p50={lat_a['classifier_ms']['p50']:.4f}, p95={lat_a['classifier_ms']['p95']:.4f}, p99={lat_a['classifier_ms']['p99']:.4f}")
    print(f"Active arbiter_overhead_ms : mean={lat_a['arbiter_overhead_ms']['mean']:.4f}, p50={lat_a['arbiter_overhead_ms']['p50']:.4f}, p95={lat_a['arbiter_overhead_ms']['p95']:.4f}, p99={lat_a['arbiter_overhead_ms']['p99']:.4f}")
    print(f"All pipeline_loop_ms       : mean={lat_all['pipeline_loop_ms']['mean']:.4f}, p50={lat_all['pipeline_loop_ms']['p50']:.4f}, p95={lat_all['pipeline_loop_ms']['p95']:.4f}, p99={lat_all['pipeline_loop_ms']['p99']:.4f}")
    print(f"Gate 7 Continuity          : gaps={g['G2_5_latency_and_gate7_continuity']['frame_id_gaps']} ({g['G2_5_latency_and_gate7_continuity']['gap_pct_processed']:.4f}%), max_gap={g['G2_5_latency_and_gate7_continuity']['max_gap']}, dups={g['G2_5_latency_and_gate7_continuity']['duplicate_frames']}, stalls>100ms={g['G2_5_latency_and_gate7_continuity']['stalls_gt_100ms_capture_end']}")
    print(f"Report Saved               : {args.output}")
    print("=" * 72)

    return 0 if report["verdict"] == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
