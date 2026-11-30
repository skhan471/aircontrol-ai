# AirControl AI — Milestone 8: 6-Configuration Ablation Ladder Report

**Generated:** 2026-11-29 13:36:00 UTC | **Seed:** `42` (`10,000` bootstrap resamples)  
**Evidence Type:** `OFFLINE_OPEN_LOOP_REPLAY_ABLATION`

> [!NOTE]
> OFFLINE OPEN-LOOP REPLAY ABLATION: Metrics below evaluate identical recorded hand landmark trajectories replayed deterministically across C1-C6 without closed-loop human visual feedback. Closed-loop Fitts' acquisition speed/completion gains require live interactive A/B sessions.

## 1. Immutable Input Provenance

- **Frozen Candidate 3 SHA-256:** `90eff236320be5f5ae0caebdcb5bbec8e7b9d963c33a77db744e16f3ea4f7a60` (`VERIFIED`)
- **Calibration File:** `reachability_calibration_run3.json` (SHA-256 `0256e1e0ff2ebecc92be37658897f704950ba08b3eb5c69af13fc1a74997b8ed`)

| Session File | Recorded Preset | Frames (Tracked) | Duration | Paired Units | SHA-256 (Prefix) |
| :--- | :---: | :---: | :---: | :---: | :---: |
| `session_physical_m3_pinch_aware_A.jsonl` | `m3_pinch_aware` | `3,612` (`3,054`) | `336.4 s` | `38` (trial) | `e78cb11441dc...` |
| `session_physical_m3_pinch_aware_B.jsonl` | `m3_pinch_aware` | `4,324` (`4,105`) | `308.6 s` | `39` (trial) | `4c6bc83a22c1...` |
| `session_physical_m6_phase2_ab_rule_seed42_20261128_142517.jsonl` | `m4_calibrated` | `11,394` (`9,532`) | `742.3 s` | `39` (trial) | `f38195d4e153...` |
| `session_physical_m6_phase2_ab_canary_seed42_20261128_144543.jsonl` | `m4_calibrated` | `3,192` (`3,157`) | `196.5 s` | `39` (trial) | `368c4f9f02ad...` |

## 2. 6-Configuration Ablation Ladder Summary (`C1`–`C6`)

| Cfg | Preset / Mode | Stat. Jitter RMS (px) | Jitter Energy (px/fr^2) | Path Eff. | Click Offset (px) | Clicks (Ret. %) | Drag Int. | Non-Click/Transit False | VETO / Remap | OS Stuck / Unauth | Clf / Ovh (ms) |
| :---: | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **C1** | `baseline_raw` / `rule` | `69.83` | `29.08` | `0.365` | `105.18` | `207` (`100.0%`) | `0` | `48` | `0` / `0` | `0` / `0` | `— (0.541 wall)` |
| **C2** | `m3_fixed` / `rule` | `56.79` | `8.16` | `0.535` | `28.32` | `142` (`100.0%`) | `0` | `27` | `0` / `0` | `0` / `0` | `— (0.649 wall)` |
| **C3** | `m3_one_euro` / `rule` | `57.63` | `10.46` | `0.513` | `33.62` | `142` (`100.0%`) | `0` | `27` | `0` / `0` | `0` / `0` | `— (0.580 wall)` |
| **C4** | `m3_pinch_aware` / `rule` | `57.58` | `10.98` | `0.527` | `20.72` | `142` (`100.0%`) | `0` | `27` | `0` / `0` | `0` / `0` | `— (0.605 wall)` |
| **C5** | `m4_calibrated` / `rule` | `60.06` | `11.72` | `0.548` | `10.17` | `255` (`100.0%`) | `0` | `38` | `0` / `0` | `0` / `0` | `— (0.863 wall)` |
| **C6** | `m4_calibrated` / `learned_canary` | `60.06` | `11.71` | `0.548` | `9.85` | `254` (`99.6%`) | `0` | `38` | `1` / `1434` | `0` / `0` | `0.0091 / 0.0280` |

## 3. Adjacent Ladder Paired Statistics (Wilcoxon + Holm-Bonferroni)

| Metric | Pair | N | Mean Delta (95% Bootstrap CI) | Median Delta | p (Raw) | p (Holm) | Rank-Biserial r | Cliff's delta | Status |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| Stationary Jitter RMS (px) | `C1->C2` | `44` | `-13.048 [-22.631, -4.699]` | `-0.945` | `0.0006` | `0.0032` | `-0.592` (large) | `-0.194` (small) | **SIG** |
| Stationary Jitter RMS (px) | `C2->C3` | `44` | `+0.845 [-0.279, +2.189]` | `-0.150` | `0.2022` | `0.6065` | `-0.227` (small) | `-0.096` (negligible) | ok |
| Stationary Jitter RMS (px) | `C3->C4` | `44` | `-0.050 [-0.222, +0.080]` | `+0.000` | `0.5905` | `1.0000` | `-0.126` (small) | `-0.028` (negligible) | ok |
| Stationary Jitter RMS (px) | `C4->C5` | `44` | `+2.482 [+1.200, +4.030]` | `+0.213` | `0.0023` | `0.0092` | `+0.535` (large) | `+0.055` (negligible) | **SIG** |
| Stationary Jitter RMS (px) | `C5->C6` | `44` | `+0.000 [+0.000, +0.000]` | `+0.000` | `1.0000` | `1.0000` | `+0.000` (negligible) | `+0.000` (negligible) | all_ties |
| Jitter Energy (px/fr^2) | `C1->C2` | `153` | `-20.919 [-24.954, -17.346]` | `-13.609` | `0.0000` | `0.0000` | `-1.000` (large) | `-0.815` (large) | **SIG** |
| Jitter Energy (px/fr^2) | `C2->C3` | `153` | `+2.304 [+1.892, +2.823]` | `+1.852` | `0.0000` | `0.0000` | `+0.974` (large) | `+0.252` (small) | **SIG** |
| Jitter Energy (px/fr^2) | `C3->C4` | `153` | `+0.516 [+0.087, +1.103]` | `+0.000` | `0.7531` | `1.0000` | `+0.032` (negligible) | `+0.031` (negligible) | ok |
| Jitter Energy (px/fr^2) | `C4->C5` | `153` | `+0.742 [-0.146, +1.448]` | `+0.743` | `0.0000` | `0.0000` | `+0.714` (large) | `+0.108` (negligible) | **SIG** |
| Jitter Energy (px/fr^2) | `C5->C6` | `153` | `-0.011 [-0.032, +0.000]` | `+0.000` | `1.0000` | `1.0000` | `-1.000` (large) | `-0.001` (negligible) | ok |
| Path Efficiency (0-1) | `C1->C2` | `150` | `+0.167 [+0.145, +0.189]` | `+0.155` | `0.0000` | `0.0000` | `+0.958` (large) | `+0.346` (medium) | **SIG** |
| Path Efficiency (0-1) | `C2->C3` | `150` | `-0.024 [-0.030, -0.019]` | `-0.020` | `0.0000` | `0.0000` | `-0.834` (large) | `-0.054` (negligible) | **SIG** |
| Path Efficiency (0-1) | `C3->C4` | `150` | `+0.016 [+0.007, +0.025]` | `+0.003` | `0.0000` | `0.0000` | `+0.703` (large) | `+0.034` (negligible) | **SIG** |
| Path Efficiency (0-1) | `C4->C5` | `149` | `+0.020 [+0.011, +0.030]` | `+0.011` | `0.0000` | `0.0000` | `+0.516` (large) | `+0.051` (negligible) | **SIG** |
| Path Efficiency (0-1) | `C5->C6` | `149` | `-0.000 [-0.000, +0.000]` | `+0.000` | `1.0000` | `1.0000` | `-1.000` (large) | `-0.000` (negligible) | ok |
| Pinch-Onset Click Offset (px) | `C1->C2` | `85` | `-78.809 [-98.264, -61.680]` | `-57.748` | `0.0000` | `0.0000` | `-0.982` (large) | `-0.677` (large) | **SIG** |
| Pinch-Onset Click Offset (px) | `C2->C3` | `85` | `+5.304 [+1.580, +9.737]` | `+0.215` | `0.1880` | `0.3760` | `+0.170` (small) | `-0.008` (negligible) | ok |
| Pinch-Onset Click Offset (px) | `C3->C4` | `85` | `-12.903 [-18.900, -7.782]` | `-3.602` | `0.0000` | `0.0000` | `-0.912` (large) | `-0.176` (small) | **SIG** |
| Pinch-Onset Click Offset (px) | `C4->C5` | `79` | `-4.615 [-9.975, +1.607]` | `-6.708` | `0.0000` | `0.0000` | `-0.618` (large) | `-0.733` (large) | **SIG** |
| Pinch-Onset Click Offset (px) | `C5->C6` | `138` | `-0.319 [-0.957, +0.000]` | `+0.000` | `1.0000` | `1.0000` | `-1.000` (large) | `-0.011` (negligible) | ok |
| Non-Click / Transit False Clicks | `C1->C2` | `155` | `-0.136 [-0.310, -0.019]` | `+0.000` | `0.0355` | `0.1421` | `-1.000` (large) | `-0.002` (negligible) | ok |
| Non-Click / Transit False Clicks | `C2->C3` | `155` | `+0.000 [+0.000, +0.000]` | `+0.000` | `1.0000` | `1.0000` | `+0.000` (negligible) | `+0.000` (negligible) | all_ties |
| Non-Click / Transit False Clicks | `C3->C4` | `155` | `+0.000 [+0.000, +0.000]` | `+0.000` | `1.0000` | `1.0000` | `+0.000` (negligible) | `+0.000` (negligible) | all_ties |
| Non-Click / Transit False Clicks | `C4->C5` | `155` | `+0.071 [+0.026, +0.123]` | `+0.000` | `0.0052` | `0.0258` | `+0.846` (large) | `+0.026` (negligible) | **SIG** |
| Non-Click / Transit False Clicks | `C5->C6` | `155` | `+0.000 [+0.000, +0.000]` | `+0.000` | `1.0000` | `1.0000` | `+0.000` (negligible) | `+0.000` (negligible) | all_ties |

## 4. Anchor Paired Comparisons (C1->C4, C1->C6, C4->C6)

| Metric | Pair | N | Mean Delta (95% Bootstrap CI) | Median Delta | p (Raw) | p (Holm) | Rank-Biserial r | Cliff's delta | Status |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| Stationary Jitter RMS (px) | `C1->C4` | `44` | `-12.254 [-20.933, -4.986]` | `-1.517` | `0.0000` | `0.0000` | `-0.790` (large) | `-0.287` (small) | **SIG** |
| Stationary Jitter RMS (px) | `C1->C6` | `44` | `-9.771 [-17.500, -3.388]` | `-1.337` | `0.0002` | `0.0005` | `-0.638` (large) | `-0.235` (small) | **SIG** |
| Stationary Jitter RMS (px) | `C4->C6` | `44` | `+2.482 [+1.178, +4.014]` | `+0.213` | `0.0023` | `0.0023` | `+0.535` (large) | `+0.055` (negligible) | **SIG** |
| Jitter Energy (px/fr^2) | `C1->C4` | `153` | `-18.099 [-21.745, -14.800]` | `-10.918` | `0.0000` | `0.0000` | `-0.989` (large) | `-0.681` (large) | **SIG** |
| Jitter Energy (px/fr^2) | `C1->C6` | `153` | `-17.368 [-21.343, -14.004]` | `-10.093` | `0.0000` | `0.0000` | `-0.998` (large) | `-0.621` (large) | **SIG** |
| Jitter Energy (px/fr^2) | `C4->C6` | `153` | `+0.731 [-0.162, +1.443]` | `+0.743` | `0.0000` | `0.0000` | `+0.714` (large) | `+0.107` (negligible) | **SIG** |
| Path Efficiency (0-1) | `C1->C4` | `150` | `+0.159 [+0.136, +0.182]` | `+0.158` | `0.0000` | `0.0000` | `+0.929` (large) | `+0.334` (medium) | **SIG** |
| Path Efficiency (0-1) | `C1->C6` | `149` | `+0.178 [+0.152, +0.204]` | `+0.161` | `0.0000` | `0.0000` | `+0.941` (large) | `+0.369` (medium) | **SIG** |
| Path Efficiency (0-1) | `C4->C6` | `149` | `+0.020 [+0.011, +0.030]` | `+0.011` | `0.0000` | `0.0000` | `+0.516` (large) | `+0.051` (negligible) | **SIG** |
| Pinch-Onset Click Offset (px) | `C1->C4` | `85` | `-86.409 [-107.050, -68.669]` | `-61.828` | `0.0000` | `0.0000` | `-1.000` (large) | `-0.764` (large) | **SIG** |
| Pinch-Onset Click Offset (px) | `C1->C6` | `80` | `-93.088 [-111.705, -76.546]` | `-80.540` | `0.0000` | `0.0000` | `-0.986` (large) | `-0.898` (large) | **SIG** |
| Pinch-Onset Click Offset (px) | `C4->C6` | `79` | `-5.172 [-10.974, +1.224]` | `-6.708` | `0.0000` | `0.0000` | `-0.621` (large) | `-0.745` (large) | **SIG** |
| Non-Click / Transit False Clicks | `C1->C4` | `155` | `-0.136 [-0.303, -0.026]` | `+0.000` | `0.0355` | `0.0710` | `-1.000` (large) | `-0.002` (negligible) | ok |
| Non-Click / Transit False Clicks | `C1->C6` | `155` | `-0.065 [-0.232, +0.052]` | `+0.000` | `0.7740` | `0.7740` | `-0.099` (negligible) | `+0.023` (negligible) | ok |
| Non-Click / Transit False Clicks | `C4->C6` | `155` | `+0.071 [+0.026, +0.123]` | `+0.000` | `0.0052` | `0.0155` | `+0.846` (large) | `+0.026` (negligible) | **SIG** |
