"""Deterministic non-parametric statistical testing for Milestone 8 ablation evaluation.

Implements pure-Python / pure-NumPy statistical routines (zero SciPy dependency) for
paired repeated-measures ablation ladders:
- Paired Wilcoxon signed-rank test (exact DP null distribution for small untied samples
  n <= 20; tie-corrected normal approximation with continuity correction otherwise),
- Holm-Bonferroni step-down family-wise error rate correction,
- Deterministic seeded bootstrap 95% confidence intervals (mean & median paired deltas),
- Non-parametric effect sizes: rank-biserial correlation (r) and Cliff's delta (delta)
  with canonical magnitude classifications.

Sign convention throughout:
All paired deltas and signed effect sizes are defined as `(candidate - baseline)` = `(y - x)`:
- Positive delta / r / Cliff's delta => candidate (y) is larger than baseline (x).
- Negative delta / r / Cliff's delta => candidate (y) is smaller than baseline (x).
"""

from __future__ import annotations

import math
from typing import Any, Dict, List, Optional, Sequence, Tuple
import numpy as np


def _filter_paired_finite(
    x: Sequence[Optional[float]],
    y: Sequence[Optional[float]],
) -> Tuple[np.ndarray, np.ndarray]:
    """Filter paired observations keeping only pairs where both values are finite floats."""
    xs: List[float] = []
    ys: List[float] = []
    for a, b in zip(x, y):
        if a is None or b is None:
            continue
        try:
            fa, fb = float(a), float(b)
        except (TypeError, ValueError):
            continue
        if math.isfinite(fa) and math.isfinite(fb):
            xs.append(fa)
            ys.append(fb)
    return np.asarray(xs, dtype=np.float64), np.asarray(ys, dtype=np.float64)


def _rank_average_ties(abs_vals: np.ndarray) -> Tuple[np.ndarray, List[int]]:
    """Compute 1-based midranks for tied values and return (ranks, tie_group_sizes)."""
    n = len(abs_vals)
    order = np.argsort(abs_vals, kind="mergesort")
    sorted_vals = abs_vals[order]
    ranks_sorted = np.empty(n, dtype=np.float64)
    tie_sizes: List[int] = []

    i = 0
    while i < n:
        j = i + 1
        while j < n and sorted_vals[j] == sorted_vals[i]:
            j += 1
        avg_rank = 0.5 * ((i + 1) + j)
        ranks_sorted[i:j] = avg_rank
        group_len = j - i
        if group_len > 1:
            tie_sizes.append(group_len)
        i = j

    ranks = np.empty(n, dtype=np.float64)
    ranks[order] = ranks_sorted
    return ranks, tie_sizes


def _exact_wilcoxon_two_sided_p(n: int, w_stat: int) -> float:
    """Exact two-sided p-value for Wilcoxon signed-rank statistic W = min(W+, W-) without ties."""
    max_sum = n * (n + 1) // 2
    dp = [0] * (max_sum + 1)
    dp[0] = 1
    running_max = 0
    for r in range(1, n + 1):
        running_max += r
        for s in range(running_max, r - 1, -1):
            dp[s] += dp[s - r]
    total_outcomes = 1 << n
    tail_count = sum(dp[: min(w_stat, max_sum) + 1])
    return min(1.0, 2.0 * (tail_count / float(total_outcomes)))


def rank_biserial_magnitude(r: float) -> str:
    """Classify rank-biserial correlation |r| magnitude (Cohen-aligned thresholds)."""
    ar = abs(float(r))
    if ar < 0.10:
        return "negligible"
    if ar < 0.30:
        return "small"
    if ar < 0.50:
        return "medium"
    return "large"


def cliffs_delta_magnitude(delta: float) -> str:
    """Classify Cliff's delta |delta| magnitude (Romano et al., 2006 thresholds)."""
    ad = abs(float(delta))
    if ad < 0.147:
        return "negligible"
    if ad < 0.330:
        return "small"
    if ad < 0.474:
        return "medium"
    return "large"


def cliffs_delta(
    x: Sequence[Optional[float]],
    y: Sequence[Optional[float]],
) -> Dict[str, Any]:
    """Compute Cliff's delta = P(Y > X) - P(Y < X) with Romano et al. magnitude label."""
    xa = np.asarray(
        [float(v) for v in x if v is not None and math.isfinite(float(v))],
        dtype=np.float64,
    )
    ya = np.asarray(
        [float(v) for v in y if v is not None and math.isfinite(float(v))],
        dtype=np.float64,
    )
    if len(xa) == 0 or len(ya) == 0:
        return {"delta": 0.0, "magnitude": "negligible", "n_x": int(len(xa)), "n_y": int(len(ya))}

    # Vectorized dominance matrix (chunked if large to keep memory bounded)
    gt_count = 0
    lt_count = 0
    chunk = 512
    for start in range(0, len(ya), chunk):
        y_blk = ya[start : start + chunk, None]
        diff = y_blk - xa[None, :]
        gt_count += int(np.sum(diff > 0.0))
        lt_count += int(np.sum(diff < 0.0))

    denom = float(len(xa) * len(ya))
    d = (gt_count - lt_count) / denom
    return {
        "delta": round(float(d), 4),
        "magnitude": cliffs_delta_magnitude(d),
        "n_x": int(len(xa)),
        "n_y": int(len(ya)),
    }


def wilcoxon_signed_rank_paired(
    x: Sequence[Optional[float]],
    y: Sequence[Optional[float]],
) -> Dict[str, Any]:
    """Perform a two-sided paired Wilcoxon signed-rank test on paired differences (y - x).

    Handles edge cases cleanly without raising:
    - Fewer than 2 finite pairs -> status='insufficient_n', p_value=1.0, rank_biserial_r=0.0
    - All paired differences equal to 0 -> status='all_ties', p_value=1.0, rank_biserial_r=0.0
    """
    xa, ya = _filter_paired_finite(x, y)
    n_paired = int(len(xa))
    if n_paired < 2:
        return {
            "status": "insufficient_n",
            "method": "none",
            "n_paired": n_paired,
            "n_nonzero": 0,
            "statistic_w": 0.0,
            "w_plus": 0.0,
            "w_minus": 0.0,
            "p_value": 1.0,
            "rank_biserial_r": 0.0,
            "rank_biserial_magnitude": "negligible",
        }

    diffs = ya - xa
    nz_mask = diffs != 0.0
    d_nz = diffs[nz_mask]
    n_nz = int(len(d_nz))
    if n_nz == 0:
        return {
            "status": "all_ties",
            "method": "none",
            "n_paired": n_paired,
            "n_nonzero": 0,
            "statistic_w": 0.0,
            "w_plus": 0.0,
            "w_minus": 0.0,
            "p_value": 1.0,
            "rank_biserial_r": 0.0,
            "rank_biserial_magnitude": "negligible",
        }

    ranks, tie_sizes = _rank_average_ties(np.abs(d_nz))
    w_plus = float(np.sum(ranks[d_nz > 0.0]))
    w_minus = float(np.sum(ranks[d_nz < 0.0]))
    w_stat = min(w_plus, w_minus)
    total_rank_sum = w_plus + w_minus
    r_rb = (w_plus - w_minus) / total_rank_sum if total_rank_sum > 0.0 else 0.0

    if n_nz <= 20 and not tie_sizes:
        p_val = _exact_wilcoxon_two_sided_p(n_nz, int(round(w_stat)))
        method = "exact"
    else:
        mu = n_nz * (n_nz + 1.0) / 4.0
        tie_corr = sum((t * t * t - t) for t in tie_sizes) / 48.0
        var = (n_nz * (n_nz + 1.0) * (2.0 * n_nz + 1.0) / 24.0) - tie_corr
        if var <= 0.0:
            p_val = 1.0
        else:
            z = (abs(w_stat - mu) - 0.5) / math.sqrt(var)
            z = max(0.0, z)
            p_val = float(math.erfc(z / math.sqrt(2.0)))
        method = "normal_approx_tie_corrected"

    return {
        "status": "ok",
        "method": method,
        "n_paired": n_paired,
        "n_nonzero": n_nz,
        "statistic_w": round(w_stat, 4),
        "w_plus": round(w_plus, 4),
        "w_minus": round(w_minus, 4),
        "p_value": round(min(1.0, max(0.0, p_val)), 6),
        "rank_biserial_r": round(float(r_rb), 4),
        "rank_biserial_magnitude": rank_biserial_magnitude(r_rb),
    }


def holm_bonferroni_adjust(p_values: Sequence[float]) -> List[float]:
    """Apply Holm-Bonferroni step-down family-wise error correction preserving original order."""
    m = len(p_values)
    if m == 0:
        return []
    indexed = sorted(
        [(idx, min(1.0, max(0.0, float(p)))) for idx, p in enumerate(p_values)],
        key=lambda item: item[1],
    )
    adjusted = [1.0] * m
    running_max = 0.0
    for rank_idx, (orig_idx, p_raw) in enumerate(indexed):
        factor = m - rank_idx
        adj_val = min(1.0, max(running_max, p_raw * factor))
        running_max = adj_val
        adjusted[orig_idx] = round(adj_val, 6)
    return adjusted


def paired_bootstrap_ci(
    x: Sequence[Optional[float]],
    y: Sequence[Optional[float]],
    n_resamples: int = 10000,
    confidence: float = 0.95,
    seed: int = 42,
) -> Dict[str, Any]:
    """Compute deterministic seeded bootstrap CIs for paired mean and median deltas (y - x)."""
    xa, ya = _filter_paired_finite(x, y)
    n = int(len(xa))
    if n == 0:
        return {
            "n_paired": 0,
            "n_resamples": int(n_resamples),
            "confidence": float(confidence),
            "seed": int(seed),
            "mean_delta": None,
            "mean_ci_lower": None,
            "mean_ci_upper": None,
            "median_delta": None,
            "median_ci_lower": None,
            "median_ci_upper": None,
        }

    diffs = ya - xa
    mean_obs = float(np.mean(diffs))
    median_obs = float(np.median(diffs))

    if n == 1 or np.all(diffs == diffs[0]):
        return {
            "n_paired": n,
            "n_resamples": int(n_resamples),
            "confidence": float(confidence),
            "seed": int(seed),
            "mean_delta": round(mean_obs, 4),
            "mean_ci_lower": round(mean_obs, 4),
            "mean_ci_upper": round(mean_obs, 4),
            "median_delta": round(median_obs, 4),
            "median_ci_lower": round(median_obs, 4),
            "median_ci_upper": round(median_obs, 4),
        }

    rng = np.random.default_rng(int(seed))
    boot_means = np.empty(n_resamples, dtype=np.float64)
    boot_medians = np.empty(n_resamples, dtype=np.float64)

    batch = 2000
    for start in range(0, n_resamples, batch):
        end = min(n_resamples, start + batch)
        k = end - start
        idx = rng.integers(0, n, size=(k, n))
        samples = diffs[idx]
        boot_means[start:end] = np.mean(samples, axis=1)
        boot_medians[start:end] = np.median(samples, axis=1)

    alpha = 1.0 - float(confidence)
    lo_pct = 100.0 * (alpha / 2.0)
    hi_pct = 100.0 * (1.0 - alpha / 2.0)

    return {
        "n_paired": n,
        "n_resamples": int(n_resamples),
        "confidence": float(confidence),
        "seed": int(seed),
        "mean_delta": round(mean_obs, 4),
        "mean_ci_lower": round(float(np.percentile(boot_means, lo_pct)), 4),
        "mean_ci_upper": round(float(np.percentile(boot_means, hi_pct)), 4),
        "median_delta": round(median_obs, 4),
        "median_ci_lower": round(float(np.percentile(boot_medians, lo_pct)), 4),
        "median_ci_upper": round(float(np.percentile(boot_medians, hi_pct)), 4),
    }


def evaluate_paired_comparison_family(
    family_name: str,
    metric_name: str,
    comparisons: Sequence[Tuple[str, str, Sequence[Optional[float]], Sequence[Optional[float]]]],
    n_resamples: int = 10000,
    confidence: float = 0.95,
    seed: int = 42,
) -> List[Dict[str, Any]]:
    """Run Wilcoxon, bootstrap 95% CIs, rank-biserial r, Cliff's delta, and Holm-Bonferroni correction."""
    rows: List[Dict[str, Any]] = []
    raw_ps: List[float] = []

    for idx, (cfg_a, cfg_b, vals_a, vals_b) in enumerate(comparisons):
        w_res = wilcoxon_signed_rank_paired(vals_a, vals_b)
        b_res = paired_bootstrap_ci(
            vals_a,
            vals_b,
            n_resamples=n_resamples,
            confidence=confidence,
            seed=int(seed) + idx * 17,
        )
        c_res = cliffs_delta(vals_a, vals_b)
        raw_ps.append(float(w_res["p_value"]))
        rows.append({
            "family": family_name,
            "metric": metric_name,
            "config_a": cfg_a,
            "config_b": cfg_b,
            "comparison": f"{cfg_a}->{cfg_b}",
            "n_paired": w_res["n_paired"],
            "n_nonzero": w_res["n_nonzero"],
            "status": w_res["status"],
            "wilcoxon_method": w_res["method"],
            "statistic_w": w_res["statistic_w"],
            "p_value_raw": w_res["p_value"],
            "p_value_holm": 1.0,  # filled below
            "significant_holm_0_05": False,  # filled below
            "mean_delta": b_res["mean_delta"],
            "mean_ci_lower": b_res["mean_ci_lower"],
            "mean_ci_upper": b_res["mean_ci_upper"],
            "median_delta": b_res["median_delta"],
            "median_ci_lower": b_res["median_ci_lower"],
            "median_ci_upper": b_res["median_ci_upper"],
            "rank_biserial_r": w_res["rank_biserial_r"],
            "rank_biserial_magnitude": w_res["rank_biserial_magnitude"],
            "cliffs_delta": c_res["delta"],
            "cliffs_magnitude": c_res["magnitude"],
        })

    adj_ps = holm_bonferroni_adjust(raw_ps)
    for row, p_adj in zip(rows, adj_ps):
        row["p_value_holm"] = p_adj
        row["significant_holm_0_05"] = (row["status"] == "ok" and p_adj < 0.05)

    return rows
