"""Unit and integration tests for Milestone 4 Step 4: Controlled Evaluation & Trial Bootstrap CIs."""

from __future__ import annotations

import json
from pathlib import Path
import pytest

from aircontrol.evaluation.tasks import compute_shannon_fitts_id
from scripts.evaluate_milestone4 import (
    M4_PRESETS,
    bootstrap_trial_ci,
    run_evaluation,
    run_synthetic_interaction_benchmark,
)


def test_fitts_shannon_id_formula() -> None:
    """Verify Shannon formulation ID = log2(D/W + 1)."""
    assert compute_shannon_fitts_id(0.0, 64.0) == pytest.approx(0.0)
    assert compute_shannon_fitts_id(64.0, 64.0) == pytest.approx(1.0)
    assert compute_shannon_fitts_id(192.0, 64.0) == pytest.approx(2.0)


def test_bootstrap_trial_ci_uses_trial_units() -> None:
    """Verify trial-level bootstrap confidence interval calculation and metadata."""
    trials = [420.0, 440.0, 460.0, 480.0, 500.0, 520.0, 540.0, 560.0]
    ci = bootstrap_trial_ci(trials, n_boot=1000, confidence=0.95, seed=42)
    assert ci["sampling_unit"] == "trial"
    assert ci["n_trials"] == len(trials)
    assert ci["mean"] == pytest.approx(490.0)
    assert ci["ci_lower"] < ci["mean"] < ci["ci_upper"]


def test_synthetic_benchmark_distinguishes_dwell_vs_intent_gated_full() -> None:
    """Verify m4_full suppresses false dwell activations during rapid finger flexing that affect m4_dwell."""
    sum_dwell, _ = run_synthetic_interaction_benchmark("m4_dwell", seed=42)
    sum_full, _ = run_synthetic_interaction_benchmark("m4_full", seed=42)

    assert sum_dwell["evidence_type"] == "SYNTHETIC"
    assert sum_full["evidence_type"] == "SYNTHETIC"
    assert sum_dwell["target_acquisition_time_ms"]["n_trials"] >= 20
    assert sum_full["target_acquisition_time_ms"]["n_trials"] >= 20
    # m4_full suppresses distractor false activations via GESTURE_TRANSITION gating
    assert sum_full["total_distractor_false_activations"] < sum_dwell["total_distractor_false_activations"]
    assert sum_full["total_distractor_false_activations"] == 0


def test_full_evaluation_artifacts_and_frozen_m3_sha256(tmp_path: Path) -> None:
    """Verify run_evaluation generates JSON, CSV, Markdown table, and PNG plot while preserving frozen m3_pinch_aware."""
    fig_dir = tmp_path / "figures"
    payload = run_evaluation(logs_dir=Path("logs"), figures_dir=fig_dir, seed=42)

    assert payload["presets_evaluated"] == M4_PRESETS
    assert payload["confidence_interval_methodology"]["adjacent_frames_bootstrapped"] is False
    assert payload["physical_replay_observational"]["frozen_m3_pinch_aware_verified"] is True
    assert (fig_dir / "m4_comparison.png").is_file()
    assert Path("logs/milestone4_evaluation_results.json").is_file()
    assert Path("logs/milestone4_trials.csv").is_file()
    assert Path("logs/milestone4_comparison_table.md").is_file()
