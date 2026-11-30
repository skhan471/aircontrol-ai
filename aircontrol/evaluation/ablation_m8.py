"""Deterministic 6-Configuration Ablation Ladder & Multi-Format Exporter (Milestone 8 Step 8.1).

Replays identical recorded `.jsonl` landmark streams deterministically across the 6 pre-registered
AirControl AI configurations using the production `DeterministicReplayer` / `ActionDispatcher` stack:
  - C1: `baseline_raw`     — Raw Baseline (Index Tip, unfiltered, no latch/hysteresis)
  - C2: `m3_fixed`         — Fixed Low-Pass Filter (fc=1.5 Hz, Index MCP, hysteresis)
  - C3: `m3_one_euro`      — Adaptive One Euro Filter (fc_min=1.0 Hz, beta=0.005, no latch)
  - C4: `m3_pinch_aware`   — Frozen M3 Baseline (One Euro + Pinch-Aware Stabilization + Target Latch)
  - C5: `m4_calibrated`    — Calibrated Precision + Rule Intent (`mode="rule"`, reachability calibration)
  - C6: `m4_calibrated`    — Full Engine (`mode="learned_canary"` + frozen Candidate 3 + calibration)

Scientific transparency invariant:
All metrics computed by this engine are explicitly tagged as **OFFLINE OPEN-LOOP REPLAY ABLATION**
(fixed recorded hand trajectories replayed across configurations, distinct from closed-loop live
human-in-the-loop sessions where users adapt their hand trajectory in real time).
"""

from __future__ import annotations

import csv
from dataclasses import dataclass
from datetime import datetime, timezone
import html
import json
import math
from pathlib import Path
import time
from typing import Any, Dict, List, Literal, Optional, Sequence, Tuple
import numpy as np

from aircontrol.control.mapping import CoordinateMapper
from aircontrol.core.config import AppConfig, PresetName
from aircontrol.core.logger import get_logger
from aircontrol.core.resources import resolve_resource_path
from aircontrol.core.types import ControlState
from aircontrol.evaluation.calibration import apply_calibration_to_mapper
from aircontrol.evaluation.report_export import load_session_resilient
from aircontrol.evaluation.statistics_m8 import evaluate_paired_comparison_family
from aircontrol.gestures.pinch import PinchEvent
from aircontrol.intent.shadow import (
    ACCEPTED_CANDIDATE3_SHA256,
    DEFAULT_SHADOW_MODEL_PATH,
    compute_file_sha256,
)
from aircontrol.recording.replay import DeterministicReplayer, ReplaySummary

logger = get_logger("evaluation.ablation_m8")

EVIDENCE_TYPE_OPEN_LOOP = "OFFLINE_OPEN_LOOP_REPLAY_ABLATION"
EVIDENCE_DISCLAIMER = (
    "OFFLINE OPEN-LOOP REPLAY ABLATION: Metrics below evaluate identical recorded hand landmark "
    "trajectories replayed deterministically across C1-C6 without closed-loop human visual feedback. "
    "Closed-loop Fitts' acquisition speed/completion gains require live interactive A/B sessions."
)


@dataclass(frozen=True)
class AblationConfigSpec:
    """Immutable specification of one rung in the 6-configuration ablation ladder."""

    config_id: str
    short_name: str
    description: str
    preset: PresetName
    intent_mode: Literal["rule", "shadow", "learned_canary"] = "rule"
    use_calibration: bool = False


ABLATION_CONFIGS: Tuple[AblationConfigSpec, ...] = (
    AblationConfigSpec(
        config_id="C1",
        short_name="Raw Baseline",
        description="Index Tip anchor, unfiltered, no hysteresis, no latch (baseline_raw)",
        preset="baseline_raw",
        intent_mode="rule",
        use_calibration=False,
    ),
    AblationConfigSpec(
        config_id="C2",
        short_name="Fixed Low-Pass",
        description="Index MCP anchor, fixed low-pass filter fc=1.5 Hz, hysteresis (m3_fixed)",
        preset="m3_fixed",
        intent_mode="rule",
        use_calibration=False,
    ),
    AblationConfigSpec(
        config_id="C3",
        short_name="One Euro (Fixed)",
        description="Index MCP anchor, adaptive One Euro filter, no latch (m3_one_euro)",
        preset="m3_one_euro",
        intent_mode="rule",
        use_calibration=False,
    ),
    AblationConfigSpec(
        config_id="C4",
        short_name="Pinch-Aware M3",
        description="Frozen M3 baseline: One Euro + pinch stabilization + target latch (m3_pinch_aware)",
        preset="m3_pinch_aware",
        intent_mode="rule",
        use_calibration=False,
    ),
    AblationConfigSpec(
        config_id="C5",
        short_name="Calibrated + Rule",
        description="Precision gain + reachability calibration + pinch-lock + rule intent (m4_calibrated/rule)",
        preset="m4_calibrated",
        intent_mode="rule",
        use_calibration=True,
    ),
    AblationConfigSpec(
        config_id="C6",
        short_name="Full Engine (Canary)",
        description="Calibrated precision + opt-in Safety-Veto/Active-Closing Candidate 3 (m4_calibrated/learned_canary)",
        preset="m4_calibrated",
        intent_mode="learned_canary",
        use_calibration=True,
    ),
)

ADJACENT_LADDER_PAIRS: Tuple[Tuple[str, str], ...] = (
    ("C1", "C2"),
    ("C2", "C3"),
    ("C3", "C4"),
    ("C4", "C5"),
    ("C5", "C6"),
)

ANCHOR_COMPARISON_PAIRS: Tuple[Tuple[str, str], ...] = (
    ("C1", "C4"),
    ("C1", "C6"),
    ("C4", "C6"),
)

STATISTICAL_METRICS: Tuple[Tuple[str, str, str], ...] = (
    ("stationary_jitter_rms_px", "Stationary Jitter RMS (px)", "lower_better"),
    ("jitter_energy_px", "Jitter Energy (px/fr^2)", "lower_better"),
    ("path_efficiency", "Path Efficiency (0-1)", "higher_better"),
    ("pinch_onset_displacement_px", "Pinch-Onset Click Offset (px)", "lower_better"),
    ("non_click_or_transit_false_clicks", "Non-Click / Transit False Clicks", "lower_better"),
)


@dataclass(frozen=True)
class AblationExportResult:
    """Paths and structured data returned by run_and_export_m8_ablation."""

    json_path: Path
    summary_csv_path: Path
    units_csv_path: Path
    stats_csv_path: Path
    markdown_path: Path
    latex_path: Path
    html_path: Path
    report_data: Dict[str, Any]


def build_ablation_app_config(
    spec: AblationConfigSpec,
    calibration_file: Optional[Path] = None,
    screen_size: Tuple[int, int] = (1920, 1080),
) -> Tuple[AppConfig, bool]:
    """Construct an isolated AppConfig for one ablation rung without mutating global defaults."""
    cfg = AppConfig.from_preset(spec.preset)
    cfg.intent.mode = spec.intent_mode
    cfg.intent.shadow_mode = (spec.intent_mode == "shadow")

    cal_applied = False
    if spec.use_calibration and calibration_file is not None:
        resolved = resolve_resource_path(calibration_file)
        if resolved.is_file():
            try:
                calib_dict = json.loads(resolved.read_text(encoding="utf-8"))
                tmp_mapper = CoordinateMapper.from_config(cfg.mapping, screen_size=screen_size)
                cal_applied = bool(
                    apply_calibration_to_mapper(
                        tmp_mapper,
                        calib_dict,
                        app_config=cfg,
                        allow_partial=False,
                    )
                )
                if cal_applied:
                    cfg.mapping.calibration_file = str(resolved)
            except Exception as exc:
                logger.warning("Failed to apply calibration %s for %s: %s", resolved, spec.config_id, exc)
    return cfg, cal_applied


def _extract_frame_timestamps_s(frames: List[Dict[str, Any]]) -> List[float]:
    ts_list: List[float] = []
    for idx, fr in enumerate(frames):
        ts = fr.get("timestamps") or {}
        ns = ts.get("dispatch_end_ns") or ts.get("capture_end_ns") or 0
        if ns and int(ns) > 0:
            ts_list.append(int(ns) / 1e9)
        else:
            ts_list.append(idx * (1.0 / 30.0))
    return ts_list


def _compute_input_raw_kinematics(
    frames: List[Dict[str, Any]],
    timestamps_s: List[float],
    screen_size: Tuple[int, int] = (1920, 1080),
) -> Tuple[List[float], List[bool]]:
    """Compute input-only raw hand speed (px/s) and shared stationary mask from recorded INDEX_MCP landmarks.

    Derived strictly from recorded input landmarks so C1-C6 are evaluated over the exact same
    stationary and ballistic-transit frames without circularity.
    """
    n = len(frames)
    speeds = [0.0] * n
    w, h = float(screen_size[0]), float(screen_size[1])

    prev_pt: Optional[Tuple[float, float]] = None
    prev_t: Optional[float] = None
    for i, fr in enumerate(frames):
        if not fr.get("has_tracking", False):
            prev_pt = None
            prev_t = None
            continue
        lms = fr.get("landmarks_2d")
        pt: Optional[Tuple[float, float]] = None
        if isinstance(lms, list) and len(lms) > 5:
            pt = (float(lms[5][0]) * w, float(lms[5][1]) * h)
        else:
            cur = fr.get("cursor_screen")
            pt = (float(cur[0]), float(cur[1])) if (isinstance(cur, list) and len(cur) == 2) else None
        if pt is None:
            prev_pt = None
            prev_t = None
            continue
        t_now = timestamps_s[i]
        if prev_pt is not None and prev_t is not None:
            dt = t_now - prev_t
            if 1e-4 < dt <= 0.25:
                speeds[i] = math.hypot(pt[0] - prev_pt[0], pt[1] - prev_pt[1]) / dt
        prev_pt = pt
        prev_t = t_now

    # Mark stationary runs: tracked frames with input speed < 45 px/s for >= 4 consecutive frames
    stationary_mask = [False] * n
    run_start: Optional[int] = None
    for i, fr in enumerate(frames):
        is_low = bool(fr.get("has_tracking", False)) and speeds[i] < 45.0
        if is_low:
            if run_start is None:
                run_start = i
        else:
            if run_start is not None and (i - run_start) >= 4:
                for k in range(run_start, i):
                    stationary_mask[k] = True
            run_start = None
    if run_start is not None and (n - run_start) >= 4:
        for k in range(run_start, n):
            stationary_mask[k] = True

    return speeds, stationary_mask


def _build_shared_paired_units(
    session_stem: str,
    frames: List[Dict[str, Any]],
    events: List[Dict[str, Any]],
    timestamps_s: List[float],
    window_s: float = 5.0,
) -> List[Dict[str, Any]]:
    """Build identical timestamp-aligned paired analysis units shared across C1-C6 for a session.

    Uses recorded task trials (`trial_start`/`trial_end`) when present, otherwise partitions
    tracked frames into non-overlapping `window_s` temporal windows.
    """
    t_starts = [
        e for e in events
        if e.get("type") == "task_event" and e.get("event_subtype") == "trial_start"
    ]
    t_ends = {
        str(e.get("trial_id", "")): e
        for e in events
        if e.get("type") == "task_event" and e.get("event_subtype") == "trial_end"
    }

    units: List[Dict[str, Any]] = []
    if t_starts:
        frame_ns = [
            int((fr.get("timestamps") or {}).get("dispatch_end_ns") or (fr.get("timestamps") or {}).get("capture_end_ns") or 0)
            for fr in frames
        ]
        for ts in t_starts:
            tid = str(ts.get("trial_id", ""))
            tname = str(ts.get("task_name", "UNKNOWN"))
            te = t_ends.get(tid)
            s_ns = int(ts.get("timestamp_ns", 0) or 0)
            e_ns = int(te.get("timestamp_ns", 0) or 0) if te else (frame_ns[-1] if frame_ns else s_ns)
            indices = [i for i, fns in enumerate(frame_ns) if s_ns <= fns <= e_ns]
            if len(indices) >= 4:
                units.append({
                    "unit_id": f"{session_stem}:{tid}",
                    "session_stem": session_stem,
                    "unit_type": "trial",
                    "task_name": tname,
                    "indices": indices,
                })
        if units:
            return units

    # Non-task session (e.g., frozen M3 baselines A & B): partition into 5.0 s temporal windows
    if not frames:
        return []
    win_idx = 0
    cur_indices: List[int] = []
    win_t0 = timestamps_s[0]
    for i, t_now in enumerate(timestamps_s):
        if cur_indices and (t_now - win_t0) >= window_s:
            if len(cur_indices) >= 8:
                win_idx += 1
                units.append({
                    "unit_id": f"{session_stem}:win_{win_idx:03d}",
                    "session_stem": session_stem,
                    "unit_type": "window",
                    "task_name": "FREE_INTERACTION",
                    "indices": cur_indices,
                })
            cur_indices = [i]
            win_t0 = t_now
        else:
            cur_indices.append(i)
    if len(cur_indices) >= 8:
        win_idx += 1
        units.append({
            "unit_id": f"{session_stem}:win_{win_idx:03d}",
            "session_stem": session_stem,
            "unit_type": "window",
            "task_name": "FREE_INTERACTION",
            "indices": cur_indices,
        })
    return units


def _compute_unit_metrics(
    unit: Dict[str, Any],
    summary: ReplaySummary,
    frames: List[Dict[str, Any]],
    timestamps_s: List[float],
    raw_speeds: List[float],
    stationary_mask: List[bool],
) -> Dict[str, Any]:
    """Compute exact open-loop replay metrics for one paired unit under one configuration."""
    indices: List[int] = unit["indices"]
    task_name: str = unit["task_name"]
    is_non_click_task = task_name in ("HOLD_STILL", "SLOW_TRACE", "DISTRACTORS", "DIAGNOSTIC_HOVER")
    is_hold_still = (task_name == "HOLD_STILL")

    comps = summary.comparisons
    tracked_active_pts: List[Tuple[int, float, float]] = []
    stat_runs: List[List[Tuple[float, float]]] = []
    cur_stat_run: List[Tuple[float, float]] = []

    pinch_offsets: List[float] = []
    dispatched_clicks = 0
    physical_pinch_downs = 0
    non_click_or_transit_false = 0
    veto_clicks = 0
    static_remapped = 0
    drag_frames = 0
    drag_interruptions = 0

    for idx in indices:
        if idx >= len(comps):
            continue
        c = comps[idx]
        ev = c.action_event
        has_trk = bool(frames[idx].get("has_tracking", False))
        is_active = (ev.control_state == ControlState.ACTIVE_CONTROL)
        cx, cy = float(ev.cursor_pos[0]), float(ev.cursor_pos[1])

        if has_trk and is_active:
            tracked_active_pts.append((idx, cx, cy))

        # Stationary RMS segment collection (input-defined mask, or all tracked frames in HOLD_STILL)
        use_for_stat = has_trk and is_active and (is_hold_still or stationary_mask[idx])
        if use_for_stat:
            cur_stat_run.append((cx, cy))
        else:
            if len(cur_stat_run) >= 4:
                stat_runs.append(cur_stat_run)
            cur_stat_run = []

        # Arbiter telemetry (when present in C6)
        ia = ev.intent_arbiter
        if isinstance(ia, dict):
            if ia.get("arbitration_decision") == "VETO_CLICK":
                veto_clicks += 1
            if bool((ia.get("active_closing") or {}).get("static_hover_remapped")):
                static_remapped += 1

        # Drag continuity
        if is_active and ev.gesture_name in ("PINCH_LATCH", "PINCH_DRAG", "PINCH_RELEASE"):
            drag_frames += 1
            if isinstance(ia, dict) and (bool(ia.get("veto_click", False)) or ia.get("arbitration_decision") != "PRESERVE_DRAG"):
                drag_interruptions += 1

        # Rising-edge PINCH_DOWN & click-offset displacement (~100 ms pre-pinch aim vs click point)
        if is_active and ev.pinch_event == PinchEvent.PINCH_DOWN:
            physical_pinch_downs += 1
            vetoed = isinstance(ia, dict) and bool(ia.get("veto_click", False))
            if ev.action_dispatched and not vetoed:
                dispatched_clicks += 1
                # Measure pre-pinch displacement from ~100 ms before PINCH_DOWN
                t_down = timestamps_s[idx]
                ref_idx = idx
                for back in range(idx - 1, max(-1, idx - 12), -1):
                    if not frames[back].get("has_tracking", False):
                        break
                    ref_idx = back
                    if (t_down - timestamps_s[back]) >= 0.10:
                        break
                if ref_idx < idx:
                    rx, ry = float(comps[ref_idx].action_event.cursor_pos[0]), float(comps[ref_idx].action_event.cursor_pos[1])
                    pinch_offsets.append(math.hypot(cx - rx, cy - ry))

                if is_non_click_task or (not is_non_click_task and task_name == "FREE_INTERACTION" and raw_speeds[idx] >= 400.0):
                    non_click_or_transit_false += 1

    if len(cur_stat_run) >= 4:
        stat_runs.append(cur_stat_run)

    # 1. Stationary Jitter RMS (px)
    stat_rms_vals: List[float] = []
    for run in stat_runs:
        arr = np.asarray(run[3:] if len(run) > 8 else run, dtype=np.float64)
        mean_pt = np.mean(arr, axis=0)
        rms = float(np.sqrt(np.mean(np.sum((arr - mean_pt) ** 2, axis=1))))
        stat_rms_vals.append(rms)
    stationary_jitter_rms = round(float(np.mean(stat_rms_vals)), 4) if stat_rms_vals else None

    # 2. Jitter Energy (mean second-difference norm ||p_t - 2*p_{t-1} + p_{t-2}||_2 over consecutive frames)
    jitter_e_vals: List[float] = []
    for k in range(2, len(tracked_active_pts)):
        i0, x0, y0 = tracked_active_pts[k - 2]
        i1, x1, y1 = tracked_active_pts[k - 1]
        i2, x2, y2 = tracked_active_pts[k]
        if i1 == i0 + 1 and i2 == i1 + 1:
            ddx = x2 - 2.0 * x1 + x0
            ddy = y2 - 2.0 * y1 + y0
            jitter_e_vals.append(math.hypot(ddx, ddy))
    jitter_energy = round(float(np.mean(jitter_e_vals)), 4) if jitter_e_vals else None

    # 3. Path Efficiency (net displacement / cumulative path length on non-trivial trajectories >= 25 px)
    path_eff: Optional[float] = None
    if len(tracked_active_pts) >= 4:
        path_len = 0.0
        for k in range(1, len(tracked_active_pts)):
            i_prev, xp, yp = tracked_active_pts[k - 1]
            i_cur, xc, yc = tracked_active_pts[k]
            if i_cur == i_prev + 1:
                path_len += math.hypot(xc - xp, yc - yp)
        if path_len >= 25.0:
            net_disp = math.hypot(
                tracked_active_pts[-1][1] - tracked_active_pts[0][1],
                tracked_active_pts[-1][2] - tracked_active_pts[0][2],
            )
            path_eff = round(min(1.0, max(0.0, net_disp / path_len)), 4)

    pinch_offset_mean = round(float(np.mean(pinch_offsets)), 4) if pinch_offsets else None

    return {
        "unit_id": unit["unit_id"],
        "session_stem": unit["session_stem"],
        "unit_type": unit["unit_type"],
        "task_name": task_name,
        "frames_in_unit": len(indices),
        "tracked_active_frames": len(tracked_active_pts),
        "stationary_jitter_rms_px": stationary_jitter_rms,
        "jitter_energy_px": jitter_energy,
        "path_efficiency": path_eff,
        "pinch_onset_displacement_px": pinch_offset_mean,
        "pinch_onset_samples": len(pinch_offsets),
        "physical_pinch_downs": physical_pinch_downs,
        "dispatched_clicks": dispatched_clicks,
        "non_click_or_transit_false_clicks": non_click_or_transit_false,
        "veto_click_count": veto_clicks,
        "static_hover_remapped_count": static_remapped,
        "drag_frames": drag_frames,
        "drag_interruptions": drag_interruptions,
    }


def _mean_or_none(vals: Sequence[Optional[float]], digits: int = 4) -> Optional[float]:
    clean = [float(v) for v in vals if v is not None and math.isfinite(float(v))]
    return round(float(np.mean(clean)), digits) if clean else None


def _median_or_none(vals: Sequence[Optional[float]], digits: int = 4) -> Optional[float]:
    clean = [float(v) for v in vals if v is not None and math.isfinite(float(v))]
    return round(float(np.median(clean)), digits) if clean else None


def _compute_session_hardware_quality(
    frames: List[Dict[str, Any]],
    timestamps_s: List[float],
) -> Dict[str, Any]:
    """Compute Gate 7 frame-drop, Capture FPS / DirectShow auto-exposure, and infer latency diagnostics."""
    n = len(frames)
    tracked = sum(1 for f in frames if f.get("has_tracking", False))
    tracking_cov_pct = round((tracked / n) * 100.0, 2) if n > 0 else 0.0

    # frame_id gap & Gate 7 drop rate
    gaps = 0
    dropped_frames = 0
    prev_fid: Optional[int] = None
    cap_ns_list: List[int] = []
    infer_ms_list: List[float] = []
    for f in frames:
        fid = f.get("frame_id")
        if fid is not None:
            ifid = int(fid)
            if prev_fid is not None and ifid > prev_fid + 1:
                gaps += 1
                dropped_frames += (ifid - prev_fid - 1)
            prev_fid = ifid
        ts = f.get("timestamps") or {}
        ce = ts.get("capture_end_ns")
        if ce and int(ce) > 0:
            cap_ns_list.append(int(ce))
        i_s = ts.get("infer_start_ns")
        i_e = ts.get("infer_end_ns")
        if i_s and i_e and int(i_e) >= int(i_s) > 0:
            infer_ms_list.append((int(i_e) - int(i_s)) / 1e6)

    total_expected = n + dropped_frames
    drop_rate_pct = round((dropped_frames / total_expected) * 100.0, 2) if total_expected > 0 else 0.0

    dur_s = max(0.0, timestamps_s[-1] - timestamps_s[0]) if len(timestamps_s) >= 2 else 0.0
    processed_fps = round((n - 1) / dur_s, 2) if (n >= 2 and dur_s > 0.0) else 0.0

    capture_fps = processed_fps
    if len(cap_ns_list) >= 2:
        cap_dur = (cap_ns_list[-1] - cap_ns_list[0]) / 1e9
        if cap_dur > 0.0:
            capture_fps = round((len(cap_ns_list) - 1) / cap_dur, 2)

    infer_ms_mean = round(float(np.mean(infer_ms_list)), 2) if infer_ms_list else None
    auto_exposure_warning = bool(
        n >= 10
        and capture_fps > 0.0
        and capture_fps < 25.0
        and (infer_ms_mean is None or infer_ms_mean < 25.0)
    )
    gate7_drop_warning = bool(drop_rate_pct > 5.0)

    return {
        "total_frames": n,
        "tracked_frames": tracked,
        "tracking_coverage_pct": tracking_cov_pct,
        "duration_s": round(dur_s, 2),
        "capture_fps": capture_fps,
        "processed_fps": processed_fps,
        "infer_ms_mean": infer_ms_mean,
        "frame_id_gaps": gaps,
        "dropped_frames": dropped_frames,
        "gate7_drop_rate_pct": drop_rate_pct,
        "auto_exposure_warning": auto_exposure_warning,
        "gate7_drop_warning": gate7_drop_warning,
    }


def replay_session_across_configs(
    session_path: Path,
    calibration_file: Optional[Path] = None,
    configs: Sequence[AblationConfigSpec] = ABLATION_CONFIGS,
) -> Dict[str, Any]:
    """Replay a single recorded .jsonl session deterministically across all ablation configs."""
    sp = Path(session_path)
    cal_path = resolve_resource_path(calibration_file) if calibration_file is not None else None
    header, frames, events, parse_stats = load_session_resilient(sp)
    timestamps_s = _extract_frame_timestamps_s(frames)
    raw_speeds, stationary_mask = _compute_input_raw_kinematics(frames, timestamps_s)
    shared_units = _build_shared_paired_units(sp.stem, frames, events, timestamps_s)
    quality = _compute_session_hardware_quality(frames, timestamps_s)

    provenance = {
        "filename": sp.name,
        "path": str(sp.resolve()),
        "bytes": sp.stat().st_size,
        "sha256": compute_file_sha256(sp),
        "recorded_preset": header.get("preset", "unknown"),
        "session_tag": header.get("session_tag") or sp.stem,
        "total_frames": len(frames),
        "tracked_frames": quality["tracked_frames"],
        "malformed_lines": parse_stats["malformed_lines"],
        "duration_s": quality["duration_s"],
        "paired_units_count": len(shared_units),
        "unit_type": shared_units[0]["unit_type"] if shared_units else "none",
    }

    session_entry: Dict[str, Any] = {
        "session_file": sp.name,
        "recorded_preset": header.get("preset", "unknown"),
        "total_frames": len(frames),
        "paired_units_count": len(shared_units),
        "configs": {},
    }
    unit_rows_by_cfg: Dict[str, List[Dict[str, Any]]] = {spec.config_id: [] for spec in configs}
    per_cfg_raw: Dict[str, Dict[str, Any]] = {}

    for spec in configs:
        cfg, cal_applied = build_ablation_app_config(spec, calibration_file=cal_path)
        t0_rep = time.perf_counter()
        summary = DeterministicReplayer(config=cfg).replay_session(sp)
        wall_ms = (time.perf_counter() - t0_rep) * 1000.0

        s_clf: List[float] = []
        s_ovh: List[float] = []
        for c in summary.comparisons:
            ia = c.action_event.intent_arbiter
            if isinstance(ia, dict) and not bool(ia.get("is_fallback", False)):
                tm = ia.get("timing_ms") or {}
                s_clf.append(float(tm.get("classifier_ms", 0.0) or 0.0))
                s_ovh.append(float(tm.get("arbiter_overhead_ms", 0.0) or 0.0))

        os_ev = summary.os_event_counts
        md = int(os_ev.get("mouse_down", 0))
        mu = int(os_ev.get("mouse_up", 0))
        rel = int(os_ev.get("release_all", 0))
        unauth = int(summary.unauthorized_mouse_down)
        held = list(summary.held_buttons_at_end)

        sess_unit_rows: List[Dict[str, Any]] = []
        for unit in shared_units:
            u_row = _compute_unit_metrics(
                unit=unit,
                summary=summary,
                frames=frames,
                timestamps_s=timestamps_s,
                raw_speeds=raw_speeds,
                stationary_mask=stationary_mask,
            )
            u_row["config_id"] = spec.config_id
            u_row["preset"] = spec.preset
            u_row["intent_mode"] = spec.intent_mode
            sess_unit_rows.append(u_row)
            unit_rows_by_cfg[spec.config_id].append(u_row)

        per_cfg_raw[spec.config_id] = {
            "cal_applied": cal_applied,
            "wall_ms": wall_ms,
            "frames": summary.total_frames,
            "clf_ms": s_clf,
            "ovh_ms": s_ovh,
            "os_down": md,
            "os_up": mu,
            "os_rel": rel,
            "os_unauth": unauth,
            "os_held_count": len(held),
        }

        session_entry["configs"][spec.config_id] = {
            "preset": spec.preset,
            "intent_mode": spec.intent_mode,
            "calibration_applied": cal_applied,
            "replay_wall_ms": round(wall_ms, 2),
            "replay_ms_per_frame": round(wall_ms / max(1, summary.total_frames), 4),
            "stationary_jitter_rms_px_mean": _mean_or_none([r["stationary_jitter_rms_px"] for r in sess_unit_rows]),
            "jitter_energy_px_mean": _mean_or_none([r["jitter_energy_px"] for r in sess_unit_rows]),
            "path_efficiency_mean": _mean_or_none([r["path_efficiency"] for r in sess_unit_rows]),
            "pinch_onset_displacement_px_mean": _mean_or_none([r["pinch_onset_displacement_px"] for r in sess_unit_rows]),
            "dispatched_clicks": sum(r["dispatched_clicks"] for r in sess_unit_rows),
            "physical_pinch_downs": sum(r["physical_pinch_downs"] for r in sess_unit_rows),
            "non_click_or_transit_false_clicks": sum(r["non_click_or_transit_false_clicks"] for r in sess_unit_rows),
            "veto_click_count": sum(r["veto_click_count"] for r in sess_unit_rows),
            "static_hover_remapped_count": sum(r["static_hover_remapped_count"] for r in sess_unit_rows),
            "drag_frames": sum(r["drag_frames"] for r in sess_unit_rows),
            "drag_interruptions": sum(r["drag_interruptions"] for r in sess_unit_rows),
            "os_button_audit": {
                "mouse_down": md,
                "mouse_up": mu,
                "release_all": rel,
                "held_buttons_at_end": held,
                "unauthorized_mouse_down": unauth,
                "zero_stuck_and_unauth": (len(held) == 0 and unauth == 0),
                "exact_down_eq_up": (md == mu),
            },
        }

    return {
        "provenance": provenance,
        "quality": quality,
        "session_entry": session_entry,
        "unit_rows_by_cfg": unit_rows_by_cfg,
        "per_cfg_raw": per_cfg_raw,
    }


def run_m8_ablation(
    session_paths: Sequence[Path],
    calibration_file: Optional[Path] = None,
    seed: int = 42,
    n_resamples: int = 10000,
    configs: Sequence[AblationConfigSpec] = ABLATION_CONFIGS,
) -> Dict[str, Any]:
    """Execute deterministic 6-configuration offline open-loop replay ablation with full statistics."""
    t_start = time.perf_counter()
    resolved_sessions = [Path(p) for p in session_paths]
    if not resolved_sessions:
        raise ValueError("At least one .jsonl session file must be provided for M8 ablation.")
    for sp in resolved_sessions:
        if not sp.is_file():
            raise FileNotFoundError(f"Ablation input session not found: {sp}")

    cal_path = resolve_resource_path(calibration_file) if calibration_file is not None else None
    cal_sha = compute_file_sha256(cal_path) if (cal_path is not None and cal_path.is_file()) else None

    c3_path = resolve_resource_path(DEFAULT_SHADOW_MODEL_PATH)
    c3_sha = compute_file_sha256(c3_path) if c3_path.is_file() else ""

    session_provenance: List[Dict[str, Any]] = []
    # unit_rows_by_cfg[config_id] = list of unit dicts in canonical shared unit order
    unit_rows_by_cfg: Dict[str, List[Dict[str, Any]]] = {spec.config_id: [] for spec in configs}
    per_session_results: List[Dict[str, Any]] = []

    # Accumulators per config across all sessions
    agg_os_down: Dict[str, int] = {spec.config_id: 0 for spec in configs}
    agg_os_up: Dict[str, int] = {spec.config_id: 0 for spec in configs}
    agg_os_rel: Dict[str, int] = {spec.config_id: 0 for spec in configs}
    agg_os_unauth: Dict[str, int] = {spec.config_id: 0 for spec in configs}
    agg_os_held_any: Dict[str, int] = {spec.config_id: 0 for spec in configs}
    agg_wall_ms: Dict[str, float] = {spec.config_id: 0.0 for spec in configs}
    agg_frames: Dict[str, int] = {spec.config_id: 0 for spec in configs}
    agg_clf_ms: Dict[str, List[float]] = {spec.config_id: [] for spec in configs}
    agg_ovh_ms: Dict[str, List[float]] = {spec.config_id: [] for spec in configs}
    agg_cal_applied: Dict[str, bool] = {spec.config_id: False for spec in configs}

    for sp in resolved_sessions:
        s_res = replay_session_across_configs(sp, calibration_file=cal_path, configs=configs)
        session_provenance.append(s_res["provenance"])
        per_session_results.append(s_res["session_entry"])
        for spec in configs:
            cid = spec.config_id
            raw = s_res["per_cfg_raw"][cid]
            if raw["cal_applied"]:
                agg_cal_applied[cid] = True
            agg_wall_ms[cid] += raw["wall_ms"]
            agg_frames[cid] += raw["frames"]
            agg_clf_ms[cid].extend(raw["clf_ms"])
            agg_ovh_ms[cid].extend(raw["ovh_ms"])
            agg_os_down[cid] += raw["os_down"]
            agg_os_up[cid] += raw["os_up"]
            agg_os_rel[cid] += raw["os_rel"]
            agg_os_unauth[cid] += raw["os_unauth"]
            agg_os_held_any[cid] += raw["os_held_count"]
            unit_rows_by_cfg[cid].extend(s_res["unit_rows_by_cfg"][cid])

    # Build aggregate per-config summary across all sessions & paired units
    config_summaries: Dict[str, Dict[str, Any]] = {}
    c4_total_clicks = sum(r["dispatched_clicks"] for r in unit_rows_by_cfg.get("C4", []))
    for spec in configs:
        cid = spec.config_id
        urows = unit_rows_by_cfg[cid]
        total_phys_pd = sum(r["physical_pinch_downs"] for r in urows)
        total_disp_clicks = sum(r["dispatched_clicks"] for r in urows)
        click_ret_pct = round((total_disp_clicks / total_phys_pd) * 100.0, 2) if total_phys_pd > 0 else 100.0
        clicks_vs_c4_pct = round((total_disp_clicks / c4_total_clicks) * 100.0, 2) if c4_total_clicks > 0 else 100.0

        clf_arr = np.asarray(agg_clf_ms[cid], dtype=np.float64) if agg_clf_ms[cid] else None
        ovh_arr = np.asarray(agg_ovh_ms[cid], dtype=np.float64) if agg_ovh_ms[cid] else None

        config_summaries[cid] = {
            "config_id": cid,
            "short_name": spec.short_name,
            "description": spec.description,
            "preset": spec.preset,
            "intent_mode": spec.intent_mode,
            "calibration_applied": agg_cal_applied[cid],
            "total_units": len(urows),
            "total_frames": agg_frames[cid],
            "stationary_jitter_rms_px_mean": _mean_or_none([r["stationary_jitter_rms_px"] for r in urows]),
            "stationary_jitter_rms_px_median": _median_or_none([r["stationary_jitter_rms_px"] for r in urows]),
            "jitter_energy_px_mean": _mean_or_none([r["jitter_energy_px"] for r in urows]),
            "jitter_energy_px_median": _median_or_none([r["jitter_energy_px"] for r in urows]),
            "path_efficiency_mean": _mean_or_none([r["path_efficiency"] for r in urows]),
            "path_efficiency_median": _median_or_none([r["path_efficiency"] for r in urows]),
            "pinch_onset_displacement_px_mean": _mean_or_none([r["pinch_onset_displacement_px"] for r in urows]),
            "pinch_onset_displacement_px_median": _median_or_none([r["pinch_onset_displacement_px"] for r in urows]),
            "physical_pinch_downs": total_phys_pd,
            "dispatched_clicks": total_disp_clicks,
            "click_retention_pct": click_ret_pct,
            "clicks_vs_c4_pct": clicks_vs_c4_pct,
            "drag_frames": sum(r["drag_frames"] for r in urows),
            "drag_interruptions": sum(r["drag_interruptions"] for r in urows),
            "non_click_or_transit_false_clicks": sum(r["non_click_or_transit_false_clicks"] for r in urows),
            "veto_click_count": sum(r["veto_click_count"] for r in urows),
            "static_hover_remapped_count": sum(r["static_hover_remapped_count"] for r in urows),
            "os_button_balance": {
                "mouse_down": agg_os_down[cid],
                "mouse_up": agg_os_up[cid],
                "release_all": agg_os_rel[cid],
                "held_buttons_total": agg_os_held_any[cid],
                "unauthorized_mouse_down": agg_os_unauth[cid],
                "zero_stuck_and_unauth": (agg_os_held_any[cid] == 0 and agg_os_unauth[cid] == 0),
                "exact_down_eq_up": (agg_os_down[cid] == agg_os_up[cid]),
            },
            "latency": {
                "replay_wall_ms_per_frame": round(agg_wall_ms[cid] / max(1, agg_frames[cid]), 4),
                "classifier_ms_mean": round(float(np.mean(clf_arr)), 4) if clf_arr is not None else None,
                "classifier_ms_p95": round(float(np.percentile(clf_arr, 95)), 4) if clf_arr is not None else None,
                "arbiter_overhead_ms_mean": round(float(np.mean(ovh_arr)), 4) if ovh_arr is not None else None,
                "arbiter_overhead_ms_p95": round(float(np.percentile(ovh_arr, 95)), 4) if ovh_arr is not None else None,
            },
        }

    # Non-parametric statistical families (Adjacent Ladder + Anchor Comparisons)
    cfg_ids_present = set(unit_rows_by_cfg.keys())
    adj_pairs = [(a, b) for a, b in ADJACENT_LADDER_PAIRS if a in cfg_ids_present and b in cfg_ids_present]
    anc_pairs = [(a, b) for a, b in ANCHOR_COMPARISON_PAIRS if a in cfg_ids_present and b in cfg_ids_present]

    stats_adjacent: Dict[str, List[Dict[str, Any]]] = {}
    stats_anchor: Dict[str, List[Dict[str, Any]]] = {}
    for m_idx, (metric_key, _, _) in enumerate(STATISTICAL_METRICS):
        adj_inputs = [
            (
                a,
                b,
                [r[metric_key] for r in unit_rows_by_cfg[a]],
                [r[metric_key] for r in unit_rows_by_cfg[b]],
            )
            for a, b in adj_pairs
        ]
        stats_adjacent[metric_key] = evaluate_paired_comparison_family(
            family_name="adjacent_ladder",
            metric_name=metric_key,
            comparisons=adj_inputs,
            n_resamples=n_resamples,
            confidence=0.95,
            seed=int(seed) + m_idx * 101,
        )

        anc_inputs = [
            (
                a,
                b,
                [r[metric_key] for r in unit_rows_by_cfg[a]],
                [r[metric_key] for r in unit_rows_by_cfg[b]],
            )
            for a, b in anc_pairs
        ]
        stats_anchor[metric_key] = evaluate_paired_comparison_family(
            family_name="anchor_comparisons",
            metric_name=metric_key,
            comparisons=anc_inputs,
            n_resamples=n_resamples,
            confidence=0.95,
            seed=int(seed) + 5000 + m_idx * 101,
        )

    all_unit_rows: List[Dict[str, Any]] = []
    for spec in configs:
        all_unit_rows.extend(unit_rows_by_cfg[spec.config_id])

    return {
        "schema_version": "1.0",
        "evidence_type": EVIDENCE_TYPE_OPEN_LOOP,
        "evidence_disclaimer": EVIDENCE_DISCLAIMER,
        "generated_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC"),
        "duration_s": round(time.perf_counter() - t_start, 2),
        "rng_seed": int(seed),
        "bootstrap_resamples": int(n_resamples),
        "provenance": {
            "sessions": session_provenance,
            "calibration_file": str(cal_path) if cal_path is not None else None,
            "calibration_sha256": cal_sha,
            "candidate3_model_path": str(c3_path),
            "candidate3_sha256": c3_sha,
            "candidate3_sha256_verified": (c3_sha == ACCEPTED_CANDIDATE3_SHA256),
        },
        "config_order": [s.config_id for s in configs],
        "config_summaries": config_summaries,
        "per_session_results": per_session_results,
        "statistics": {
            "adjacent_ladder": stats_adjacent,
            "anchor_comparisons": stats_anchor,
        },
        "unit_observations": all_unit_rows,
    }


def _fmt_num(val: Optional[float], digits: int = 2, signed: bool = False) -> str:
    if val is None:
        return "N/A"
    fmt = f"{{:{'+' if signed else ''}.{digits}f}}"
    return fmt.format(float(val))


_LATEX_CHAR_MAP: Dict[str, str] = {
    "\\": r"\textbackslash{}",
    "&": r"\&",
    "%": r"\%",
    "$": r"\$",
    "#": r"\#",
    "_": r"\_",
    "{": r"\{",
    "}": r"\}",
    "~": r"\textasciitilde{}",
    "^": r"\textasciicircum{}",
    "<": r"\textless{}",
    ">": r"\textgreater{}",
}


def _latex_escape(text: Any) -> str:
    """Escape LaTeX special characters in a single pass for publication-safe IEEE/booktabs tables."""
    return "".join(_LATEX_CHAR_MAP.get(ch, ch) for ch in str(text))


def render_ablation_markdown(report: Dict[str, Any]) -> str:
    """Render complete GitHub-flavored Markdown report for the 6-configuration ablation ladder."""
    lines: List[str] = []
    lines.append("# AirControl AI — Milestone 8: 6-Configuration Ablation Ladder Report")
    lines.append("")
    lines.append(f"**Generated:** {report['generated_at_utc']} | **Seed:** `{report['rng_seed']}` (`{report['bootstrap_resamples']:,}` bootstrap resamples)  ")
    lines.append(f"**Evidence Type:** `{report['evidence_type']}`")
    lines.append("")
    lines.append(f"> [!NOTE]\n> {report['evidence_disclaimer']}")
    lines.append("")

    # 1. Input Provenance
    prov = report["provenance"]
    lines.append("## 1. Immutable Input Provenance")
    lines.append("")
    lines.append(f"- **Frozen Candidate 3 SHA-256:** `{prov['candidate3_sha256']}` (`{'VERIFIED' if prov['candidate3_sha256_verified'] else 'MISMATCH'}`)")
    if prov["calibration_file"]:
        lines.append(f"- **Calibration File:** `{Path(prov['calibration_file']).name}` (SHA-256 `{prov['calibration_sha256']}`)")
    else:
        lines.append("- **Calibration File:** None (default uncalibrated mapping)")
    lines.append("")
    lines.append("| Session File | Recorded Preset | Frames (Tracked) | Duration | Paired Units | SHA-256 (Prefix) |")
    lines.append("| :--- | :---: | :---: | :---: | :---: | :---: |")
    for s in prov["sessions"]:
        lines.append(
            f"| `{s['filename']}` | `{s['recorded_preset']}` | `{s['total_frames']:,}` (`{s['tracked_frames']:,}`) | `{s['duration_s']:.1f} s` | `{s['paired_units_count']}` ({s['unit_type']}) | `{s['sha256'][:12]}...` |"
        )
    lines.append("")

    # 2. 6-Config Summary Ladder
    lines.append("## 2. 6-Configuration Ablation Ladder Summary (`C1`–`C6`)")
    lines.append("")
    lines.append(
        "| Cfg | Preset / Mode | Stat. Jitter RMS (px) | Jitter Energy (px/fr^2) | Path Eff. | Click Offset (px) | Clicks (Ret. %) | Drag Int. | Non-Click/Transit False | VETO / Remap | OS Stuck / Unauth | Clf / Ovh (ms) |"
    )
    lines.append(
        "| :---: | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |"
    )
    for cid in report["config_order"]:
        cs = report["config_summaries"][cid]
        osb = cs["os_button_balance"]
        lat = cs["latency"]
        clf_str = (
            f"{lat['classifier_ms_mean']:.4f} / {lat['arbiter_overhead_ms_mean']:.4f}"
            if lat["classifier_ms_mean"] is not None
            else f"— ({lat['replay_wall_ms_per_frame']:.3f} wall)"
        )
        lines.append(
            f"| **{cid}** | `{cs['preset']}` / `{cs['intent_mode']}` | "
            f"`{_fmt_num(cs['stationary_jitter_rms_px_mean'], 2)}` | "
            f"`{_fmt_num(cs['jitter_energy_px_mean'], 2)}` | "
            f"`{_fmt_num(cs['path_efficiency_mean'], 3)}` | "
            f"`{_fmt_num(cs['pinch_onset_displacement_px_mean'], 2)}` | "
            f"`{cs['dispatched_clicks']}` (`{cs['click_retention_pct']:.1f}%`) | "
            f"`{cs['drag_interruptions']}` | "
            f"`{cs['non_click_or_transit_false_clicks']}` | "
            f"`{cs['veto_click_count']}` / `{cs['static_hover_remapped_count']}` | "
            f"`{osb['held_buttons_total']}` / `{osb['unauthorized_mouse_down']}` | "
            f"`{clf_str}` |"
        )
    lines.append("")

    # 3. Statistical Comparisons
    for fam_title, fam_key in (
        ("3. Adjacent Ladder Paired Statistics (Wilcoxon + Holm-Bonferroni)", "adjacent_ladder"),
        ("4. Anchor Paired Comparisons (C1->C4, C1->C6, C4->C6)", "anchor_comparisons"),
    ):
        lines.append(f"## {fam_title}")
        lines.append("")
        lines.append(
            "| Metric | Pair | N | Mean Delta (95% Bootstrap CI) | Median Delta | p (Raw) | p (Holm) | Rank-Biserial r | Cliff's delta | Status |"
        )
        lines.append("| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |")
        fam_dict = report["statistics"][fam_key]
        for metric_key, metric_label, _ in STATISTICAL_METRICS:
            for r in fam_dict.get(metric_key, []):
                ci_str = (
                    f"{_fmt_num(r['mean_delta'], 3, True)} [{_fmt_num(r['mean_ci_lower'], 3, True)}, {_fmt_num(r['mean_ci_upper'], 3, True)}]"
                    if r["mean_delta"] is not None
                    else "N/A"
                )
                sig_flag = "**SIG**" if r["significant_holm_0_05"] else r["status"]
                lines.append(
                    f"| {metric_label} | `{r['comparison']}` | `{r['n_paired']}` | `{ci_str}` | "
                    f"`{_fmt_num(r['median_delta'], 3, True)}` | `{r['p_value_raw']:.4f}` | `{r['p_value_holm']:.4f}` | "
                    f"`{r['rank_biserial_r']:+.3f}` ({r['rank_biserial_magnitude']}) | "
                    f"`{r['cliffs_delta']:+.3f}` ({r['cliffs_magnitude']}) | {sig_flag} |"
                )
        lines.append("")

    return "\n".join(lines).rstrip() + "\n"


def render_ablation_latex(report: Dict[str, Any]) -> str:
    """Render publication-ready IEEE booktabs LaTeX tables with strict escaping."""
    lines: List[str] = []
    lines.append("% Auto-generated by AirControl AI Milestone 8 Ablation Engine")
    lines.append(f"% Evidence Type: {report['evidence_type']} | Seed: {report['rng_seed']}")
    lines.append("% Requires: \\usepackage{booktabs}")
    lines.append("\\begin{table*}[t]")
    lines.append("\\centering")
    lines.append(
        "\\caption{Offline Open-Loop 6-Configuration Ablation Ladder (C1--C6) Across Recorded Physical Sessions.}"
    )
    lines.append("\\label{tab:m8_ablation_ladder}")
    lines.append("\\begin{tabular}{llrrrrrrr}")
    lines.append("\\toprule")
    lines.append(
        "Cfg & Configuration & Jitter RMS (px) $\\downarrow$ & Jitter Energy $\\downarrow$ & Path Eff. $\\uparrow$ & Click Offset (px) $\\downarrow$ & Clicks & False Clicks $\\downarrow$ & VETO / Remap \\\\"
    )
    lines.append("\\midrule")
    for cid in report["config_order"]:
        cs = report["config_summaries"][cid]
        lines.append(
            f"{_latex_escape(cid)} & {_latex_escape(cs['short_name'])} & "
            f"{_latex_escape(_fmt_num(cs['stationary_jitter_rms_px_mean'], 2))} & "
            f"{_latex_escape(_fmt_num(cs['jitter_energy_px_mean'], 2))} & "
            f"{_latex_escape(_fmt_num(cs['path_efficiency_mean'], 3))} & "
            f"{_latex_escape(_fmt_num(cs['pinch_onset_displacement_px_mean'], 2))} & "
            f"{cs['dispatched_clicks']} & "
            f"{cs['non_click_or_transit_false_clicks']} & "
            f"{cs['veto_click_count']} / {cs['static_hover_remapped_count']} \\\\"
        )
    lines.append("\\bottomrule")
    lines.append("\\end{tabular}")
    lines.append("\\end{table*}")
    lines.append("")

    # Table 2: Anchor Paired Wilcoxon + Holm-Bonferroni Summary
    lines.append("\\begin{table*}[t]")
    lines.append("\\centering")
    lines.append(
        "\\caption{Paired Anchor Comparisons (Wilcoxon Signed-Rank, Holm-Bonferroni Adjusted, Seeded 95\\% Bootstrap CIs).}"
    )
    lines.append("\\label{tab:m8_ablation_anchor_stats}")
    lines.append("\\begin{tabular}{llrrrrr}")
    lines.append("\\toprule")
    lines.append("Metric & Comparison & $N$ & Mean $\\Delta$ (95\\% CI) & $p_{\\text{Holm}}$ & $r_{\\text{rb}}$ & Cliff's $\\delta$ \\\\")
    lines.append("\\midrule")
    anchor = report["statistics"]["anchor_comparisons"]
    for metric_key, metric_label, _ in STATISTICAL_METRICS:
        for r in anchor.get(metric_key, []):
            ci_str = (
                f"{_fmt_num(r['mean_delta'], 2, True)} [{_fmt_num(r['mean_ci_lower'], 2, True)}, {_fmt_num(r['mean_ci_upper'], 2, True)}]"
                if r["mean_delta"] is not None
                else "N/A"
            )
            lines.append(
                f"{_latex_escape(metric_label)} & {_latex_escape(r['config_a'])} $\\rightarrow$ {_latex_escape(r['config_b'])} & "
                f"{r['n_paired']} & {_latex_escape(ci_str)} & "
                f"{r['p_value_holm']:.4f} & {r['rank_biserial_r']:+.3f} & {r['cliffs_delta']:+.3f} \\\\"
            )
    lines.append("\\bottomrule")
    lines.append("\\end{tabular}")
    lines.append("\\end{table*}")
    return "\n".join(lines) + "\n"


def _he(val: Any) -> str:
    return html.escape(str(val), quote=True)


def render_ablation_html(report: Dict[str, Any]) -> str:
    """Render self-contained offline HTML5 report with zero external URLs and @media print CSS."""
    prov = report["provenance"]

    sess_rows = "".join(
        f"<tr><td><code>{_he(s['filename'])}</code></td><td><code>{_he(s['recorded_preset'])}</code></td>"
        f"<td>{s['total_frames']:,} ({s['tracked_frames']:,})</td><td>{s['duration_s']:.1f} s</td>"
        f"<td>{s['paired_units_count']} ({_he(s['unit_type'])})</td><td><code>{_he(s['sha256'][:16])}...</code></td></tr>"
        for s in prov["sessions"]
    )

    cfg_rows = []
    for cid in report["config_order"]:
        cs = report["config_summaries"][cid]
        osb = cs["os_button_balance"]
        lat = cs["latency"]
        os_badge = (
            '<span class="badge badge-pass">0 stuck / 0 unauth</span>'
            if osb["zero_stuck_and_unauth"]
            else f'<span class="badge badge-warn">{osb["held_buttons_total"]} stuck / {osb["unauthorized_mouse_down"]} unauth</span>'
        )
        clf_str = (
            f"{lat['classifier_ms_mean']:.4f} / {lat['arbiter_overhead_ms_mean']:.4f} ms"
            if lat["classifier_ms_mean"] is not None
            else f"{lat['replay_wall_ms_per_frame']:.3f} ms/fr"
        )
        cfg_rows.append(
            f"<tr><td><strong>{_he(cid)}</strong></td><td>{_he(cs['short_name'])}<br><small><code>{_he(cs['preset'])}/{_he(cs['intent_mode'])}</code></small></td>"
            f"<td>{_he(_fmt_num(cs['stationary_jitter_rms_px_mean'], 2))}</td>"
            f"<td>{_he(_fmt_num(cs['jitter_energy_px_mean'], 2))}</td>"
            f"<td>{_he(_fmt_num(cs['path_efficiency_mean'], 3))}</td>"
            f"<td>{_he(_fmt_num(cs['pinch_onset_displacement_px_mean'], 2))}</td>"
            f"<td>{cs['dispatched_clicks']} ({cs['click_retention_pct']:.1f}%)</td>"
            f"<td>{cs['drag_interruptions']}</td>"
            f"<td>{cs['non_click_or_transit_false_clicks']}</td>"
            f"<td>{cs['veto_click_count']} / {cs['static_hover_remapped_count']}</td>"
            f"<td>{os_badge}</td><td><code>{_he(clf_str)}</code></td></tr>"
        )

    def _stat_rows(fam_key: str) -> str:
        out = []
        fam = report["statistics"][fam_key]
        for metric_key, metric_label, _ in STATISTICAL_METRICS:
            for r in fam.get(metric_key, []):
                ci = (
                    f"{_fmt_num(r['mean_delta'], 3, True)} [{_fmt_num(r['mean_ci_lower'], 3, True)}, {_fmt_num(r['mean_ci_upper'], 3, True)}]"
                    if r["mean_delta"] is not None
                    else "N/A"
                )
                badge = (
                    '<span class="badge badge-pass">SIG (p&lt;0.05)</span>'
                    if r["significant_holm_0_05"]
                    else f'<span class="badge badge-info">{_he(r["status"])}</span>'
                )
                out.append(
                    f"<tr><td>{_he(metric_label)}</td><td><code>{_he(r['comparison'])}</code></td><td>{r['n_paired']}</td>"
                    f"<td><code>{_he(ci)}</code></td><td>{r['p_value_raw']:.4f}</td><td><strong>{r['p_value_holm']:.4f}</strong></td>"
                    f"<td>{r['rank_biserial_r']:+.3f} ({_he(r['rank_biserial_magnitude'])})</td>"
                    f"<td>{r['cliffs_delta']:+.3f} ({_he(r['cliffs_magnitude'])})</td><td>{badge}</td></tr>"
                )
        return "".join(out)

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>AirControl AI — Milestone 8 6-Configuration Ablation Report</title>
  <style>
    :root {{ --bg:#0f1117; --card:#171a23; --border:#2a2f3d; --text:#e6e9f2; --muted:#9aa3b8; --accent:#60a5fa; }}
    * {{ box-sizing:border-box; }}
    body {{ margin:0; padding:24px; background:var(--bg); color:var(--text); font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif; line-height:1.45; }}
    .container {{ max-width:1240px; margin:0 auto; }}
    header {{ border-bottom:1px solid var(--border); padding-bottom:12px; margin-bottom:18px; }}
    h1 {{ margin:0 0 6px 0; font-size:22px; color:#fff; }}
    h2 {{ margin:0 0 10px 0; font-size:16px; color:var(--accent); }}
    .meta {{ color:var(--muted); font-size:13px; margin:0; }}
    .disclaimer {{ background:#172542; color:#bfdbfe; border:1px solid #3b82f6; border-radius:6px; padding:10px 12px; margin:14px 0; font-size:13px; }}
    .card {{ background:var(--card); border:1px solid var(--border); border-radius:8px; padding:16px; margin-bottom:16px; break-inside:avoid; overflow-x:auto; }}
    table {{ width:100%; border-collapse:collapse; font-size:12.5px; }}
    th, td {{ border:1px solid var(--border); padding:6px 8px; text-align:left; vertical-align:top; }}
    thead th {{ background:#1e2330; color:#dbe4ff; font-weight:600; }}
    code {{ font-family:Consolas,"Courier New",monospace; font-size:11.5px; background:rgba(255,255,255,0.06); padding:1px 4px; border-radius:3px; }}
    .badge {{ display:inline-block; padding:2px 7px; border-radius:999px; font-size:11px; font-weight:700; }}
    .badge-pass {{ background:#113421; color:#6ee7b7; border:1px solid #10b981; }}
    .badge-warn {{ background:#3d2807; color:#fcd34d; border:1px solid #f59e0b; }}
    .badge-info {{ background:#172542; color:#93c5fd; border:1px solid #3b82f6; }}
    @media print {{
      body {{ background:#fff; color:#111827; padding:0; font-size:10pt; }}
      h1, h2 {{ color:#111827; }}
      .card {{ background:#fff; border:1px solid #d1d5db; page-break-inside:avoid; }}
      th, td {{ border-color:#d1d5db; }}
      thead th {{ background:#f3f4f6; color:#111827; }}
      .disclaimer {{ background:#eff6ff; color:#1e40af; }}
      .badge-pass {{ background:#dcfce7; color:#166534; }}
      .badge-warn {{ background:#fef3c7; color:#92400e; }}
      .badge-info {{ background:#dbeafe; color:#1e40af; }}
    }}
  </style>
</head>
<body>
  <div class="container">
    <header>
      <h1>AirControl AI — Milestone 8: 6-Configuration Ablation Ladder Report</h1>
      <p class="meta">Generated: {_he(report['generated_at_utc'])} &nbsp;|&nbsp; Seed: <code>{report['rng_seed']}</code> ({report['bootstrap_resamples']:,} resamples) &nbsp;|&nbsp; Evidence: <code>{_he(report['evidence_type'])}</code></p>
    </header>
    <div class="disclaimer"><strong>Methodology Transparency:</strong> {_he(report['evidence_disclaimer'])}</div>
    <section class="card">
      <h2>1. Immutable Input Provenance</h2>
      <p class="meta">Candidate 3 SHA-256: <code>{_he(prov['candidate3_sha256'])}</code> &nbsp;|&nbsp; Calibration: <code>{_he(Path(prov['calibration_file']).name if prov['calibration_file'] else 'None')}</code></p>
      <table>
        <thead><tr><th>Session File</th><th>Recorded Preset</th><th>Frames (Tracked)</th><th>Duration</th><th>Paired Units</th><th>SHA-256</th></tr></thead>
        <tbody>{sess_rows}</tbody>
      </table>
    </section>
    <section class="card">
      <h2>2. 6-Configuration Ablation Ladder Summary (C1&ndash;C6)</h2>
      <table>
        <thead>
          <tr><th>Cfg</th><th>Configuration</th><th>Jitter RMS (px)</th><th>Jitter Energy</th><th>Path Eff.</th><th>Click Offset (px)</th><th>Clicks (Ret.)</th><th>Drag Int.</th><th>False Clicks</th><th>VETO/Remap</th><th>OS Safety</th><th>Latency</th></tr>
        </thead>
        <tbody>{''.join(cfg_rows)}</tbody>
      </table>
    </section>
    <section class="card">
      <h2>3. Adjacent Ladder Paired Statistics (Wilcoxon + Holm-Bonferroni)</h2>
      <table>
        <thead><tr><th>Metric</th><th>Pair</th><th>N</th><th>Mean Delta (95% CI)</th><th>p (Raw)</th><th>p (Holm)</th><th>Rank-Biserial r</th><th>Cliff's delta</th><th>Status</th></tr></thead>
        <tbody>{_stat_rows('adjacent_ladder')}</tbody>
      </table>
    </section>
    <section class="card">
      <h2>4. Anchor Paired Comparisons (C1&rarr;C4, C1&rarr;C6, C4&rarr;C6)</h2>
      <table>
        <thead><tr><th>Metric</th><th>Pair</th><th>N</th><th>Mean Delta (95% CI)</th><th>p (Raw)</th><th>p (Holm)</th><th>Rank-Biserial r</th><th>Cliff's delta</th><th>Status</th></tr></thead>
        <tbody>{_stat_rows('anchor_comparisons')}</tbody>
      </table>
    </section>
  </div>
</body>
</html>
"""


def _write_csv(path: Path, fieldnames: Sequence[str], rows: Sequence[Dict[str, Any]]) -> None:
    with path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        for r in rows:
            writer.writerow(r)


def run_and_export_m8_ablation(
    session_paths: Sequence[Path],
    output_dir: Path,
    tag: str = "baseline",
    calibration_file: Optional[Path] = None,
    seed: int = 42,
    n_resamples: int = 10000,
    configs: Sequence[AblationConfigSpec] = ABLATION_CONFIGS,
) -> AblationExportResult:
    """Run the 6-config ablation ladder and write JSON, tidy CSVs, Markdown, LaTeX, and offline HTML."""
    clean_tag = "".join(ch if (ch.isalnum() or ch in ("-", "_")) else "_" for ch in tag).strip("_") or "baseline"
    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    report = run_m8_ablation(
        session_paths=session_paths,
        calibration_file=calibration_file,
        seed=seed,
        n_resamples=n_resamples,
        configs=configs,
    )

    stem = f"m8_ablation_{clean_tag}"
    json_path = out_dir / f"{stem}.json"
    summary_csv_path = out_dir / f"{stem}_summary.csv"
    units_csv_path = out_dir / f"{stem}_units.csv"
    stats_csv_path = out_dir / f"{stem}_stats.csv"
    md_path = out_dir / f"{stem}.md"
    tex_path = out_dir / f"{stem}.tex"
    html_path = out_dir / f"{stem}.html"

    # 1. Machine-readable JSON
    json_path.write_text(json.dumps(report, indent=2), encoding="utf-8")

    # 2. Tidy CSV files (summary, per-unit paired observations, statistical tests)
    summary_rows = []
    for cid in report["config_order"]:
        cs = report["config_summaries"][cid]
        summary_rows.append({
            "config_id": cid,
            "short_name": cs["short_name"],
            "preset": cs["preset"],
            "intent_mode": cs["intent_mode"],
            "calibration_applied": cs["calibration_applied"],
            "total_units": cs["total_units"],
            "total_frames": cs["total_frames"],
            "stationary_jitter_rms_px_mean": cs["stationary_jitter_rms_px_mean"],
            "stationary_jitter_rms_px_median": cs["stationary_jitter_rms_px_median"],
            "jitter_energy_px_mean": cs["jitter_energy_px_mean"],
            "path_efficiency_mean": cs["path_efficiency_mean"],
            "pinch_onset_displacement_px_mean": cs["pinch_onset_displacement_px_mean"],
            "physical_pinch_downs": cs["physical_pinch_downs"],
            "dispatched_clicks": cs["dispatched_clicks"],
            "click_retention_pct": cs["click_retention_pct"],
            "drag_frames": cs["drag_frames"],
            "drag_interruptions": cs["drag_interruptions"],
            "non_click_or_transit_false_clicks": cs["non_click_or_transit_false_clicks"],
            "veto_click_count": cs["veto_click_count"],
            "static_hover_remapped_count": cs["static_hover_remapped_count"],
            "os_mouse_down": cs["os_button_balance"]["mouse_down"],
            "os_mouse_up": cs["os_button_balance"]["mouse_up"],
            "os_release_all": cs["os_button_balance"]["release_all"],
            "os_held_buttons": cs["os_button_balance"]["held_buttons_total"],
            "os_unauthorized_mouse_down": cs["os_button_balance"]["unauthorized_mouse_down"],
            "replay_wall_ms_per_frame": cs["latency"]["replay_wall_ms_per_frame"],
            "classifier_ms_mean": cs["latency"]["classifier_ms_mean"],
            "arbiter_overhead_ms_mean": cs["latency"]["arbiter_overhead_ms_mean"],
        })
    _write_csv(summary_csv_path, list(summary_rows[0].keys()) if summary_rows else ["config_id"], summary_rows)

    unit_fields = [
        "unit_id", "session_stem", "unit_type", "task_name", "config_id", "preset", "intent_mode",
        "frames_in_unit", "tracked_active_frames", "stationary_jitter_rms_px", "jitter_energy_px",
        "path_efficiency", "pinch_onset_displacement_px", "pinch_onset_samples",
        "physical_pinch_downs", "dispatched_clicks", "non_click_or_transit_false_clicks",
        "veto_click_count", "static_hover_remapped_count", "drag_frames", "drag_interruptions",
    ]
    _write_csv(units_csv_path, unit_fields, report["unit_observations"])

    stat_rows: List[Dict[str, Any]] = []
    for fam_key in ("adjacent_ladder", "anchor_comparisons"):
        for metric_key, _, _ in STATISTICAL_METRICS:
            stat_rows.extend(report["statistics"][fam_key].get(metric_key, []))
    stat_fields = [
        "family", "metric", "config_a", "config_b", "comparison", "n_paired", "n_nonzero",
        "status", "wilcoxon_method", "statistic_w", "p_value_raw", "p_value_holm",
        "significant_holm_0_05", "mean_delta", "mean_ci_lower", "mean_ci_upper",
        "median_delta", "median_ci_lower", "median_ci_upper",
        "rank_biserial_r", "rank_biserial_magnitude", "cliffs_delta", "cliffs_magnitude",
    ]
    _write_csv(stats_csv_path, stat_fields, stat_rows)

    # 3. Markdown, 4. LaTeX, 5. Offline HTML
    md_path.write_text(render_ablation_markdown(report), encoding="utf-8")
    tex_path.write_text(render_ablation_latex(report), encoding="utf-8")
    html_path.write_text(render_ablation_html(report), encoding="utf-8")

    return AblationExportResult(
        json_path=json_path,
        summary_csv_path=summary_csv_path,
        units_csv_path=units_csv_path,
        stats_csv_path=stats_csv_path,
        markdown_path=md_path,
        latex_path=tex_path,
        html_path=html_path,
        report_data=report,
    )
