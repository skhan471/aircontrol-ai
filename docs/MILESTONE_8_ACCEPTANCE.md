# AirControl AI — Milestone 8: 6-Configuration Ablation & Multi-Participant Statistical Evaluation Acceptance Report

**Project:** AirControl AI — Touchless Air-Mouse for Windows  
**Milestone:** 8 (Deterministic 6-Configuration Ablation Ladder, Non-Parametric Statistical Engine, Counterbalanced Multi-Participant Study Protocol & Cohort Aggregator)  
**Date:** 2026-11-29  
**Author:** Antigravity Autonomous Pair Programmer  
**Formal Closure Verdict:** **`ACCEPTED — PROTOCOL & BASELINE ABLATION VERIFIED`** *(2/2 Milestone 8 Steps Complete: Step 8.1 6-Config Ablation & Statistical Engine verified on 4 real physical benchmark sessions [`22,522` frames, `155` paired units, `-90.6%` pinch-onset click offset `C1→C6`, `p_Holm < 0.0001`]; Step 8.2 Counterbalanced Zero-PII Study Protocol, Manifest Generator & Cohort Aggregator verified end-to-end on a 100%-complete synthetic 6-participant multi-condition cohort [`36/36` cells, `0` OS stuck buttons]; `419/419` `pytest` green; `2/2` Frozen M3 Baselines `100.0%` `--strict` PASS; Zero Safety or Default Regressions)*

> [!IMPORTANT]
> **Formal Milestone 8 Closure & Scientific Transparency Statement:**  
> All Milestone 8 software, statistical, reproducibility, and baseline physical ablation deliverables are implemented and formally verified on Windows 11 with zero regressions to Milestones 1–7:
> - **Evidence Separation:** Offline open-loop replay ablation metrics (`OFFLINE_OPEN_LOOP_REPLAY_ABLATION`) are explicitly labeled and separated from closed-loop live human-in-the-loop metrics across every JSON, CSV, Markdown, LaTeX, and HTML artifact.
> - **Optional External Human Recruitment:** External multi-participant human data collection (`P01`–`P08`, 2 separate days, 3 lighting conditions, 2 speeds) is turnkey-ready via [`docs/MILESTONE_8_STUDY_PROTOCOL.md`](file:///d:/Ms%20Data%20Science%20files/projects/aircontrol-ai/docs/MILESTONE_8_STUDY_PROTOCOL.md) and [`scripts/run_m8_cohort.py`](file:///d:/Ms%20Data%20Science%20files/projects/aircontrol-ai/scripts/run_m8_cohort.py), and is tracked as an optional future human-subjects study phase rather than a software engineering blocker for Milestone 9.
> - **Frozen Safety & Default Invariants Intact:** `AppConfig().intent.enabled == False`, `mode == "rule"`, `shadow_mode == False`; [`models/learned_intent_candidate3.json`](file:///d:/Ms%20Data%20Science%20files/projects/aircontrol-ai/models/learned_intent_candidate3.json) remains byte-identical (`2,193` bytes, SHA-256 `90eff236320be5f5ae0caebdcb5bbec8e7b9d963c33a77db744e16f3ea4f7a60`).

---

## 1. Milestone 8 Deliverables Summary

### Step 8.1 — Deterministic 6-Configuration Ablation Ladder & Non-Parametric Statistical Engine
- **Pure-NumPy Non-Parametric Statistics ([`aircontrol/evaluation/statistics_m8.py`](file:///d:/Ms%20Data%20Science%20files/projects/aircontrol-ai/aircontrol/evaluation/statistics_m8.py)):**
  - Zero-`scipy` statistical engine implementing exact two-sided paired Wilcoxon signed-rank tests (exact dynamic-programming null distribution for untied `n <= 20`; tie-corrected continuity-corrected normal approximation otherwise), Holm-Bonferroni step-down family-wise correction, deterministic seeded bootstrap 95% CIs (`10,000` resamples, `seed = 42`), rank-biserial correlation `r`, and Cliff's delta `δ` with canonical magnitude labels.
  - Cleanly handles edge cases (`all_ties`, `insufficient_n`, `NaN`/`None` filtering) without crashing.
- **6-Configuration Ablation Ladder Engine & 5-Format Exporters ([`aircontrol/evaluation/ablation_m8.py`](file:///d:/Ms%20Data%20Science%20files/projects/aircontrol-ai/aircontrol/evaluation/ablation_m8.py), [`scripts/run_m8_ablation.py`](file:///d:/Ms%20Data%20Science%20files/projects/aircontrol-ai/scripts/run_m8_ablation.py)):**
  - Deterministically replays identical recorded `.jsonl` landmark streams through the production `DeterministicReplayer` across `C1` (`baseline_raw/rule`), `C2` (`m3_fixed/rule`), `C3` (`m3_one_euro/rule`), `C4` (`m3_pinch_aware/rule`), `C5` (`m4_calibrated/rule`), and `C6` (`m4_calibrated/learned_canary` + frozen Candidate 3).
  - Exports **5 publication formats (7 files)**: structured `JSON`, tidy `CSV`s (`_summary`, `_units`, `_stats`), GitHub-flavored `Markdown`, IEEE `booktabs` `LaTeX` (single-pass special-character escaping), and self-contained offline `HTML` (`@media print`, zero external URLs, strict HTML escaping).

### Step 8.2 — Counterbalanced Study Protocol, Zero-PII Manifest Generator & Cohort Aggregator
- **Study Protocol & Counterbalancing Engine ([`aircontrol/evaluation/study_protocol_m8.py`](file:///d:/Ms%20Data%20Science%20files/projects/aircontrol-ai/aircontrol/evaluation/study_protocol_m8.py), [`docs/MILESTONE_8_STUDY_PROTOCOL.md`](file:///d:/Ms%20Data%20Science%20files/projects/aircontrol-ai/docs/MILESTONE_8_STUDY_PROTOCOL.md)):**
  - Generates deterministic balanced Latin-square schedules for `N ∈ [5, 8]` participants (`default N = 6`, `36` cells across `2` separate-day sessions, `3` lighting levels, `2` movement speeds, and counterbalanced `rule` vs. `learned_canary` arm orders).
  - For `N = 6`, achieves **exact mathematical balance across every 1-way and 2-way marginal**: `12/12/12` lighting (`2/2/2` at every session-block position), `18/18` speed (`9/9` per session), `18/18` arm order (`9/9` per session, `3/3` inside every `(lighting, speed)` cell), and `6` unique `(lighting, speed)` cells per participant.
  - Enforces **Zero PII** via Pydantic `ConfigDict(extra="forbid")` and strict `^P\d{2}$` participant ID validation, and embeds exact pre-built CLI commands (`--ignore-user-settings`, `--require-ac-perf`, manual DirectShow `--exposure` locking, `--queue-size 3`, `--calibration-file`).
  - Reference 6-participant template generated at [`reports/m8_study/study_manifest_6p_template.json`](file:///d:/Ms%20Data%20Science%20files/projects/aircontrol-ai/reports/m8_study/study_manifest_6p_template.json) (`81,681 B`).
- **Multi-Participant Cohort Aggregator & CLI ([`aircontrol/evaluation/cohort_m8.py`](file:///d:/Ms%20Data%20Science%20files/projects/aircontrol-ai/aircontrol/evaluation/cohort_m8.py), [`scripts/run_m8_cohort.py`](file:///d:/Ms%20Data%20Science%20files/projects/aircontrol-ai/scripts/run_m8_cohort.py)):**
  - Ingests complete or partial manifests, verifies immutable SHA-256 provenance, audits hardware/protocol quality (Capture FPS `< 25 FPS` DirectShow auto-exposure flags, Gate 7 drop-rate `> 5%` warnings, missing/excluded/corrupt cells, OS button safety invariant), aggregates **participant-level primary statistics** (preventing pseudo-replication) alongside **unit-level sensitivity checks** and **stratified Lighting & Speed breakdowns**, and exports all 5 formats (`JSON`, `4` tidy `CSV`s, `Markdown`, IEEE `booktabs` `.tex`, offline `HTML`).

---

## 2. Verified Physical 6-Configuration Baseline Ablation (`reports/m8_ablation_baseline/`)

Executed across **4 verified 39-trial physical benchmark sessions** (`session_physical_m3_pinch_aware_A.jsonl`, `session_physical_m3_pinch_aware_B.jsonl`, `session_physical_m6_phase2_ab_rule_seed42_20261128_142517.jsonl`, `session_physical_m6_phase2_ab_canary_seed42_20261128_144543.jsonl` — **`22,522` frames**, **`155` paired trial units**, [`reachability_calibration_run3.json`](file:///d:/Ms%20Data%20Science%20files/projects/aircontrol-ai/configs/reachability_calibration_run3.json), `seed = 42`, `10,000` bootstrap resamples; evidence type: **`OFFLINE_OPEN_LOOP_REPLAY_ABLATION`**):

| Cfg | Preset / Mode | Stat. Jitter RMS (px) | Jitter Energy (`px/fr²`) | Path Eff. | Click Offset (px) | Clicks (Ret. %) | Non-Click False | VETO / Remap | OS Stuck / Unauth | Clf / Ovh (ms) |
| :---: | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **C1** | `baseline_raw` / `rule` | `69.83` | `29.08` | `0.365` | `105.18` | `207` (`100.0%`) | `48` | `0 / 0` | `0 / 0` | — (`0.541` wall) |
| **C2** | `m3_fixed` / `rule` | `56.79` | `8.16` | `0.535` | `28.32` | `142` (`100.0%`) | `27` | `0 / 0` | `0 / 0` | — (`0.649` wall) |
| **C3** | `m3_one_euro` / `rule` | `57.63` | `10.46` | `0.513` | `33.62` | `142` (`100.0%`) | `27` | `0 / 0` | `0 / 0` | — (`0.580` wall) |
| **C4** | `m3_pinch_aware` / `rule` | `57.58` | `10.98` | `0.527` | `20.72` | `142` (`100.0%`) | `27` | `0 / 0` | `0 / 0` | — (`0.605` wall) |
| **C5** | `m4_calibrated` / `rule` | `60.06` | `11.72` | `0.548` | `10.17` | `255` (`100.0%`) | `38` | `0 / 0` | `0 / 0` | — (`0.863` wall) |
| **C6** | `m4_calibrated` / `learned_canary` | `60.06` | `11.71` | `0.548` | **`9.85`** | `254` (`99.6%`) | `38` | `1 / 1434` | **`0 / 0`** | `0.0091 / 0.0280` |

### Key Anchor Statistical Results (Paired Wilcoxon + Holm-Bonferroni, `seed = 42`)
- **Pinch-Onset Click Offset (`-90.6%` overall `C1 → C6`):**
  - `C1 → C4` (`N = 85`): Mean Δ = `-86.41 px` (`[-107.05, -68.67]`), `p_Holm < 0.0001`, `r_rb = -1.000` (large), Cliff's `δ = -0.764` (large).
  - `C1 → C6` (`N = 80`): Mean Δ = `-93.09 px` (`[-111.71, -76.55]`), `p_Holm < 0.0001`, `r_rb = -0.986` (large), Cliff's `δ = -0.898` (large).
  - `C4 → C6` (`N = 79`): Mean Δ = `-5.17 px` (Median Δ = `-6.71 px`), `p_Holm < 0.0001`, `r_rb = -0.621` (large), Cliff's `δ = -0.745` (large).
- **Jitter Energy:** `C1 → C4` Mean Δ = `-18.10 px/fr²` (`p_Holm < 0.0001`, `r_rb = -0.989`); `C1 → C6` Mean Δ = `-17.37 px/fr²` (`p_Holm < 0.0001`, `r_rb = -0.998`, Cliff's `δ = -0.621`).
- **Path Efficiency:** `C1 → C6` Mean Δ = `+0.178` (`[+0.152, +0.204]`, `p_Holm < 0.0001`, `r_rb = +0.941`, Cliff's `δ = +0.369`); `C4 → C6` Mean Δ = `+0.020` (`p_Holm < 0.0001`, `r_rb = +0.516`).
- **Canary Overhead & Trade-Off Transparency:** `C5 → C6` adds exact `0.000 px` jitter penalty (`all_ties`), `0` drag interruptions, `0` stuck/unauthorized OS buttons, `1` live `VETO_CLICK`, and `1,434` Active-Closing `static_hover_remapped` frames at `0.0280 ms/frame` total arbiter overhead (`0.0091 ms` classifier). Reachability scale expansion in `m4_calibrated` introduces a modest `+2.48 px` open-loop stationary RMS delta vs. uncalibrated `C4` (`Cliff's δ = +0.055`, negligible) and higher pinch sensitivity (`0.42` vs `0.33`), transparently documented in [`m8_ablation_baseline.md`](file:///d:/Ms%20Data%20Science%20files/projects/aircontrol-ai/reports/m8_ablation_baseline/m8_ablation_baseline.md).

**Exported Baseline Artifacts:** [`m8_ablation_baseline.json`](file:///d:/Ms%20Data%20Science%20files/projects/aircontrol-ai/reports/m8_ablation_baseline/m8_ablation_baseline.json) · [`_summary.csv`](file:///d:/Ms%20Data%20Science%20files/projects/aircontrol-ai/reports/m8_ablation_baseline/m8_ablation_baseline_summary.csv) · [`_units.csv`](file:///d:/Ms%20Data%20Science%20files/projects/aircontrol-ai/reports/m8_ablation_baseline/m8_ablation_baseline_units.csv) · [`_stats.csv`](file:///d:/Ms%20Data%20Science%20files/projects/aircontrol-ai/reports/m8_ablation_baseline/m8_ablation_baseline_stats.csv) · [`.md`](file:///d:/Ms%20Data%20Science%20files/projects/aircontrol-ai/reports/m8_ablation_baseline/m8_ablation_baseline.md) · [`.tex`](file:///d:/Ms%20Data%20Science%20files/projects/aircontrol-ai/reports/m8_ablation_baseline/m8_ablation_baseline.tex) · [`.html`](file:///d:/Ms%20Data%20Science%20files/projects/aircontrol-ai/reports/m8_ablation_baseline/m8_ablation_baseline.html).

---

## 3. Automated Test, Synthetic 6-Participant Cohort & Baseline Verification Scorecard

| Verification Check | Observed Result | Verdict |
| :--- | :--- | :---: |
| **Step 8.1 Unit Tests (`tests/test_ablation_m8.py`)** | `8 passed` (`0` failed) — exact DP & normal Wilcoxon, Holm-Bonferroni, bootstrap determinism, `C1`–`C6` replay, 5-format export & LaTeX/HTML escaping | **PASS** |
| **Step 8.2 Unit & Synthetic 6-P Cohort Tests (`tests/test_cohort_m8.py`)** | `5 passed` (`0` failed) — exact `N=6` Latin-square balance (`36/36` cells), zero-PII enforcement, SHA-mismatch/missing/auto-exposure/Gate 7 auditing, full 6-participant (`P01`–`P06`) multi-condition dry run exporting all 8 files with `N=6` participant-level stats & `0` stuck OS buttons | **PASS** |
| **Combined Targeted M8 Suite** | `13 passed in 13.85 s` (`0` failed) | **PASS** |
| **Full Regression Suite (`pytest -q`)** | **`419 passed, 6 deselected, 0 failed`** (`589.01 s`, exit `0`) | **PASS** |
| **Frozen M3 Baseline A (`--strict` replay)** | `3,612 / 3,612 (100.0%)` Gesture & Cursor match (`rc = 0`) | **PASS** |
| **Frozen M3 Baseline B (`--strict` replay)** | `4,324 / 4,324 (100.0%)` Gesture & Cursor match (`rc = 0`) | **PASS** |
| **Frozen Guardrails Check** | `AppConfig().intent == (False, "rule", False)`; Candidate 3 `2,193 B` exact SHA-256 match | **PASS** |
| **CLI Template Manifest Generation (`--init-manifest`)** | `reports/m8_study/study_manifest_6p_template.json` (`81,681 B`, `36` balanced cells, `zero_pii=True`, `rc = 0`) | **PASS** |

---

## 4. Handoff to Milestone 9 (Release Engineering, CI Quality Gates & Documentation)

Milestone 8 is formally **CLOSED (`ACCEPTED — PROTOCOL & BASELINE ABLATION VERIFIED`)**. Milestone 9 is now **ACTIVE**:

1. **Step 9.1 (Immediate Next Step):** Configure and run `ruff` linting, `mypy` static type checking, and a reproducible GitHub Actions CI workflow (`.github/workflows/ci.yml`) executing lint, type-check, and headless unit tests on push/PR.
2. **Step 9.2:** Author the end-user **User Setup & Operations Guide** (`docs/USER_GUIDE.md`) and consolidated repository quick-start documentation.
3. **Step 9.3:** Produce final **Release Candidate (`v1.0.0-rc1`)** packaging checksum manifest, final verification sweep, and optional `v1.1` roadmap handoff.
