"""Multi-Participant Cohort Aggregator & Stratified Analyzer (Milestone 8 Step 8.2).

Ingests a validated zero-PII Milestone 8 study manifest JSON (complete or partial), verifies
immutable SHA-256 provenance of every referenced `.jsonl` log, audits hardware/protocol quality
(Capture FPS / DirectShow auto-exposure warnings, Gate 7 frame-drop rates, OS button balance),
runs the 6-configuration offline ablation ladder (`C1`-`C6`) via `ablation_m8.py`, and computes:
1. Participant-level primary non-parametric statistics (treating each participant `P01..P08` as
   the primary independent statistical unit to prevent pseudo-replication),
2. Unit/trial-level paired statistical sensitivity checks,
3. Stratified breakdowns by Lighting (3 levels) and Movement Speed (2 levels),
4. Five publication-ready export formats: JSON, tidy CSVs, Markdown, IEEE `booktabs` LaTeX, and
   self-contained offline HTML (`@media print`, zero external URLs).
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
from typing import Any, Dict, List, Optional, Sequence, Tuple
import numpy as np

from aircontrol.core.logger import get_logger
from aircontrol.core.resources import resolve_resource_path
from aircontrol.evaluation.ablation_m8 import (
    ABLATION_CONFIGS,
    ADJACENT_LADDER_PAIRS,
    ANCHOR_COMPARISON_PAIRS,
    EVIDENCE_DISCLAIMER,
    EVIDENCE_TYPE_OPEN_LOOP,
    STATISTICAL_METRICS,
    AblationConfigSpec,
    _fmt_num,
    _latex_escape,
    _mean_or_none,
    _median_or_none,
    replay_session_across_configs,
)
from aircontrol.evaluation.statistics_m8 import evaluate_paired_comparison_family
from aircontrol.evaluation.study_protocol_m8 import (
    LIGHTING_CONDITIONS,
    MOVEMENT_SPEEDS,
    StudyManifest,
    load_study_manifest,
)
from aircontrol.intent.shadow import (
    ACCEPTED_CANDIDATE3_SHA256,
    DEFAULT_SHADOW_MODEL_PATH,
    compute_file_sha256,
)

logger = get_logger("evaluation.cohort_m8")


@dataclass(frozen=True)
class CohortExportResult:
    """Exported file paths and structured cohort report dictionary."""

    json_path: Path
    ablation_summary_csv_path: Path
    participants_csv_path: Path
    stratified_csv_path: Path
    stats_csv_path: Path
    markdown_path: Path
    latex_path: Path
    html_path: Path
    report_data: Dict[str, Any]


def _resolve_manifest_relative_path(raw_path: Optional[str], manifest_dir: Path) -> Optional[Path]:
    """Resolve a path referenced inside a manifest relative to manifest_dir or repo/CWD."""
    if not raw_path:
        return None
    p = Path(raw_path)
    if p.is_absolute():
        return p
    if p.is_file():
        return p
    cand_rel = manifest_dir / p
    if cand_rel.is_file():
        return cand_rel
    cand_res = resolve_resource_path(p)
    if cand_res.is_file():
        return cand_res
    return cand_rel


def _std_or_none(vals: Sequence[Optional[float]], digits: int = 4) -> Optional[float]:
    clean = [float(v) for v in vals if v is not None and math.isfinite(float(v))]
    if len(clean) < 2:
        return 0.0 if len(clean) == 1 else None
    return round(float(np.std(clean, ddof=1)), digits)


def _summarize_unit_subset(
    rows: Sequence[Dict[str, Any]],
    os_held: int = 0,
    os_unauth: int = 0,
) -> Dict[str, Any]:
    phys_pd = sum(int(r["physical_pinch_downs"]) for r in rows)
    disp_clicks = sum(int(r["dispatched_clicks"]) for r in rows)
    click_ret = round((disp_clicks / phys_pd) * 100.0, 2) if phys_pd > 0 else 100.0
    return {
        "units_count": len(rows),
        "cells_count": len({r["cell_id"] for r in rows}),
        "participants_count": len({r["participant_id"] for r in rows}),
        "stationary_jitter_rms_px_mean": _mean_or_none([r["stationary_jitter_rms_px"] for r in rows]),
        "jitter_energy_px_mean": _mean_or_none([r["jitter_energy_px"] for r in rows]),
        "path_efficiency_mean": _mean_or_none([r["path_efficiency"] for r in rows]),
        "pinch_onset_displacement_px_mean": _mean_or_none([r["pinch_onset_displacement_px"] for r in rows]),
        "physical_pinch_downs": phys_pd,
        "dispatched_clicks": disp_clicks,
        "click_retention_pct": click_ret,
        "drag_frames": sum(int(r["drag_frames"]) for r in rows),
        "drag_interruptions": sum(int(r["drag_interruptions"]) for r in rows),
        "non_click_or_transit_false_clicks": sum(int(r["non_click_or_transit_false_clicks"]) for r in rows),
        "non_click_or_transit_false_clicks_per_unit": _mean_or_none(
            [float(r["non_click_or_transit_false_clicks"]) for r in rows]
        ),
        "veto_click_count": sum(int(r["veto_click_count"]) for r in rows),
        "static_hover_remapped_count": sum(int(r["static_hover_remapped_count"]) for r in rows),
        "os_held_buttons": int(os_held),
        "os_unauthorized_mouse_down": int(os_unauth),
    }


def run_m8_cohort_aggregation(
    manifest_path: Path,
    default_calibration_file: Optional[Path] = None,
    seed: int = 42,
    n_resamples: int = 10000,
    configs: Sequence[AblationConfigSpec] = ABLATION_CONFIGS,
) -> Dict[str, Any]:
    """Ingest a Milestone 8 study manifest and compute cohort-level & stratified C1-C6 metrics."""
    t_start = time.perf_counter()
    m_path = Path(manifest_path)
    manifest: StudyManifest = load_study_manifest(m_path)
    manifest_dir = m_path.resolve().parent

    c3_path = resolve_resource_path(DEFAULT_SHADOW_MODEL_PATH)
    c3_sha = compute_file_sha256(c3_path) if c3_path.is_file() else ""
    fallback_cal = resolve_resource_path(default_calibration_file) if default_calibration_file else None

    unit_rows_by_cfg: Dict[str, List[Dict[str, Any]]] = {spec.config_id: [] for spec in configs}
    cell_audits: List[Dict[str, Any]] = []

    agg_os_down: Dict[str, int] = {spec.config_id: 0 for spec in configs}
    agg_os_up: Dict[str, int] = {spec.config_id: 0 for spec in configs}
    agg_os_rel: Dict[str, int] = {spec.config_id: 0 for spec in configs}
    agg_os_unauth: Dict[str, int] = {spec.config_id: 0 for spec in configs}
    agg_os_held: Dict[str, int] = {spec.config_id: 0 for spec in configs}
    agg_wall_ms: Dict[str, float] = {spec.config_id: 0.0 for spec in configs}
    agg_frames: Dict[str, int] = {spec.config_id: 0 for spec in configs}
    agg_clf_ms: Dict[str, List[float]] = {spec.config_id: [] for spec in configs}
    agg_ovh_ms: Dict[str, List[float]] = {spec.config_id: [] for spec in configs}
    agg_cal_applied: Dict[str, bool] = {spec.config_id: False for spec in configs}

    # Stratified OS safety counters
    strat_os_held: Dict[Tuple[str, str, str], int] = {}
    strat_os_unauth: Dict[Tuple[str, str, str], int] = {}

    status_counts: Dict[str, int] = {
        "valid_ingested": 0,
        "pending": 0,
        "excluded_by_protocol": 0,
        "missing_file": 0,
        "sha256_mismatch": 0,
        "corrupt_or_unreadable": 0,
    }
    auto_exposure_warnings = 0
    gate7_drop_warnings = 0
    drop_rates: List[float] = []

    for cell in manifest.cells:
        base_audit: Dict[str, Any] = {
            "cell_id": cell.cell_id,
            "participant_id": cell.participant_id,
            "session_index": cell.session_index,
            "block_index": cell.block_index,
            "lighting": cell.lighting,
            "speed": cell.speed,
            "arm_order": list(cell.arm_order),
            "exposure_setting": cell.exposure_setting,
            "manifest_status": cell.status,
            "audit_status": "pending",
            "jsonl_path": cell.jsonl_path,
            "expected_sha256": cell.sha256,
            "actual_sha256": None,
            "sha256_verified": None,
            "quality": None,
            "reason": cell.exclusion_reason,
        }

        if cell.status == "excluded":
            status_counts["excluded_by_protocol"] += 1
            base_audit["audit_status"] = "excluded_by_protocol"
            cell_audits.append(base_audit)
            continue

        if cell.status == "pending" or not cell.jsonl_path:
            status_counts["pending"] += 1
            base_audit["audit_status"] = "pending"
            cell_audits.append(base_audit)
            continue

        resolved_log = _resolve_manifest_relative_path(cell.jsonl_path, manifest_dir)
        if resolved_log is None or not resolved_log.is_file():
            status_counts["missing_file"] += 1
            base_audit["audit_status"] = "missing_file"
            base_audit["reason"] = f"Log file not found: {cell.jsonl_path}"
            cell_audits.append(base_audit)
            continue

        actual_sha = compute_file_sha256(resolved_log)
        base_audit["actual_sha256"] = actual_sha
        if cell.sha256:
            if actual_sha.lower() != cell.sha256.lower():
                status_counts["sha256_mismatch"] += 1
                base_audit["audit_status"] = "sha256_mismatch"
                base_audit["sha256_verified"] = False
                base_audit["reason"] = (
                    f"SHA-256 mismatch (expected {cell.sha256[:12]}..., got {actual_sha[:12]}...)"
                )
                cell_audits.append(base_audit)
                continue
            base_audit["sha256_verified"] = True
        else:
            base_audit["sha256_verified"] = True

        # Resolve per-participant calibration profile with fallback to cohort default
        cell_cal = _resolve_manifest_relative_path(cell.calibration_profile, manifest_dir)
        if cell_cal is None or not cell_cal.is_file():
            cell_cal = fallback_cal if (fallback_cal is not None and fallback_cal.is_file()) else None

        try:
            s_res = replay_session_across_configs(
                session_path=resolved_log,
                calibration_file=cell_cal,
                configs=configs,
            )
        except Exception as exc:
            status_counts["corrupt_or_unreadable"] += 1
            base_audit["audit_status"] = "corrupt_or_unreadable"
            base_audit["reason"] = f"Replay ingestion failed: {exc}"
            cell_audits.append(base_audit)
            continue

        q = s_res["quality"]
        if q["auto_exposure_warning"]:
            auto_exposure_warnings += 1
        if q["gate7_drop_warning"]:
            gate7_drop_warnings += 1
        drop_rates.append(float(q["gate7_drop_rate_pct"]))

        status_counts["valid_ingested"] += 1
        base_audit["audit_status"] = "valid_ingested"
        base_audit["quality"] = q
        cell_audits.append(base_audit)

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
            agg_os_held[cid] += raw["os_held_count"]

            for st_type, st_val in (("lighting", cell.lighting), ("speed", cell.speed)):
                k = (st_type, st_val, cid)
                strat_os_held[k] = strat_os_held.get(k, 0) + int(raw["os_held_count"])
                strat_os_unauth[k] = strat_os_unauth.get(k, 0) + int(raw["os_unauth"])

            for u_row in s_res["unit_rows_by_cfg"][cid]:
                enriched = dict(u_row)
                enriched["cell_id"] = cell.cell_id
                enriched["participant_id"] = cell.participant_id
                enriched["session_index"] = cell.session_index
                enriched["block_index"] = cell.block_index
                enriched["lighting"] = cell.lighting
                enriched["speed"] = cell.speed
                enriched["first_arm"] = cell.arm_order[0]
                unit_rows_by_cfg[cid].append(enriched)

    # 1. Participant-Level Aggregation (Primary Statistical Unit — Anti-Pseudo-Replication)
    valid_pids = sorted({
        r["participant_id"]
        for rows in unit_rows_by_cfg.values()
        for r in rows
    })
    participant_rows_by_cfg: Dict[str, List[Dict[str, Any]]] = {spec.config_id: [] for spec in configs}
    participant_summary_flat: List[Dict[str, Any]] = []

    for pid in valid_pids:
        for spec in configs:
            cid = spec.config_id
            p_units = [r for r in unit_rows_by_cfg[cid] if r["participant_id"] == pid]
            p_row = {
                "participant_id": pid,
                "config_id": cid,
                "preset": spec.preset,
                "intent_mode": spec.intent_mode,
                "cells_completed": len({r["cell_id"] for r in p_units}),
                "units_count": len(p_units),
                "stationary_jitter_rms_px": _mean_or_none([r["stationary_jitter_rms_px"] for r in p_units]),
                "jitter_energy_px": _mean_or_none([r["jitter_energy_px"] for r in p_units]),
                "path_efficiency": _mean_or_none([r["path_efficiency"] for r in p_units]),
                "pinch_onset_displacement_px": _mean_or_none([r["pinch_onset_displacement_px"] for r in p_units]),
                # Per-unit mean false clicks ensures equal weighting per participant
                "non_click_or_transit_false_clicks": _mean_or_none(
                    [float(r["non_click_or_transit_false_clicks"]) for r in p_units]
                ),
                "non_click_or_transit_false_clicks_total": sum(
                    int(r["non_click_or_transit_false_clicks"]) for r in p_units
                ),
                "physical_pinch_downs": sum(int(r["physical_pinch_downs"]) for r in p_units),
                "dispatched_clicks": sum(int(r["dispatched_clicks"]) for r in p_units),
                "veto_click_count": sum(int(r["veto_click_count"]) for r in p_units),
                "static_hover_remapped_count": sum(int(r["static_hover_remapped_count"]) for r in p_units),
                "drag_frames": sum(int(r["drag_frames"]) for r in p_units),
                "drag_interruptions": sum(int(r["drag_interruptions"]) for r in p_units),
            }
            participant_rows_by_cfg[cid].append(p_row)
            participant_summary_flat.append(p_row)

    # 2. Grand Cohort C1-C6 Summary (reports both participant-level primary means/SDs and unit totals)
    config_summaries: Dict[str, Dict[str, Any]] = {}
    for spec in configs:
        cid = spec.config_id
        p_rows = participant_rows_by_cfg[cid]
        u_rows = unit_rows_by_cfg[cid]
        total_phys_pd = sum(int(r["physical_pinch_downs"]) for r in u_rows)
        total_disp = sum(int(r["dispatched_clicks"]) for r in u_rows)
        click_ret = round((total_disp / total_phys_pd) * 100.0, 2) if total_phys_pd > 0 else 100.0

        clf_arr = np.asarray(agg_clf_ms[cid], dtype=np.float64) if agg_clf_ms[cid] else None
        ovh_arr = np.asarray(agg_ovh_ms[cid], dtype=np.float64) if agg_ovh_ms[cid] else None

        config_summaries[cid] = {
            "config_id": cid,
            "short_name": spec.short_name,
            "description": spec.description,
            "preset": spec.preset,
            "intent_mode": spec.intent_mode,
            "calibration_applied": agg_cal_applied[cid],
            "participants_n": len(p_rows),
            "total_units": len(u_rows),
            "total_frames": agg_frames[cid],
            # Primary participant-level summary statistics (mean +/- SD, median)
            "participant_jitter_rms_px_mean": _mean_or_none([r["stationary_jitter_rms_px"] for r in p_rows]),
            "participant_jitter_rms_px_sd": _std_or_none([r["stationary_jitter_rms_px"] for r in p_rows]),
            "participant_jitter_energy_px_mean": _mean_or_none([r["jitter_energy_px"] for r in p_rows]),
            "participant_jitter_energy_px_sd": _std_or_none([r["jitter_energy_px"] for r in p_rows]),
            "participant_path_efficiency_mean": _mean_or_none([r["path_efficiency"] for r in p_rows]),
            "participant_path_efficiency_sd": _std_or_none([r["path_efficiency"] for r in p_rows]),
            "participant_click_offset_px_mean": _mean_or_none([r["pinch_onset_displacement_px"] for r in p_rows]),
            "participant_click_offset_px_sd": _std_or_none([r["pinch_onset_displacement_px"] for r in p_rows]),
            "participant_false_clicks_per_unit_mean": _mean_or_none(
                [r["non_click_or_transit_false_clicks"] for r in p_rows]
            ),
            # Pooled unit-level sensitivity means
            "unit_jitter_rms_px_mean": _mean_or_none([r["stationary_jitter_rms_px"] for r in u_rows]),
            "unit_jitter_rms_px_median": _median_or_none([r["stationary_jitter_rms_px"] for r in u_rows]),
            "unit_jitter_energy_px_mean": _mean_or_none([r["jitter_energy_px"] for r in u_rows]),
            "unit_path_efficiency_mean": _mean_or_none([r["path_efficiency"] for r in u_rows]),
            "unit_click_offset_px_mean": _mean_or_none([r["pinch_onset_displacement_px"] for r in u_rows]),
            "physical_pinch_downs": total_phys_pd,
            "dispatched_clicks": total_disp,
            "click_retention_pct": click_ret,
            "drag_frames": sum(int(r["drag_frames"]) for r in u_rows),
            "drag_interruptions": sum(int(r["drag_interruptions"]) for r in u_rows),
            "non_click_or_transit_false_clicks": sum(int(r["non_click_or_transit_false_clicks"]) for r in u_rows),
            "veto_click_count": sum(int(r["veto_click_count"]) for r in u_rows),
            "static_hover_remapped_count": sum(int(r["static_hover_remapped_count"]) for r in u_rows),
            "os_button_balance": {
                "mouse_down": agg_os_down[cid],
                "mouse_up": agg_os_up[cid],
                "release_all": agg_os_rel[cid],
                "held_buttons_total": agg_os_held[cid],
                "unauthorized_mouse_down": agg_os_unauth[cid],
                "zero_stuck_and_unauth": (agg_os_held[cid] == 0 and agg_os_unauth[cid] == 0),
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

    # 3. Stratified Breakdowns: Lighting (3 levels) and Movement Speed (2 levels)
    stratified: Dict[str, Dict[str, Dict[str, Any]]] = {"lighting": {}, "speed": {}}
    stratified_flat: List[Dict[str, Any]] = []

    for st_type, levels in (("lighting", LIGHTING_CONDITIONS), ("speed", MOVEMENT_SPEEDS)):
        for lv in levels:
            stratified[st_type][lv] = {}
            for spec in configs:
                cid = spec.config_id
                subset = [r for r in unit_rows_by_cfg[cid] if r[st_type] == lv]
                summary_sub = _summarize_unit_subset(
                    subset,
                    os_held=strat_os_held.get((st_type, lv, cid), 0),
                    os_unauth=strat_os_unauth.get((st_type, lv, cid), 0),
                )
                stratified[st_type][lv][cid] = summary_sub
                row_flat = {"stratum_type": st_type, "stratum_value": lv, "config_id": cid}
                row_flat.update(summary_sub)
                stratified_flat.append(row_flat)

    # 4. Non-Parametric Statistical Testing: Participant-Level Primary + Unit-Level Sensitivity
    cfg_ids_present = set(unit_rows_by_cfg.keys())
    adj_pairs = [(a, b) for a, b in ADJACENT_LADDER_PAIRS if a in cfg_ids_present and b in cfg_ids_present]
    anc_pairs = [(a, b) for a, b in ANCHOR_COMPARISON_PAIRS if a in cfg_ids_present and b in cfg_ids_present]

    def _run_stat_level(
        level_label: str,
        rows_map: Dict[str, List[Dict[str, Any]]],
        seed_offset: int,
    ) -> Dict[str, Dict[str, List[Dict[str, Any]]]]:
        out_adj: Dict[str, List[Dict[str, Any]]] = {}
        out_anc: Dict[str, List[Dict[str, Any]]] = {}
        for m_idx, (metric_key, _, _) in enumerate(STATISTICAL_METRICS):
            adj_inputs = [
                (a, b, [r[metric_key] for r in rows_map[a]], [r[metric_key] for r in rows_map[b]])
                for a, b in adj_pairs
            ]
            out_adj[metric_key] = evaluate_paired_comparison_family(
                family_name=f"{level_label}_adjacent_ladder",
                metric_name=metric_key,
                comparisons=adj_inputs,
                n_resamples=n_resamples,
                confidence=0.95,
                seed=int(seed) + seed_offset + m_idx * 101,
            )
            anc_inputs = [
                (a, b, [r[metric_key] for r in rows_map[a]], [r[metric_key] for r in rows_map[b]])
                for a, b in anc_pairs
            ]
            out_anc[metric_key] = evaluate_paired_comparison_family(
                family_name=f"{level_label}_anchor_comparisons",
                metric_name=metric_key,
                comparisons=anc_inputs,
                n_resamples=n_resamples,
                confidence=0.95,
                seed=int(seed) + seed_offset + 5000 + m_idx * 101,
            )
        return {"adjacent_ladder": out_adj, "anchor_comparisons": out_anc}

    stats_participant = _run_stat_level("participant_primary", participant_rows_by_cfg, seed_offset=0)
    stats_unit_sens = _run_stat_level("unit_sensitivity", unit_rows_by_cfg, seed_offset=20000)

    # 5. Data Quality & Protocol Compliance Summary
    total_os_held = sum(agg_os_held.values())
    total_os_unauth = sum(agg_os_unauth.values())
    scheduled_total = len(manifest.cells)
    completion_rate_pct = round((status_counts["valid_ingested"] / scheduled_total) * 100.0, 2) if scheduled_total > 0 else 0.0

    compliance_summary = {
        "scheduled_cells": scheduled_total,
        "valid_ingested_cells": status_counts["valid_ingested"],
        "completion_rate_pct": completion_rate_pct,
        "pending_cells": status_counts["pending"],
        "excluded_by_protocol_cells": status_counts["excluded_by_protocol"],
        "missing_file_cells": status_counts["missing_file"],
        "sha256_mismatch_cells": status_counts["sha256_mismatch"],
        "corrupt_or_unreadable_cells": status_counts["corrupt_or_unreadable"],
        "valid_participants_count": len(valid_pids),
        "valid_participant_ids": valid_pids,
        "auto_exposure_warning_cells": auto_exposure_warnings,
        "gate7_drop_warning_cells": gate7_drop_warnings,
        "gate7_drop_rate_pct_mean": round(float(np.mean(drop_rates)), 2) if drop_rates else None,
        "gate7_drop_rate_pct_max": round(float(np.max(drop_rates)), 2) if drop_rates else None,
        "total_os_held_buttons": total_os_held,
        "total_os_unauthorized_mouse_down": total_os_unauth,
        "os_safety_invariant_pass": (total_os_held == 0 and total_os_unauth == 0),
        "zero_pii_certified": manifest.zero_pii_certified,
    }

    return {
        "schema_version": "1.0",
        "evidence_type": EVIDENCE_TYPE_OPEN_LOOP,
        "statistical_unit_policy": "PARTICIPANT_LEVEL_PRIMARY_WITH_UNIT_LEVEL_SENSITIVITY",
        "evidence_disclaimer": EVIDENCE_DISCLAIMER,
        "generated_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC"),
        "duration_s": round(time.perf_counter() - t_start, 2),
        "rng_seed": int(seed),
        "bootstrap_resamples": int(n_resamples),
        "manifest_meta": {
            "study_id": manifest.study_id,
            "manifest_path": str(m_path.resolve()),
            "manifest_sha256": compute_file_sha256(m_path),
            "n_participants_scheduled": manifest.n_participants,
            "sessions_per_participant": manifest.sessions_per_participant,
            "zero_pii_certified": manifest.zero_pii_certified,
            "candidate3_sha256": c3_sha,
            "candidate3_sha256_verified": (c3_sha == ACCEPTED_CANDIDATE3_SHA256),
        },
        "protocol_compliance": compliance_summary,
        "cell_audits": cell_audits,
        "config_order": [s.config_id for s in configs],
        "config_summaries": config_summaries,
        "participant_summaries": participant_summary_flat,
        "stratified": stratified,
        "stratified_flat": stratified_flat,
        "statistics": {
            "participant_level_primary": stats_participant,
            "unit_level_sensitivity": stats_unit_sens,
        },
    }


def _he(val: Any) -> str:
    return html.escape(str(val), quote=True)


def render_cohort_markdown(report: Dict[str, Any]) -> str:
    """Render GitHub-flavored Markdown cohort report with compliance, C1-C6 ladder, strata, and stats."""
    lines: List[str] = []
    mm = report["manifest_meta"]
    pc = report["protocol_compliance"]

    lines.append(f"# AirControl AI — Milestone 8 Multi-Participant Cohort Report (`{mm['study_id']}`)")
    lines.append("")
    lines.append(
        f"**Generated:** {report['generated_at_utc']} | **Seed:** `{report['rng_seed']}` (`{report['bootstrap_resamples']:,}` resamples)  "
    )
    lines.append(
        f"**Evidence Type:** `{report['evidence_type']}` | **Primary Unit:** `{report['statistical_unit_policy']}`"
    )
    lines.append("")
    lines.append(f"> [!NOTE]\n> {report['evidence_disclaimer']}")
    lines.append("")

    # 1. Protocol Compliance & Data Quality
    lines.append("## 1. Data Quality & Protocol Compliance Summary")
    lines.append("")
    lines.append("| Compliance Metric | Observed Value |")
    lines.append("| :--- | :---: |")
    lines.append(f"| **Manifest SHA-256** | `{mm['manifest_sha256'][:16]}...` (Zero-PII: `{mm['zero_pii_certified']}`) |")
    lines.append(
        f"| **Frozen Candidate 3 SHA-256** | `{mm['candidate3_sha256'][:16]}...` (`{'VERIFIED' if mm['candidate3_sha256_verified'] else 'MISMATCH'}`) |"
    )
    lines.append(
        f"| **Cells Ingested / Scheduled** | `{pc['valid_ingested_cells']}` / `{pc['scheduled_cells']}` (`{pc['completion_rate_pct']:.1f}%`) |"
    )
    lines.append(
        f"| **Valid Participants (`P01`–`P08`)** | `{pc['valid_participants_count']}` ({', '.join(pc['valid_participant_ids']) or 'None'}) |"
    )
    lines.append(
        f"| **Excluded / Missing / SHA-Mismatch / Corrupt** | `{pc['excluded_by_protocol_cells']}` / `{pc['missing_file_cells']}` / `{pc['sha256_mismatch_cells']}` / `{pc['corrupt_or_unreadable_cells']}` (Pending: `{pc['pending_cells']}`) |"
    )
    lines.append(
        f"| **Auto-Exposure (`<25 FPS`) / Gate 7 Drop (`>5%`) Warnings** | `{pc['auto_exposure_warning_cells']}` / `{pc['gate7_drop_warning_cells']}` (Mean Drop: `{_fmt_num(pc['gate7_drop_rate_pct_mean'], 2)}%`, Max: `{_fmt_num(pc['gate7_drop_rate_pct_max'], 2)}%`) |"
    )
    lines.append(
        f"| **OS Button Safety Invariant (Stuck / Unauthorized)** | `{pc['total_os_held_buttons']}` / `{pc['total_os_unauthorized_mouse_down']}` (**{'PASS' if pc['os_safety_invariant_pass'] else 'FAIL'}**) |"
    )
    lines.append("")

    # 2. Cohort 6-Config Ablation Ladder
    lines.append("## 2. Cohort 6-Configuration Ablation Ladder (`C1`–`C6`, Participant-Level Mean ± SD)")
    lines.append("")
    lines.append(
        "| Cfg | Preset / Mode | N (Part. / Units) | Jitter RMS (px) | Jitter Energy | Path Eff. | Click Offset (px) | Clicks (Ret. %) | False Clicks | VETO / Remap | OS Stuck / Unauth |"
    )
    lines.append("| :---: | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |")
    for cid in report["config_order"]:
        cs = report["config_summaries"][cid]
        osb = cs["os_button_balance"]
        j_str = f"{_fmt_num(cs['participant_jitter_rms_px_mean'], 2)} ± {_fmt_num(cs['participant_jitter_rms_px_sd'], 2)}"
        e_str = f"{_fmt_num(cs['participant_jitter_energy_px_mean'], 2)} ± {_fmt_num(cs['participant_jitter_energy_px_sd'], 2)}"
        p_str = f"{_fmt_num(cs['participant_path_efficiency_mean'], 3)} ± {_fmt_num(cs['participant_path_efficiency_sd'], 3)}"
        o_str = f"{_fmt_num(cs['participant_click_offset_px_mean'], 2)} ± {_fmt_num(cs['participant_click_offset_px_sd'], 2)}"
        lines.append(
            f"| **{cid}** | `{cs['preset']}` / `{cs['intent_mode']}` | `{cs['participants_n']}` / `{cs['total_units']}` | "
            f"`{j_str}` | `{e_str}` | `{p_str}` | `{o_str}` | "
            f"`{cs['dispatched_clicks']}` (`{cs['click_retention_pct']:.1f}%`) | "
            f"`{cs['non_click_or_transit_false_clicks']}` | "
            f"`{cs['veto_click_count']}` / `{cs['static_hover_remapped_count']}` | "
            f"`{osb['held_buttons_total']}` / `{osb['unauthorized_mouse_down']}` |"
        )
    lines.append("")

    # 3. Stratified Breakdowns
    lines.append("## 3. Stratified Breakdowns (Lighting & Movement Speed)")
    lines.append("")
    for title, st_type, levels in (
        ("### 3.1 By Lighting Condition", "lighting", LIGHTING_CONDITIONS),
        ("### 3.2 By Movement Speed", "speed", MOVEMENT_SPEEDS),
    ):
        lines.append(title)
        lines.append("")
        lines.append(
            "| Stratum | Cfg | Cells (Units) | Jitter RMS (px) | Jitter Energy | Path Eff. | Click Offset (px) | Clicks | False Clicks | VETO / Remap |"
        )
        lines.append("| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |")
        for lv in levels:
            for cid in report["config_order"]:
                s = report["stratified"][st_type][lv][cid]
                lines.append(
                    f"| `{lv}` | **{cid}** | `{s['cells_count']}` (`{s['units_count']}`) | "
                    f"`{_fmt_num(s['stationary_jitter_rms_px_mean'], 2)}` | "
                    f"`{_fmt_num(s['jitter_energy_px_mean'], 2)}` | "
                    f"`{_fmt_num(s['path_efficiency_mean'], 3)}` | "
                    f"`{_fmt_num(s['pinch_onset_displacement_px_mean'], 2)}` | "
                    f"`{s['dispatched_clicks']}` | `{s['non_click_or_transit_false_clicks']}` | "
                    f"`{s['veto_click_count']}` / `{s['static_hover_remapped_count']}` |"
                )
        lines.append("")

    # 4. Statistical Tables
    for sec_title, level_key in (
        ("4. Participant-Level Primary Statistics (Anti-Pseudo-Replication Anchor Comparisons)", "participant_level_primary"),
        ("5. Unit-Level Sensitivity Statistics (Pooled Trial Anchor Comparisons)", "unit_level_sensitivity"),
    ):
        lines.append(f"## {sec_title}")
        lines.append("")
        lines.append(
            "| Metric | Pair | N | Mean Delta (95% Bootstrap CI) | p (Raw) | p (Holm) | Rank-Biserial r | Cliff's delta | Status |"
        )
        lines.append("| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |")
        anc = report["statistics"][level_key]["anchor_comparisons"]
        for metric_key, metric_label, _ in STATISTICAL_METRICS:
            for r in anc.get(metric_key, []):
                ci = (
                    f"{_fmt_num(r['mean_delta'], 3, True)} [{_fmt_num(r['mean_ci_lower'], 3, True)}, {_fmt_num(r['mean_ci_upper'], 3, True)}]"
                    if r["mean_delta"] is not None
                    else "N/A"
                )
                sig = "**SIG**" if r["significant_holm_0_05"] else r["status"]
                lines.append(
                    f"| {metric_label} | `{r['comparison']}` | `{r['n_paired']}` | `{ci}` | "
                    f"`{r['p_value_raw']:.4f}` | `{r['p_value_holm']:.4f}` | "
                    f"`{r['rank_biserial_r']:+.3f}` ({r['rank_biserial_magnitude']}) | "
                    f"`{r['cliffs_delta']:+.3f}` ({r['cliffs_magnitude']}) | {sig} |"
                )
        lines.append("")

    return "\n".join(lines).rstrip() + "\n"


def render_cohort_latex(report: Dict[str, Any]) -> str:
    """Render publication-ready IEEE booktabs LaTeX tables with strict single-pass escaping."""
    mm = report["manifest_meta"]
    pc = report["protocol_compliance"]
    lines: List[str] = []
    lines.append("% Auto-generated by AirControl AI Milestone 8 Multi-Participant Cohort Engine")
    lines.append(f"% Study: {mm['study_id']} | Evidence: {report['evidence_type']} | Seed: {report['rng_seed']}")
    lines.append("% Requires: \\usepackage{booktabs}")

    # Table 1: Cohort C1-C6 Summary
    lines.append("\\begin{table*}[t]")
    lines.append("\\centering")
    lines.append(
        f"\\caption{{Multi-Participant Cohort 6-Configuration Ablation Ladder (C1--C6, $N={pc['valid_participants_count']}$ Participants, {pc['valid_ingested_cells']}/{pc['scheduled_cells']} Cells).}}"
    )
    lines.append("\\label{tab:m8_cohort_ladder}")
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
            f"{_latex_escape(_fmt_num(cs['participant_jitter_rms_px_mean'], 2))} & "
            f"{_latex_escape(_fmt_num(cs['participant_jitter_energy_px_mean'], 2))} & "
            f"{_latex_escape(_fmt_num(cs['participant_path_efficiency_mean'], 3))} & "
            f"{_latex_escape(_fmt_num(cs['participant_click_offset_px_mean'], 2))} & "
            f"{cs['dispatched_clicks']} & "
            f"{cs['non_click_or_transit_false_clicks']} & "
            f"{cs['veto_click_count']} / {cs['static_hover_remapped_count']} \\\\"
        )
    lines.append("\\bottomrule")
    lines.append("\\end{tabular}")
    lines.append("\\end{table*}")
    lines.append("")

    # Table 2: Stratified Lighting & Speed Anchor Summary (C1, C4, C6)
    lines.append("\\begin{table*}[t]")
    lines.append("\\centering")
    lines.append(
        "\\caption{Stratified Cohort Performance by Lighting Condition and Movement Speed (Anchor Configs C1, C4, C6).}"
    )
    lines.append("\\label{tab:m8_cohort_stratified}")
    lines.append("\\begin{tabular}{llrrrrr}")
    lines.append("\\toprule")
    lines.append(
        "Stratum & Cfg & Jitter RMS (px) $\\downarrow$ & Jitter Energy $\\downarrow$ & Path Eff. $\\uparrow$ & Click Offset (px) $\\downarrow$ & False Clicks $\\downarrow$ \\\\"
    )
    lines.append("\\midrule")
    anchor_cfgs = [c for c in ("C1", "C4", "C6") if c in report["config_order"]]
    for st_type, levels in (("lighting", LIGHTING_CONDITIONS), ("speed", MOVEMENT_SPEEDS)):
        for lv in levels:
            for cid in anchor_cfgs:
                s = report["stratified"][st_type][lv][cid]
                lines.append(
                    f"{_latex_escape(lv)} & {_latex_escape(cid)} & "
                    f"{_latex_escape(_fmt_num(s['stationary_jitter_rms_px_mean'], 2))} & "
                    f"{_latex_escape(_fmt_num(s['jitter_energy_px_mean'], 2))} & "
                    f"{_latex_escape(_fmt_num(s['path_efficiency_mean'], 3))} & "
                    f"{_latex_escape(_fmt_num(s['pinch_onset_displacement_px_mean'], 2))} & "
                    f"{s['non_click_or_transit_false_clicks']} \\\\"
                )
    lines.append("\\bottomrule")
    lines.append("\\end{tabular}")
    lines.append("\\end{table*}")
    lines.append("")

    # Table 3: Participant-Level Primary Anchor Statistics
    lines.append("\\begin{table*}[t]")
    lines.append("\\centering")
    lines.append(
        "\\caption{Participant-Level Primary Paired Anchor Statistics (Wilcoxon Signed-Rank, Holm-Bonferroni, Seeded 95\\% Bootstrap CIs).}"
    )
    lines.append("\\label{tab:m8_cohort_participant_stats}")
    lines.append("\\begin{tabular}{llrrrrr}")
    lines.append("\\toprule")
    lines.append(
        "Metric & Comparison & $N_p$ & Mean $\\Delta$ (95\\% CI) & $p_{\\text{Holm}}$ & $r_{\\text{rb}}$ & Cliff's $\\delta$ \\\\"
    )
    lines.append("\\midrule")
    anc = report["statistics"]["participant_level_primary"]["anchor_comparisons"]
    for metric_key, metric_label, _ in STATISTICAL_METRICS:
        for r in anc.get(metric_key, []):
            ci = (
                f"{_fmt_num(r['mean_delta'], 2, True)} [{_fmt_num(r['mean_ci_lower'], 2, True)}, {_fmt_num(r['mean_ci_upper'], 2, True)}]"
                if r["mean_delta"] is not None
                else "N/A"
            )
            lines.append(
                f"{_latex_escape(metric_label)} & {_latex_escape(r['config_a'])} $\\rightarrow$ {_latex_escape(r['config_b'])} & "
                f"{r['n_paired']} & {_latex_escape(ci)} & "
                f"{r['p_value_holm']:.4f} & {r['rank_biserial_r']:+.3f} & {r['cliffs_delta']:+.3f} \\\\"
            )
    lines.append("\\bottomrule")
    lines.append("\\end{tabular}")
    lines.append("\\end{table*}")
    return "\n".join(lines) + "\n"


def render_cohort_html(report: Dict[str, Any]) -> str:
    """Render self-contained offline HTML5 cohort report (zero external URLs, @media print CSS)."""
    mm = report["manifest_meta"]
    pc = report["protocol_compliance"]

    cfg_rows = []
    for cid in report["config_order"]:
        cs = report["config_summaries"][cid]
        osb = cs["os_button_balance"]
        badge = (
            '<span class="badge badge-pass">0 stuck / 0 unauth</span>'
            if osb["zero_stuck_and_unauth"]
            else f'<span class="badge badge-warn">{osb["held_buttons_total"]} stuck / {osb["unauthorized_mouse_down"]} unauth</span>'
        )
        cfg_rows.append(
            f"<tr><td><strong>{_he(cid)}</strong></td>"
            f"<td>{_he(cs['short_name'])}<br><small><code>{_he(cs['preset'])}/{_he(cs['intent_mode'])}</code></small></td>"
            f"<td>{cs['participants_n']} / {cs['total_units']}</td>"
            f"<td>{_he(_fmt_num(cs['participant_jitter_rms_px_mean'], 2))} &plusmn; {_he(_fmt_num(cs['participant_jitter_rms_px_sd'], 2))}</td>"
            f"<td>{_he(_fmt_num(cs['participant_jitter_energy_px_mean'], 2))}</td>"
            f"<td>{_he(_fmt_num(cs['participant_path_efficiency_mean'], 3))}</td>"
            f"<td>{_he(_fmt_num(cs['participant_click_offset_px_mean'], 2))}</td>"
            f"<td>{cs['dispatched_clicks']} ({cs['click_retention_pct']:.1f}%)</td>"
            f"<td>{cs['non_click_or_transit_false_clicks']}</td>"
            f"<td>{cs['veto_click_count']} / {cs['static_hover_remapped_count']}</td>"
            f"<td>{badge}</td></tr>"
        )

    strat_rows = []
    for st_type, levels in (("lighting", LIGHTING_CONDITIONS), ("speed", MOVEMENT_SPEEDS)):
        for lv in levels:
            for cid in report["config_order"]:
                s = report["stratified"][st_type][lv][cid]
                strat_rows.append(
                    f"<tr><td>{_he(st_type)}</td><td><code>{_he(lv)}</code></td><td><strong>{_he(cid)}</strong></td>"
                    f"<td>{s['cells_count']} ({s['units_count']})</td>"
                    f"<td>{_he(_fmt_num(s['stationary_jitter_rms_px_mean'], 2))}</td>"
                    f"<td>{_he(_fmt_num(s['jitter_energy_px_mean'], 2))}</td>"
                    f"<td>{_he(_fmt_num(s['path_efficiency_mean'], 3))}</td>"
                    f"<td>{_he(_fmt_num(s['pinch_onset_displacement_px_mean'], 2))}</td>"
                    f"<td>{s['dispatched_clicks']}</td><td>{s['non_click_or_transit_false_clicks']}</td></tr>"
                )

    def _stat_rows(level_key: str) -> str:
        rows_html = []
        anc = report["statistics"][level_key]["anchor_comparisons"]
        for metric_key, metric_label, _ in STATISTICAL_METRICS:
            for r in anc.get(metric_key, []):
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
                rows_html.append(
                    f"<tr><td>{_he(metric_label)}</td><td><code>{_he(r['comparison'])}</code></td><td>{r['n_paired']}</td>"
                    f"<td><code>{_he(ci)}</code></td><td>{r['p_value_raw']:.4f}</td><td><strong>{r['p_value_holm']:.4f}</strong></td>"
                    f"<td>{r['rank_biserial_r']:+.3f} ({_he(r['rank_biserial_magnitude'])})</td>"
                    f"<td>{r['cliffs_delta']:+.3f} ({_he(r['cliffs_magnitude'])})</td><td>{badge}</td></tr>"
                )
        return "".join(rows_html)

    os_badge = (
        '<span class="badge badge-pass">PASS (0 stuck / 0 unauth)</span>'
        if pc["os_safety_invariant_pass"]
        else '<span class="badge badge-warn">CHECK REQUIRED</span>'
    )

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>AirControl AI — Milestone 8 Cohort Report ({_he(mm['study_id'])})</title>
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
      <h1>AirControl AI — Milestone 8 Multi-Participant Cohort Report ({_he(mm['study_id'])})</h1>
      <p class="meta">Generated: {_he(report['generated_at_utc'])} &nbsp;|&nbsp; Seed: <code>{report['rng_seed']}</code> ({report['bootstrap_resamples']:,} resamples) &nbsp;|&nbsp; Zero-PII: <code>{mm['zero_pii_certified']}</code> &nbsp;|&nbsp; Evidence: <code>{_he(report['evidence_type'])}</code></p>
    </header>
    <div class="disclaimer"><strong>Methodology &amp; Anti-Pseudo-Replication Policy:</strong> {_he(report['evidence_disclaimer'])} Primary inference operates at the <strong>participant level</strong> (<code>N={pc['valid_participants_count']}</code>), accompanied by pooled unit-level sensitivity checks.</div>
    <section class="card">
      <h2>1. Data Quality &amp; Protocol Compliance</h2>
      <table>
        <tbody>
          <tr><th>Cells Ingested / Scheduled</th><td>{pc['valid_ingested_cells']} / {pc['scheduled_cells']} ({pc['completion_rate_pct']:.1f}%) &nbsp;|&nbsp; Valid Participants: {pc['valid_participants_count']} ({_he(', '.join(pc['valid_participant_ids']) or 'None')})</td></tr>
          <tr><th>Exclusions &amp; Integrity</th><td>Excluded: {pc['excluded_by_protocol_cells']} &nbsp;|&nbsp; Missing: {pc['missing_file_cells']} &nbsp;|&nbsp; SHA Mismatch: {pc['sha256_mismatch_cells']} &nbsp;|&nbsp; Corrupt: {pc['corrupt_or_unreadable_cells']} &nbsp;|&nbsp; Pending: {pc['pending_cells']}</td></tr>
          <tr><th>Hardware &amp; Gate 7 Telemetry</th><td>Auto-Exposure Warnings (&lt;25 FPS): {pc['auto_exposure_warning_cells']} &nbsp;|&nbsp; Gate 7 Drop Warnings (&gt;5%): {pc['gate7_drop_warning_cells']} &nbsp;|&nbsp; Mean/Max Drop: {_he(_fmt_num(pc['gate7_drop_rate_pct_mean'], 2))}% / {_he(_fmt_num(pc['gate7_drop_rate_pct_max'], 2))}%</td></tr>
          <tr><th>OS Safety &amp; Frozen Model</th><td>{os_badge} &nbsp;|&nbsp; Candidate 3 SHA-256: <code>{_he(mm['candidate3_sha256'][:16])}...</code> ({'VERIFIED' if mm['candidate3_sha256_verified'] else 'MISMATCH'})</td></tr>
        </tbody>
      </table>
    </section>
    <section class="card">
      <h2>2. Cohort 6-Configuration Ablation Ladder (C1&ndash;C6)</h2>
      <table>
        <thead><tr><th>Cfg</th><th>Configuration</th><th>N (Part/Units)</th><th>Jitter RMS (px)</th><th>Jitter Energy</th><th>Path Eff.</th><th>Click Offset (px)</th><th>Clicks (Ret.)</th><th>False Clicks</th><th>VETO/Remap</th><th>OS Safety</th></tr></thead>
        <tbody>{''.join(cfg_rows)}</tbody>
      </table>
    </section>
    <section class="card">
      <h2>3. Stratified Breakdowns (Lighting &amp; Movement Speed)</h2>
      <table>
        <thead><tr><th>Factor</th><th>Level</th><th>Cfg</th><th>Cells (Units)</th><th>Jitter RMS</th><th>Jitter Energy</th><th>Path Eff.</th><th>Click Offset</th><th>Clicks</th><th>False Clicks</th></tr></thead>
        <tbody>{''.join(strat_rows)}</tbody>
      </table>
    </section>
    <section class="card">
      <h2>4. Participant-Level Primary Statistics (Anchor Comparisons)</h2>
      <table>
        <thead><tr><th>Metric</th><th>Pair</th><th>N</th><th>Mean Delta (95% CI)</th><th>p (Raw)</th><th>p (Holm)</th><th>Rank-Biserial r</th><th>Cliff's delta</th><th>Status</th></tr></thead>
        <tbody>{_stat_rows('participant_level_primary')}</tbody>
      </table>
    </section>
    <section class="card">
      <h2>5. Unit-Level Sensitivity Statistics (Pooled Anchor Comparisons)</h2>
      <table>
        <thead><tr><th>Metric</th><th>Pair</th><th>N</th><th>Mean Delta (95% CI)</th><th>p (Raw)</th><th>p (Holm)</th><th>Rank-Biserial r</th><th>Cliff's delta</th><th>Status</th></tr></thead>
        <tbody>{_stat_rows('unit_level_sensitivity')}</tbody>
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


def run_and_export_m8_cohort(
    manifest_path: Path,
    output_dir: Path,
    tag: str = "cohort",
    default_calibration_file: Optional[Path] = None,
    seed: int = 42,
    n_resamples: int = 10000,
    configs: Sequence[AblationConfigSpec] = ABLATION_CONFIGS,
) -> CohortExportResult:
    """Aggregate a Milestone 8 study manifest and export JSON, CSVs, Markdown, LaTeX, and HTML."""
    clean_tag = "".join(ch if (ch.isalnum() or ch in ("-", "_")) else "_" for ch in tag).strip("_") or "cohort"
    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    report = run_m8_cohort_aggregation(
        manifest_path=manifest_path,
        default_calibration_file=default_calibration_file,
        seed=seed,
        n_resamples=n_resamples,
        configs=configs,
    )

    stem = f"m8_cohort_{clean_tag}"
    json_path = out_dir / f"{stem}.json"
    ablation_csv = out_dir / f"{stem}_ablation_summary.csv"
    participants_csv = out_dir / f"{stem}_participants.csv"
    stratified_csv = out_dir / f"{stem}_stratified.csv"
    stats_csv = out_dir / f"{stem}_stats.csv"
    md_path = out_dir / f"{stem}.md"
    tex_path = out_dir / f"{stem}.tex"
    html_path = out_dir / f"{stem}.html"

    # 1. JSON
    json_path.write_text(json.dumps(report, indent=2), encoding="utf-8")

    # 2. Tidy CSVs
    ablation_rows = []
    for cid in report["config_order"]:
        cs = report["config_summaries"][cid]
        ablation_rows.append({
            "config_id": cid,
            "short_name": cs["short_name"],
            "preset": cs["preset"],
            "intent_mode": cs["intent_mode"],
            "participants_n": cs["participants_n"],
            "total_units": cs["total_units"],
            "total_frames": cs["total_frames"],
            "participant_jitter_rms_px_mean": cs["participant_jitter_rms_px_mean"],
            "participant_jitter_rms_px_sd": cs["participant_jitter_rms_px_sd"],
            "participant_jitter_energy_px_mean": cs["participant_jitter_energy_px_mean"],
            "participant_path_efficiency_mean": cs["participant_path_efficiency_mean"],
            "participant_click_offset_px_mean": cs["participant_click_offset_px_mean"],
            "dispatched_clicks": cs["dispatched_clicks"],
            "click_retention_pct": cs["click_retention_pct"],
            "drag_interruptions": cs["drag_interruptions"],
            "non_click_or_transit_false_clicks": cs["non_click_or_transit_false_clicks"],
            "veto_click_count": cs["veto_click_count"],
            "static_hover_remapped_count": cs["static_hover_remapped_count"],
            "os_held_buttons": cs["os_button_balance"]["held_buttons_total"],
            "os_unauthorized_mouse_down": cs["os_button_balance"]["unauthorized_mouse_down"],
            "classifier_ms_mean": cs["latency"]["classifier_ms_mean"],
            "arbiter_overhead_ms_mean": cs["latency"]["arbiter_overhead_ms_mean"],
        })
    _write_csv(
        ablation_csv,
        list(ablation_rows[0].keys()) if ablation_rows else ["config_id"],
        ablation_rows,
    )

    p_fields = [
        "participant_id", "config_id", "preset", "intent_mode", "cells_completed", "units_count",
        "stationary_jitter_rms_px", "jitter_energy_px", "path_efficiency",
        "pinch_onset_displacement_px", "non_click_or_transit_false_clicks",
        "non_click_or_transit_false_clicks_total", "physical_pinch_downs", "dispatched_clicks",
        "veto_click_count", "static_hover_remapped_count", "drag_frames", "drag_interruptions",
    ]
    _write_csv(participants_csv, p_fields, report["participant_summaries"])

    st_fields = [
        "stratum_type", "stratum_value", "config_id", "units_count", "cells_count", "participants_count",
        "stationary_jitter_rms_px_mean", "jitter_energy_px_mean", "path_efficiency_mean",
        "pinch_onset_displacement_px_mean", "physical_pinch_downs", "dispatched_clicks",
        "click_retention_pct", "drag_frames", "drag_interruptions",
        "non_click_or_transit_false_clicks", "veto_click_count", "static_hover_remapped_count",
        "os_held_buttons", "os_unauthorized_mouse_down",
    ]
    _write_csv(stratified_csv, st_fields, report["stratified_flat"])

    stat_rows: List[Dict[str, Any]] = []
    for level_key in ("participant_level_primary", "unit_level_sensitivity"):
        for fam_key in ("adjacent_ladder", "anchor_comparisons"):
            for metric_key, _, _ in STATISTICAL_METRICS:
                stat_rows.extend(report["statistics"][level_key][fam_key].get(metric_key, []))
    stat_fields = [
        "family", "metric", "config_a", "config_b", "comparison", "n_paired", "n_nonzero",
        "status", "wilcoxon_method", "statistic_w", "p_value_raw", "p_value_holm",
        "significant_holm_0_05", "mean_delta", "mean_ci_lower", "mean_ci_upper",
        "median_delta", "median_ci_lower", "median_ci_upper",
        "rank_biserial_r", "rank_biserial_magnitude", "cliffs_delta", "cliffs_magnitude",
    ]
    _write_csv(stats_csv, stat_fields, stat_rows)

    # 3. Markdown, 4. LaTeX, 5. Offline HTML
    md_path.write_text(render_cohort_markdown(report), encoding="utf-8")
    tex_path.write_text(render_cohort_latex(report), encoding="utf-8")
    html_path.write_text(render_cohort_html(report), encoding="utf-8")

    return CohortExportResult(
        json_path=json_path,
        ablation_summary_csv_path=ablation_csv,
        participants_csv_path=participants_csv,
        stratified_csv_path=stratified_csv,
        stats_csv_path=stats_csv,
        markdown_path=md_path,
        latex_path=tex_path,
        html_path=html_path,
        report_data=report,
    )
