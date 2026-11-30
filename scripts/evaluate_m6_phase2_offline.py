"""Milestone 6 Phase 2 Offline Verification & Replay Evaluator (G2-1 through G2-6).

Replays the exact Phase 2 Gated Canary Safety-Veto + Active-Closing Arbitration Layer
(`LearnedIntentArbiter` + `ActionDispatcher`) offline across all 50,868 immutable
Milestone 6 Phase 1 physical AC-unlocked camera frames and validates all pre-registered
Phase 2 offline acceptance gates before any physical canary pilot is permitted.
"""

from __future__ import annotations

import argparse
import collections
import json
from pathlib import Path
import sys
import tempfile
from typing import Any, Dict, List, Sequence
import numpy as np

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from aircontrol.control.coordinator import ControlCoordinator
from aircontrol.control.dispatcher import ActionDispatcher
from aircontrol.control.filter import OneEuroFilter2D
from aircontrol.control.mapping import CoordinateMapper
from aircontrol.control.mock import MockActionBackend
from aircontrol.core.config import AppConfig, IntentConfig
from aircontrol.core.types import ControlState, HandLandmarks, LANDMARK_NAMES, LandmarkPacket, LandmarkPoint, Point3D
from aircontrol.gestures.dwell import DwellDetector, DwellEvent
from aircontrol.gestures.pinch import PinchDetector, PinchEvent
from aircontrol.gestures.scroll import ScrollDetector
from aircontrol.intent.arbiter import LearnedIntentArbiter
from aircontrol.intent.shadow import ACCEPTED_CANDIDATE3_SHA256, DEFAULT_SHADOW_MODEL_PATH, compute_file_sha256
from aircontrol.recording.replay import DeterministicReplayer
from aircontrol.recording.session import SessionRecorder

DEFAULT_PHASE1_SESSIONS = [
    REPO_ROOT / "logs/session_physical_m6_phase1_battery_50k_ac_unlocked_20261121_094118.jsonl",
    REPO_ROOT / "logs/session_physical_m6_phase1_battery_part2_ac_unlocked_20261123_185920.jsonl",
]
FROZEN_M3_BASELINES = [
    REPO_ROOT / "logs/session_physical_m3_pinch_aware_A.jsonl",
    REPO_ROOT / "logs/session_physical_m3_pinch_aware_B.jsonl",
]


def _dist_stats(vals: List[float]) -> Dict[str, float]:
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


def _reconstruct_packet(frame_rec: Dict[str, Any], width: int, height: int) -> LandmarkPacket:
    ts = frame_rec.get("timestamps") or {}
    hands: List[HandLandmarks] = []
    if frame_rec.get("has_tracking") and frame_rec.get("landmarks_2d"):
        lms = [
            LandmarkPoint(
                index=i,
                name=LANDMARK_NAMES[i] if i < len(LANDMARK_NAMES) else f"LANDMARK_{i}",
                x=p[0],
                y=p[1],
                z=p[2],
                visibility=p[3] if len(p) > 3 else None,
                presence=p[4] if len(p) > 4 else None,
            )
            for i, p in enumerate(frame_rec["landmarks_2d"])
        ]
        raw_w = frame_rec.get("landmarks_world")
        world_lms = [Point3D(w[0], w[1], w[2]) for w in raw_w] if (raw_w and len(raw_w) == 21) else None
        hands.append(
            HandLandmarks(
                handedness=frame_rec.get("handedness") or "Right",
                score=frame_rec.get("confidence") or 1.0,
                landmarks=lms,
                world_landmarks=world_lms,
            )
        )
    return LandmarkPacket(
        frame_id=frame_rec.get("frame_id", 0),
        t_capture_start_ns=ts.get("capture_start_ns", 0),
        t_capture_end_ns=ts.get("capture_end_ns", 0),
        t_infer_start_ns=ts.get("infer_start_ns", 0),
        t_infer_end_ns=ts.get("infer_end_ns", 0),
        image=np.zeros((1, 1, 3), dtype=np.uint8),
        hands=hands,
        width=width,
        height=height,
    )


def evaluate_g2_1_integrity_and_rollback(model_path: Path) -> Dict[str, Any]:
    """G2-1: Verify frozen model SHA-256, safe defaults, and 100% strict M3 baseline replay."""
    observed_sha = compute_file_sha256(model_path) if model_path.is_file() else ""
    sha_ok = observed_sha == ACCEPTED_CANDIDATE3_SHA256

    default_cfg = AppConfig()
    m3_cfg = AppConfig.from_preset("m3_pinch_aware")
    defaults_safe = (
        default_cfg.intent.enabled is False
        and default_cfg.intent.mode == "rule"
        and default_cfg.intent.shadow_mode is False
        and m3_cfg.intent.enabled is False
        and m3_cfg.intent.mode == "rule"
        and m3_cfg.intent.shadow_mode is False
    )

    m3_replays = []
    all_m3_det = True
    for bp in FROZEN_M3_BASELINES:
        if not bp.is_file():
            all_m3_det = False
            m3_replays.append({"session": str(bp), "exists": False, "is_deterministic": False})
            continue
        rep = DeterministicReplayer()
        summary = rep.replay_session(bp)
        m3_replays.append({
            "session": bp.name,
            "total_frames": summary.total_frames,
            "gesture_match": f"{summary.gesture_match_count}/{summary.total_frames}",
            "cursor_match": f"{summary.cursor_match_count}/{summary.total_frames}",
            "is_deterministic": summary.is_deterministic,
        })
        if not summary.is_deterministic:
            all_m3_det = False

    passed = sha_ok and defaults_safe and all_m3_det
    return {
        "passed": passed,
        "model_sha256": observed_sha,
        "model_sha256_match": sha_ok,
        "defaults_safe": defaults_safe,
        "m3_strict_replays": m3_replays,
    }


def evaluate_live_aligned_arbiter_replay(
    session_paths: Sequence[Path],
    model_path: Path,
) -> Dict[str, Any]:
    """Replay LearnedIntentArbiter directly over recorded Phase 1 streams for exact before-vs-after audit."""
    total_frames = 0
    untracked_total = 0
    untracked_fallback_ok = 0
    non_active_ctrl_total = 0
    non_active_ctrl_lockout_ok = 0
    suspended_reentry_total = 0
    suspended_reentry_lockout_ok = 0

    active_ctrl_tracked = 0
    decisions = collections.Counter()
    effective_states = collections.Counter()

    # Click audit in ACTIVE_CONTROL
    ac_pinch_clicks = 0
    ac_naive_gt_hits = 0
    ac_canary_allowed = 0
    ac_canary_vetoed = 0
    ac_slow_clicks_total = 0       # vel <= 65 px/s
    ac_slow_clicks_allowed = 0
    ac_moderate_clicks_total = 0   # vel < 400 px/s
    ac_moderate_clicks_allowed = 0
    vetoed_click_details: List[Dict[str, Any]] = []

    # Hover & stationary saturation audit
    hover_total = 0
    hover_ac_total = 0
    hover_false_clicks = 0
    phase1_hover_gt_total = 0
    phase1_hover_gt_ac = 0
    phase1_hover_gt_lockout = 0
    phase1_hover_gt_remapped_stationary = 0
    phase1_hover_gt_remapped_moving = 0
    phase1_hover_gt_still_active_closing = 0
    canary_hover_gt_ac_total = 0
    canary_hover_remapped_ac_total = 0

    # Drag preservation audit
    drag_latch_release_frames_ac = 0
    drag_interrupted_count = 0

    # Latency distributions
    clf_active_ms: List[float] = []
    ovh_active_ms: List[float] = []
    ovh_fallback_ms: List[float] = []
    ovh_all_ms: List[float] = []
    feat_active_ms: List[float] = []

    per_session_stats: List[Dict[str, Any]] = []

    for spath in session_paths:
        header: Dict[str, Any] = {}
        frames: List[Dict[str, Any]] = []
        with open(spath, "r", encoding="utf-8") as f:
            for line in f:
                rec = json.loads(line)
                if rec.get("type") == "session_header":
                    header = rec
                elif rec.get("type") == "frame":
                    frames.append(rec)

        intent_cfg_dict = dict(header.get("config", {}).get("intent", {}))
        intent_cfg_dict["mode"] = "learned_canary"
        intent_cfg_dict["shadow_model_path"] = str(model_path)
        intent_cfg = IntentConfig.model_validate(intent_cfg_dict)
        arbiter = LearnedIntentArbiter(
            config=intent_cfg,
            model_path=model_path,
            enforce_latency_guard=False,  # deterministic offline audit; latency still measured on every frame
        )
        assert arbiter.is_active, f"Arbiter failed to initialize: {arbiter.init_error}"

        s_ac_clicks = 0
        s_ac_vetoed = 0
        s_untracked = 0
        s_untracked_ok = 0
        s_clf_ms: List[float] = []
        pinch_down_active = False
        prev_ctrl = frames[0].get("control_state", "DISABLED") if frames else "DISABLED"

        for fr in frames:
            total_frames += 1
            has_trk = bool(fr.get("has_tracking", False))
            ctrl_str = fr.get("control_state", "DISABLED")
            ctrl = ControlState(ctrl_str)
            gest = fr.get("gesture", "NONE")
            pinch_d = fr.get("pinch") or {}
            p_dist = float(pinch_d.get("distance", 1.0)) if pinch_d.get("distance") is not None else 1.0
            p_evt_str = pinch_d.get("event", "NONE") or "NONE"
            try:
                p_evt = PinchEvent(p_evt_str)
            except ValueError:
                p_evt = PinchEvent.NONE
            has_scroll = gest in ("SCROLL_UP", "SCROLL_DOWN")
            ts_d = fr.get("timestamps") or {}
            t_ns = ts_d.get("dispatch_end_ns") or ts_d.get("capture_end_ns") or 0
            t_s = t_ns / 1e9

            # Mirror coordinator safety reset on leaving ACTIVE_CONTROL
            if prev_ctrl == "ACTIVE_CONTROL" and ctrl_str != "ACTIVE_CONTROL":
                arbiter.reset(reason="safety_suspension_reset")
                pinch_down_active = False

            # Track exact recorded pinch_down_active state before arbitration
            if not has_trk:
                pinch_down_active = False

            cur_pos = None
            if has_trk:
                fp = fr.get("filtered_screen") or fr.get("cursor_screen") or [0, 0]
                cur_pos = (float(fp[0]), float(fp[1]))

            res = arbiter.arbitrate(
                timestamp_s=t_s,
                cursor_pos=cur_pos,
                pinch_distance=p_dist,
                pinch_event=p_evt,
                pinch_down_active=pinch_down_active,
                control_state=ctrl,
                has_hand=has_trk,
                has_scroll=has_scroll,
            )

            decisions[res.arbitration_decision] += 1
            ovh_all_ms.append(res.arbiter_overhead_ms)

            # Fallback & lockout audits
            if not has_trk:
                untracked_total += 1
                s_untracked += 1
                ovh_fallback_ms.append(res.arbiter_overhead_ms)
                if (
                    res.is_fallback
                    and res.fallback_reason == "tracking_lost"
                    and res.dispatch_authority == 0.0
                    and not res.veto_click
                    and res.effective_intent_state is None
                    and res.classifier_latency_ms == 0.0
                ):
                    untracked_fallback_ok += 1
                    s_untracked_ok += 1
            elif ctrl != ControlState.ACTIVE_CONTROL:
                non_active_ctrl_total += 1
                ovh_fallback_ms.append(res.arbiter_overhead_ms)
                ok = (
                    res.is_fallback
                    and res.arbitration_decision == "SAFETY_LOCKOUT"
                    and res.dispatch_authority == 0.0
                    and not res.veto_click
                    and res.effective_intent_state is None
                )
                if ok:
                    non_active_ctrl_lockout_ok += 1
                if ctrl == ControlState.SUSPENDED:
                    suspended_reentry_total += 1
                    if ok:
                        suspended_reentry_lockout_ok += 1
            else:
                active_ctrl_tracked += 1
                clf_active_ms.append(res.classifier_latency_ms)
                s_clf_ms.append(res.classifier_latency_ms)
                ovh_active_ms.append(res.arbiter_overhead_ms)
                feat_active_ms.append(res.feature_latency_ms)
                effective_states[str(res.effective_intent_state)] += 1

            # Check Phase 1 1,008 saturated HOVER GT frames
            p1_si = fr.get("shadow_intent") or {}
            if gest == "HOVER":
                hover_total += 1
                if ctrl == ControlState.ACTIVE_CONTROL:
                    hover_ac_total += 1
                    if res.effective_intent_state == "GESTURE_TRANSITION":
                        canary_hover_gt_ac_total += 1
                    if res.static_hover_remapped:
                        canary_hover_remapped_ac_total += 1
                # Arbiter can never synthesize a click on HOVER
                if res.arbitration_decision == "ALLOW_CLICK":
                    hover_false_clicks += 1

                if not p1_si.get("is_fallback") and p1_si.get("state") == "GESTURE_TRANSITION":
                    phase1_hover_gt_total += 1
                    if ctrl != ControlState.ACTIVE_CONTROL:
                        phase1_hover_gt_lockout += 1
                    else:
                        phase1_hover_gt_ac += 1
                        if res.static_hover_remapped:
                            if res.effective_intent_state == "STATIONARY":
                                phase1_hover_gt_remapped_stationary += 1
                            else:
                                phase1_hover_gt_remapped_moving += 1
                        elif res.effective_intent_state == "GESTURE_TRANSITION":
                            phase1_hover_gt_still_active_closing += 1
                        else:
                            # Already non-GT because arbiter uses filtered_screen & reset-on-suspension
                            phase1_hover_gt_remapped_stationary += 1

            # Check ACTIVE_CONTROL PINCH_CLICK events
            if ctrl == ControlState.ACTIVE_CONTROL and gest == "PINCH_CLICK":
                ac_pinch_clicks += 1
                s_ac_clicks += 1
                if not p1_si.get("is_fallback") and p1_si.get("state") == "GESTURE_TRANSITION":
                    ac_naive_gt_hits += 1
                if res.cursor_velocity_px_s <= 65.0:
                    ac_slow_clicks_total += 1
                    if not res.veto_click:
                        ac_slow_clicks_allowed += 1
                if res.cursor_velocity_px_s < 400.0:
                    ac_moderate_clicks_total += 1
                    if not res.veto_click:
                        ac_moderate_clicks_allowed += 1
                if res.veto_click:
                    ac_canary_vetoed += 1
                    s_ac_vetoed += 1
                    vetoed_click_details.append({
                        "session": spath.name,
                        "frame_id": fr["frame_id"],
                        "cursor_velocity_px_s": round(res.cursor_velocity_px_s, 2),
                        "filter_speed_px_s": float((fr.get("filter") or {}).get("speed_px_s", 0.0)),
                        "moving_prob": round(res.moving_probability, 4),
                        "transition_prob": round(res.transition_probability, 4),
                        "pinch_distance": round(res.pinch_distance, 4),
                        "pinch_rate_per_s": round(res.pinch_distance_rate_per_s, 4),
                        "veto_reason": res.veto_reason,
                    })
                else:
                    ac_canary_allowed += 1

            # Check drag/latch/release preservation in ACTIVE_CONTROL
            if ctrl == ControlState.ACTIVE_CONTROL and gest in ("PINCH_LATCH", "PINCH_DRAG", "PINCH_RELEASE"):
                drag_latch_release_frames_ac += 1
                if res.veto_click or res.arbitration_decision != "PRESERVE_DRAG":
                    drag_interrupted_count += 1

            # Update pinch_down_active mirroring ActionDispatcher
            if ctrl == ControlState.ACTIVE_CONTROL and has_trk:
                if p_evt == PinchEvent.PINCH_DOWN and not res.veto_click and not has_scroll:
                    pinch_down_active = True
                elif p_evt == PinchEvent.PINCH_UP:
                    pinch_down_active = False

            prev_ctrl = ctrl_str

        per_session_stats.append({
            "session": spath.name,
            "total_frames": len(frames),
            "untracked_frames": s_untracked,
            "untracked_fallback_compliance_pct": round(s_untracked_ok / max(1, s_untracked) * 100.0, 2),
            "ac_pinch_clicks": s_ac_clicks,
            "ac_canary_vetoed": s_ac_vetoed,
            "ac_click_retention_pct": round((s_ac_clicks - s_ac_vetoed) / max(1, s_ac_clicks) * 100.0, 2),
            "clf_active_latency_ms": _dist_stats(s_clf_ms),
        })

    naive_fnr_pct = round((ac_pinch_clicks - ac_naive_gt_hits) / max(1, ac_pinch_clicks) * 100.0, 2)
    canary_veto_pct = round(ac_canary_vetoed / max(1, ac_pinch_clicks) * 100.0, 2)
    canary_retention_pct = round(ac_canary_allowed / max(1, ac_pinch_clicks) * 100.0, 2)
    slow_retention_pct = round(ac_slow_clicks_allowed / max(1, ac_slow_clicks_total) * 100.0, 2)
    moderate_retention_pct = round(ac_moderate_clicks_allowed / max(1, ac_moderate_clicks_total) * 100.0, 2)

    return {
        "total_frames": total_frames,
        "active_control_tracked_frames": active_ctrl_tracked,
        "decision_counts": dict(decisions),
        "effective_state_counts_active_control": dict(effective_states),
        "fallback_and_lockout": {
            "untracked_total": untracked_total,
            "untracked_fallback_ok": untracked_fallback_ok,
            "untracked_fallback_compliance_pct": round(untracked_fallback_ok / max(1, untracked_total) * 100.0, 4),
            "non_active_control_tracked_total": non_active_ctrl_total,
            "non_active_control_lockout_ok": non_active_ctrl_lockout_ok,
            "suspended_reentry_total": suspended_reentry_total,
            "suspended_reentry_lockout_ok": suspended_reentry_lockout_ok,
        },
        "click_arbitration_active_control": {
            "total_pinch_clicks": ac_pinch_clicks,
            "phase1_naive_positive_gate_tp": ac_naive_gt_hits,
            "phase1_naive_positive_gate_fn": ac_pinch_clicks - ac_naive_gt_hits,
            "phase1_naive_fnr_pct": naive_fnr_pct,
            "phase2_canary_allowed": ac_canary_allowed,
            "phase2_canary_vetoed": ac_canary_vetoed,
            "phase2_canary_veto_rate_pct": canary_veto_pct,
            "phase2_canary_click_retention_pct": canary_retention_pct,
            "slow_stationary_clicks_vel_le_65": {
                "total": ac_slow_clicks_total,
                "allowed": ac_slow_clicks_allowed,
                "retention_pct": slow_retention_pct,
                "fnr_pct": round(100.0 - slow_retention_pct, 2),
            },
            "moderate_clicks_vel_lt_400": {
                "total": ac_moderate_clicks_total,
                "allowed": ac_moderate_clicks_allowed,
                "retention_pct": moderate_retention_pct,
                "fnr_pct": round(100.0 - moderate_retention_pct, 2),
            },
            "vetoed_click_details": vetoed_click_details,
        },
        "hover_and_stationary_saturation": {
            "hover_total_frames": hover_total,
            "hover_active_control_frames": hover_ac_total,
            "hover_false_clicks": hover_false_clicks,
            "hover_false_click_rate_pct": round(hover_false_clicks / max(1, hover_total) * 100.0, 4),
            "phase1_saturated_hover_gt_total": phase1_hover_gt_total,
            "phase1_saturated_hover_gt_lockout_non_active": phase1_hover_gt_lockout,
            "phase1_saturated_hover_gt_in_active_control": phase1_hover_gt_ac,
            "phase1_saturated_hover_gt_remapped_stationary": phase1_hover_gt_remapped_stationary,
            "phase1_saturated_hover_gt_remapped_moving": phase1_hover_gt_remapped_moving,
            "phase1_saturated_hover_gt_remaining_active_closing": phase1_hover_gt_still_active_closing,
            "phase1_saturated_hover_gt_reduction_pct": round(
                (1.0 - phase1_hover_gt_still_active_closing / max(1, phase1_hover_gt_total)) * 100.0, 2
            ),
            "phase1_saturated_hover_gt_ac_reduction_pct": round(
                (1.0 - phase1_hover_gt_still_active_closing / max(1, phase1_hover_gt_ac)) * 100.0, 2
            ),
            "canary_hover_gt_active_control_total": canary_hover_gt_ac_total,
            "canary_hover_static_remaps_active_control": canary_hover_remapped_ac_total,
        },
        "drag_preservation": {
            "active_control_drag_latch_release_frames": drag_latch_release_frames_ac,
            "interrupted_frames": drag_interrupted_count,
        },
        "latency_ms": {
            "classifier_active": _dist_stats(clf_active_ms),
            "feature_active": _dist_stats(feat_active_ms),
            "arbiter_overhead_active": _dist_stats(ovh_active_ms),
            "arbiter_overhead_fallback": _dist_stats(ovh_fallback_ms),
            "arbiter_overhead_all": _dist_stats(ovh_all_ms),
        },
        "per_session": per_session_stats,
    }


def evaluate_end_to_end_dispatcher_and_roundtrip_replay(
    session_path_2k: Path,
    model_path: Path,
) -> Dict[str, Any]:
    """G2-2 & G2-6: Full ActionDispatcher + MockActionBackend + SessionRecorder + DeterministicReplayer parity."""
    header, frames, events = SessionRecorder.load_jsonl(session_path_2k)
    res_wh = header.get("camera_resolution", [640, 480])
    cam_w, cam_h = int(res_wh[0]), int(res_wh[1])

    cfg = AppConfig.from_preset("m3_pinch_aware")
    cfg.intent.mode = "learned_canary"
    cfg.intent.shadow_model_path = str(model_path)

    backend = MockActionBackend()
    init_state = ControlState(frames[0].get("control_state", "DISABLED")) if frames else ControlState.DISABLED
    coordinator = ControlCoordinator(backend=backend, initial_state=init_state)
    mapper = CoordinateMapper.from_config(cfg.mapping, screen_size=backend.get_screen_size())
    pinch_det = PinchDetector(
        press_threshold=cfg.gesture.press_threshold,
        release_threshold=cfg.gesture.release_threshold,
        hysteresis_enabled=cfg.gesture.hysteresis_enabled,
        rearm_enabled=cfg.gesture.rearm_enabled,
        depth_consistency_enabled=False,
    )
    scroll_det = ScrollDetector(scroll_threshold=cfg.gesture.scroll_threshold)
    flt = OneEuroFilter2D(
        fc_min=cfg.filters.fc_min,
        beta=cfg.filters.beta,
        d_cutoff=cfg.filters.d_cutoff,
        max_gap_s=cfg.filters.max_gap_s,
        pinch_stabilization=cfg.filters.pinch_stabilization,
    )
    arbiter = LearnedIntentArbiter(config=cfg.intent, model_path=model_path, enforce_latency_guard=False)
    dispatcher = ActionDispatcher(
        backend=backend,
        coordinator=coordinator,
        mapper=mapper,
        pinch_detector=pinch_det,
        scroll_detector=scroll_det,
        filter=flt,
        latch_enabled=cfg.gesture.latch_enabled,
        latch_radius_px=cfg.gesture.latch_radius_px,
        latch_timeout_s=cfg.gesture.latch_timeout_s,
        pre_pinch_stabilization_max_speed_px_s=None,
        pinch_precedence_over_scroll=False,
        learned_arbiter=arbiter,
    )

    state_events = sorted(
        [e for e in events if e.get("type") == "state_transition"],
        key=lambda x: x.get("timestamp_ns", 0),
    )
    ev_idx = 0
    mouse_downs_without_pinch_down = 0
    duplicate_mouse_downs = 0
    actions_during_non_active = 0
    mouse_down_total = 0
    mouse_up_total = 0

    with tempfile.TemporaryDirectory() as tmpdir:
        out_jsonl = Path(tmpdir) / "phase2_canary_roundtrip.jsonl"
        recorder = SessionRecorder(config=cfg, file_path=out_jsonl, session_tag="phase2_canary_roundtrip")
        try:
            for fr in frames:
                pkt = _reconstruct_packet(fr, cam_w, cam_h)
                ts_d = fr.get("timestamps") or {}
                t_ns = ts_d.get("dispatch_end_ns") or ts_d.get("capture_end_ns") or 0
                t_s = t_ns / 1e9 if t_ns > 0 else None

                while ev_idx < len(state_events) and t_ns > 0 and state_events[ev_idx].get("timestamp_ns", 0) <= t_ns:
                    ev = state_events[ev_idx]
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
                    # Preserve historical monotonic timestamp so DeterministicReplayer aligns state transitions identically
                    recorder._enqueue_record(dict(ev), immediate_flush=False)
                    ev_idx += 1

                prev_n = len(backend.events)
                was_pressed_before = dispatcher._pinch_down_active
                ae = dispatcher.process_frame(pkt, timestamp_s=t_s)
                new_evts = backend.events[prev_n:]

                for be in new_evts:
                    act_type = be[0]
                    if act_type == "mouse_down":
                        mouse_down_total += 1
                        if ae.pinch_event != PinchEvent.PINCH_DOWN:
                            mouse_downs_without_pinch_down += 1
                        if was_pressed_before:
                            duplicate_mouse_downs += 1
                    elif act_type == "mouse_up":
                        mouse_up_total += 1
                    if ae.control_state != ControlState.ACTIVE_CONTROL and act_type not in ("mouse_up", "release_all"):
                        actions_during_non_active += 1

                recorder.record_frame(pkt, ae)
        finally:
            recorder.close()

        # Verify 100.0% deterministic replay parity on the recorded Phase 2 canary session (G2-6)
        replayer = DeterministicReplayer()
        rep_summary = replayer.replay_session(out_jsonl)

    return {
        "frames_replayed": len(frames),
        "mouse_down_total": mouse_down_total,
        "mouse_up_total": mouse_up_total,
        "mouse_downs_without_pinch_down": mouse_downs_without_pinch_down,
        "duplicate_mouse_downs": duplicate_mouse_downs,
        "actions_during_non_active": actions_during_non_active,
        "final_left_button_held": bool(backend.held_buttons),
        "roundtrip_replay_deterministic": rep_summary.is_deterministic,
        "roundtrip_gesture_match": f"{rep_summary.gesture_match_count}/{rep_summary.total_frames}",
        "roundtrip_cursor_match": f"{rep_summary.cursor_match_count}/{rep_summary.total_frames}",
        "roundtrip_intent_match": f"{rep_summary.intent_match_count}/{rep_summary.total_frames}",
    }


def evaluate_g2_4_dwell_compatibility(model_path: Path) -> Dict[str, Any]:
    """G2-4: Verify active-closing guard eliminates spurious dwell aborts during 5,000 ms stationary hold."""
    cfg = AppConfig.from_preset("m4_full")
    cfg.intent.mode = "learned_canary"
    cfg.intent.shadow_model_path = str(model_path)

    arbiter = LearnedIntentArbiter(config=cfg.intent, model_path=model_path, enforce_latency_guard=False)
    dwell = DwellDetector(config=cfg.dwell)  # require_stationary_intent=True, dwell_duration_ms=800.0

    dwell_clicks = 0
    raw_gt_frames = 0
    gated_gt_frames = 0
    remapped_stationary_frames = 0
    effective_gt_frames = 0

    # Simulate 5,000 ms (150 frames @ 30 FPS) stationary hold with relaxed fingers at pinch_dist=0.31, rate=0.0
    t = 100.0
    for i in range(150):
        t += 1.0 / 30.0
        res = arbiter.arbitrate(
            timestamp_s=t,
            cursor_pos=(960.0, 540.0),
            pinch_distance=0.31,
            pinch_event=PinchEvent.NONE,
            pinch_down_active=False,
            control_state=ControlState.ACTIVE_CONTROL,
            has_hand=True,
        )
        if res.model_raw_state == "GESTURE_TRANSITION":
            raw_gt_frames += 1
        if res.model_gated_state == "GESTURE_TRANSITION":
            gated_gt_frames += 1
        if res.static_hover_remapped and res.effective_intent_state == "STATIONARY":
            remapped_stationary_frames += 1
        if res.effective_intent_state == "GESTURE_TRANSITION":
            effective_gt_frames += 1

        dres = dwell.update(
            timestamp_s=t,
            cursor_pos=(960, 540),
            has_hand=True,
            control_active=True,
            pinch_event=PinchEvent.NONE,
            pinch_pressed=False,
            has_scroll=False,
            intent_state=res.effective_intent_state,
        )
        if dres.event == DwellEvent.DWELL_CLICK:
            dwell_clicks += 1

    return {
        "passed": (dwell_clicks >= 1 and effective_gt_frames == 0 and remapped_stationary_frames > 0),
        "simulated_frames": 150,
        "duration_ms": 5000.0,
        "pinch_distance": 0.31,
        "raw_gt_frames_saturated": raw_gt_frames,
        "model_gated_gt_frames_leaked": gated_gt_frames,
        "arbiter_remapped_to_stationary": remapped_stationary_frames,
        "effective_gt_frames_after_guard": effective_gt_frames,
        "dwell_clicks_completed": dwell_clicks,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Milestone 6 Phase 2 Offline Verification Evaluator")
    parser.add_argument(
        "--sessions",
        nargs="+",
        type=Path,
        default=DEFAULT_PHASE1_SESSIONS,
        help="Phase 1 physical session JSONL files to replay",
    )
    parser.add_argument(
        "--model",
        type=Path,
        default=REPO_ROOT / DEFAULT_SHADOW_MODEL_PATH,
        help="Frozen Candidate 3 model path",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=REPO_ROOT / "logs/m6_phase2_offline_evaluation.json",
        help="Output JSON evaluation path",
    )
    args = parser.parse_args()

    g2_1 = evaluate_g2_1_integrity_and_rollback(args.model)
    live_aligned = evaluate_live_aligned_arbiter_replay(args.sessions, args.model)
    e2e = evaluate_end_to_end_dispatcher_and_roundtrip_replay(args.sessions[-1], args.model)
    g2_4 = evaluate_g2_4_dwell_compatibility(args.model)

    # Gate evaluations
    g2_2_passed = (
        e2e["mouse_downs_without_pinch_down"] == 0
        and e2e["duplicate_mouse_downs"] == 0
        and e2e["actions_during_non_active"] == 0
        and live_aligned["drag_preservation"]["interrupted_frames"] == 0
        and live_aligned["fallback_and_lockout"]["untracked_fallback_compliance_pct"] == 100.0
        and live_aligned["fallback_and_lockout"]["suspended_reentry_lockout_ok"]
        == live_aligned["fallback_and_lockout"]["suspended_reentry_total"]
    )
    g2_3_passed = (
        live_aligned["hover_and_stationary_saturation"]["hover_false_clicks"] == 0
        and live_aligned["click_arbitration_active_control"]["phase2_canary_click_retention_pct"] >= 95.0
        and live_aligned["click_arbitration_active_control"]["slow_stationary_clicks_vel_le_65"]["retention_pct"] == 100.0
    )
    g2_5_latency_passed = live_aligned["latency_ms"]["classifier_active"]["mean"] <= 0.08
    g2_6_passed = bool(e2e["roundtrip_replay_deterministic"])

    all_offline_passed = (
        g2_1["passed"]
        and g2_2_passed
        and g2_3_passed
        and g2_4["passed"]
        and g2_5_latency_passed
        and g2_6_passed
    )

    report = {
        "verdict": "PASS_OFFLINE_READY_FOR_CANARY_PREFLIGHT" if all_offline_passed else "BLOCKED",
        "gates": {
            "G2_1_frozen_integrity_and_rollback": g2_1,
            "G2_2_click_drag_and_fallback_safety": {
                "passed": g2_2_passed,
                "e2e_dispatcher": e2e,
                "drag_preservation": live_aligned["drag_preservation"],
                "fallback_and_lockout": live_aligned["fallback_and_lockout"],
            },
            "G2_3_transit_veto_and_click_retention": {
                "passed": g2_3_passed,
                "click_arbitration_active_control": live_aligned["click_arbitration_active_control"],
                "hover_and_stationary_saturation": live_aligned["hover_and_stationary_saturation"],
            },
            "G2_4_dwell_compatibility": g2_4,
            "G2_5_latency_budget_offline": {
                "passed": g2_5_latency_passed,
                "target_classifier_mean_max_ms": 0.08,
                "latency_ms": live_aligned["latency_ms"],
                "note": "Physical A/B Fitts throughput portion of G2-5 executes in live canary pilot after offline gate PASS.",
            },
            "G2_6_deterministic_replay_parity": {
                "passed": g2_6_passed,
                "roundtrip_gesture_match": e2e["roundtrip_gesture_match"],
                "roundtrip_cursor_match": e2e["roundtrip_cursor_match"],
                "roundtrip_intent_match": e2e["roundtrip_intent_match"],
            },
        },
        "live_aligned_50k_audit": live_aligned,
    }

    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2), encoding="utf-8")

    print("=" * 72)
    print("   AIRCONTROL AI — MILESTONE 6 PHASE 2 OFFLINE VERIFICATION SUMMARY")
    print("=" * 72)
    print(f"Verdict                    : {report['verdict']}")
    print(f"Total Phase 1 Frames       : {live_aligned['total_frames']:,}")
    print(f"G2-1 Integrity & Rollback  : {'PASS' if g2_1['passed'] else 'FAIL'}")
    print(f"G2-2 Click/Drag/Fallback   : {'PASS' if g2_2_passed else 'FAIL'}")
    print(f"G2-3 Retention & Hover FP  : {'PASS' if g2_3_passed else 'FAIL'}")
    print(f"G2-4 Dwell Compatibility   : {'PASS' if g2_4['passed'] else 'FAIL'}")
    print(f"G2-5 Offline Latency       : {'PASS' if g2_5_latency_passed else 'FAIL'} (Clf mean {live_aligned['latency_ms']['classifier_active']['mean']:.4f} ms)")
    print(f"G2-6 Replay Parity         : {'PASS' if g2_6_passed else 'FAIL'} ({e2e['roundtrip_gesture_match']} / {e2e['roundtrip_intent_match']})")
    ca = live_aligned["click_arbitration_active_control"]
    hs = live_aligned["hover_and_stationary_saturation"]
    fb = live_aligned["fallback_and_lockout"]
    print("-" * 72)
    print(f"Naive Positive-Gate FNR    : {ca['phase1_naive_fnr_pct']:.2f}% ({ca['phase1_naive_positive_gate_fn']}/{ca['total_pinch_clicks']} missed)")
    print(f"Phase 2 Canary Click Ret.  : {ca['phase2_canary_click_retention_pct']:.2f}% ({ca['phase2_canary_allowed']}/{ca['total_pinch_clicks']} allowed; {ca['phase2_canary_vetoed']} ballistic vetoes)")
    print(f"Slow Click Retention <=65  : {ca['slow_stationary_clicks_vel_le_65']['retention_pct']:.2f}% ({ca['slow_stationary_clicks_vel_le_65']['allowed']}/{ca['slow_stationary_clicks_vel_le_65']['total']})")
    print(f"HOVER False-Click Rate     : {hs['hover_false_click_rate_pct']:.4f}% ({hs['hover_false_clicks']}/{hs['hover_total_frames']})")
    print(f"Phase 1 Hover GT Mitigated : {hs['phase1_saturated_hover_gt_reduction_pct']:.2f}% ({hs['phase1_saturated_hover_gt_total']} -> {hs['phase1_saturated_hover_gt_remaining_active_closing']} active-closing)")
    print(f"Untracked Fallback Comp.   : {fb['untracked_fallback_compliance_pct']:.2f}% ({fb['untracked_fallback_ok']}/{fb['untracked_total']})")
    print(f"Suspended Reentry Lockout  : {fb['suspended_reentry_lockout_ok']}/{fb['suspended_reentry_total']}")
    print(f"Arbiter Overhead (All)     : mean={live_aligned['latency_ms']['arbiter_overhead_all']['mean']:.4f} ms, p95={live_aligned['latency_ms']['arbiter_overhead_all']['p95']:.4f} ms, p99={live_aligned['latency_ms']['arbiter_overhead_all']['p99']:.4f} ms")
    print(f"Report Written             : {args.output}")
    print("=" * 72)

    return 0 if all_offline_passed else 1


if __name__ == "__main__":
    sys.exit(main())
