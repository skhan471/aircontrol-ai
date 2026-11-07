# AirControl AI — Milestone 5 Offline Acceptance Report

**Project:** AirControl AI — Touchless Air-Mouse for Windows  
**Milestone:** 5 (Learned Intent Recognition Engine — Offline Acceptance Stage)  
**Date:** 2026-11-07  
**Evaluator:** Antigravity Autonomous Pair Programmer  
**Milestone Status:** **`PASS — OFFLINE ACCEPTANCE`**  
*(Learned Macro-F1 `0.4479` strictly exceeded Rule-Based Macro-F1 `0.4156` by `+0.0323`. Learned false `GESTURE_TRANSITION` rate during `MOVING` frames was `4.86%` [60/1,235], decisively outperforming the rule baseline's `6.07%` and satisfying the pre-registered `10.0%` safety ceiling. All 39 trials completed in sequence without tracking aborts. Runtime production integration remains strictly **`DISABLED`** under `config.intent.enabled = False`.)*

---

## 1. Executive Summary

Following corrective development, distractor kinematic gating, and pre-confirmation integrity auditing (Commit [`0aa61f7`](file:///d:/Ms%20Data%20Science%20files/projects/aircontrol-ai)), an untouched prospective physical confirmation session was conducted using `task_seed = 46`: [`logs/session_physical_m5_confirmation_B_03_01.jsonl`](file:///d:/Ms%20Data%20Science%20files/projects/aircontrol-ai/logs/session_physical_m5_confirmation_B_03_01.jsonl).

Evaluation was executed against the frozen Candidate 3 model [`models/learned_intent_candidate3.json`](file:///d:/Ms%20Data%20Science%20files/projects/aircontrol-ai/models/learned_intent_candidate3.json) using the fail-closed evaluation script [`scripts/evaluate_m5_confirmation.py`](file:///d:/Ms%20Data%20Science%20files/projects/aircontrol-ai/scripts/evaluate_m5_confirmation.py).

```
================================================================================
          AIRCONTROL AI — MILESTONE 5 PROSPECTIVE CONFIRMATION REPORT          
================================================================================
Confirmation Verdict:   PASS
Verdict Justification:  Learned Macro-F1 (0.4479) strictly exceeded Rule-Based Macro-F1 (0.4156).
                        Learned false transition rate on MOVING (4.86%) satisfies <= 10.0% ceiling.
Confirmation Session:   logs\session_physical_m5_confirmation_B_03_01.jsonl
Frozen Model Path:      models\learned_intent_candidate3.json
Model SHA-256 Digest:   90eff236320be5f5ae0caebdcb5bbec8e7b9d963c33a77db744e16f3ea4f7a60
Total Completed Trials: 39 / 39 (EXPECTED_ALL_TRIAL_IDS)
Total Qualifying Frames: 2115

--- GROUND-TRUTH CLASS COUNTS ---
  STATIONARY          :   771 ( 36.5%)
  MOVING              :  1235 ( 58.4%)
  GESTURE_TRANSITION  :   109 (  5.2%)

--- CONFUSION MATRIX: LEARNED MODEL ---
                              STATIONARY              MOVING  GESTURE_TRANSITION
  STATIONARY          :                255                 462                  54  (Total: 771)
  MOVING              :                375                 800                  60  (Total: 1235)
  GESTURE_TRANSITION  :                 49                  12                  48  (Total: 109)

--- CONFUSION MATRIX: RULE-BASED BASELINE ---
                              STATIONARY              MOVING  GESTURE_TRANSITION
  STATIONARY          :                321                 404                  46  (Total: 771)
  MOVING              :                352                 808                  75  (Total: 1235)
  GESTURE_TRANSITION  :                 80                   8                  21  (Total: 109)

--- PER-CLASS PERFORMANCE COMPARISON ---
  Class                Rule Prec  Learned Prec Rule Rec   Learned Rec  Rule F1    Learned F1
  ----------------------------------------------------------------------------------------
  STATIONARY           0.4263     0.3756       0.4163     0.3307       0.4213     0.3517    
  MOVING               0.6623     0.6279       0.6543     0.6478       0.6582     0.6377    
  GESTURE_TRANSITION   0.1479     0.2963       0.1927     0.4404       0.1673     0.3542    
  ----------------------------------------------------------------------------------------
  Macro-F1                                                             0.4156     0.4479     (Delta: +0.0323)

--- TRANSIT SAFETY AUDIT (MOVING Frames) ---
  Total Moving Ground-Truth Frames: 1235
  Learned False Transitions:       60 (4.86%)
  Rule-Based False Transitions:     75 (6.07%)
================================================================================
```

---

## 2. Session Provenance & Metadata Verification

The confirmation session was recorded using the live physical camera pipeline with full 39-trial execution across all 5 interaction phases:

| Attribute | Expected Value | Observed Session Value | Verification Status |
| :--- | :--- | :--- | :---: |
| **Session File** | `logs/session_physical_m5_confirmation_B_03_01.jsonl` | `logs/session_physical_m5_confirmation_B_03_01.jsonl` | **PASS** |
| **Session Header Type** | `session_header` | `session_header` | **PASS** |
| **Source** | `camera` | `camera` | **PASS** |
| **Session Tag** | `session_B` | `session_B` | **PASS** |
| **Holdout Role** | `held_out_evaluation` | `held_out_evaluation` | **PASS** |
| **Task Mode** | `ALL` | `ALL` | **PASS** |
| **Task Seed** | `46` | `46` | **PASS** |
| **Preset** | `m4_calibrated` | `m4_calibrated` | **PASS** |
| **Calibration File** | `configs/reachability_calibration_run3.json` | Loaded & Validated | **PASS** |
| **Platform / Python** | Windows 11 / Python 3.14.3 | Windows 11 / Python 3.14.3 | **PASS** |
| **Total Completed Trials** | Exactly 39 | 39 | **PASS** |
| **Trial Sequence** | `EXPECTED_ALL_TRIAL_IDS` [0..38] | Validated monotonically | **PASS** |
| **Qualifying Frames** | $\ge 1,000$ | 2,115 | **PASS** |
| **Label Provenance** | `human_task_protocol` | `human_task_protocol` | **PASS** |

---

## 3. Reconciled Metrics & Mathematical Proof

All qualifying frames satisfied the ground-truth provenance policy (admitting `GESTURE_TRANSITION` only when `selection_outcome != "MISS"` and `is_on_target == True`).

### 3.1 Ground-Truth Class Support
- **`STATIONARY`**: 771 frames (36.45%)
- **`MOVING`**: 1,235 frames (58.39%)
- **`GESTURE_TRANSITION`**: 109 frames (5.15%)
- **Total Qualifying Frames**: 2,115 frames (100.0%)

### 3.2 Candidate 3 (Learned Model) Metric Derivation
- **Confusion Matrix:**
  - `STATIONARY`: 255 TP, 462 to `MOVING`, 54 to `GESTURE_TRANSITION`
  - `MOVING`: 375 to `STATIONARY`, 800 TP, 60 to `GESTURE_TRANSITION`
  - `GESTURE_TRANSITION`: 49 to `STATIONARY`, 12 to `MOVING`, 48 TP
- **Class Metrics:**
  - `STATIONARY`: $\text{TP}=255$, $\text{FP}=424$, $\text{FN}=516 \implies \text{Precision}=0.3756$, $\text{Recall}=0.3307$, $\text{F1}=0.3517$
  - `MOVING`: $\text{TP}=800$, $\text{FP}=474$, $\text{FN}=435 \implies \text{Precision}=0.6279$, $\text{Recall}=0.6478$, $\text{F1}=0.6377$
  - `GESTURE_TRANSITION`: $\text{TP}=48$, $\text{FP}=114$, $\text{FN}=61 \implies \text{Precision}=0.2963$, $\text{Recall}=0.4404$, $\text{F1}=0.3542$
- **Unweighted Macro-F1:**
  $$\text{Macro-F1}_{\text{learned}} = \frac{0.351724 + 0.637704 + 0.354243}{3} = 0.447890 \approx \mathbf{0.4479}$$
- **Transit Safety Rate on `MOVING` Frames:**
  $$\text{False Transition Rate} = \frac{60}{1,235} = 4.858\% \approx \mathbf{4.86\%} \quad (\le 10.0\% \text{ ceiling})$$

### 3.3 Rule-Based Baseline Metric Derivation
- **Confusion Matrix:**
  - `STATIONARY`: 321 TP, 404 to `MOVING`, 46 to `GESTURE_TRANSITION`
  - `MOVING`: 352 to `STATIONARY`, 808 TP, 75 to `GESTURE_TRANSITION`
  - `GESTURE_TRANSITION`: 80 to `STATIONARY`, 8 to `MOVING`, 21 TP
- **Class Metrics:**
  - `STATIONARY`: $\text{TP}=321$, $\text{FP}=432$, $\text{FN}=450 \implies \text{Precision}=0.4263$, $\text{Recall}=0.4163$, $\text{F1}=0.4213$
  - `MOVING`: $\text{TP}=808$, $\text{FP}=412$, $\text{FN}=427 \implies \text{Precision}=0.6623$, $\text{Recall}=0.6543$, $\text{F1}=0.6582$
  - `GESTURE_TRANSITION`: $\text{TP}=21$, $\text{FP}=121$, $\text{FN}=88 \implies \text{Precision}=0.1479$, $\text{Recall}=0.1927$, $\text{F1}=0.1673$
- **Unweighted Macro-F1:**
  $$\text{Macro-F1}_{\text{rule}} = \frac{0.421259 + 0.658248 + 0.167330}{3} = 0.415612 \approx \mathbf{0.4156}$$
- **Transit Safety Rate on `MOVING` Frames:**
  $$\text{False Transition Rate} = \frac{75}{1,235} = 6.073\% \approx \mathbf{6.07\%}$$

### 3.4 Direct Comparison & Delta
$$\Delta \text{Macro-F1} = 0.4479 - 0.4156 = +\mathbf{0.0323} \quad (\text{Learned Outperforms Rule})$$
$$\Delta \text{Transition F1} = 0.3542 - 0.1673 = +\mathbf{0.1869} \quad (+111.7\% \text{ relative gain})$$
$$\Delta \text{Moving False Transitions} = 4.86\% \text{ vs } 6.07\% \quad (-1.21\% \text{ fewer false transitions})$$

---

## 4. Complete Audit Trail Across All Candidates

In strict adherence to scientific integrity guidelines, all diagnostic evaluation artifacts are permanently preserved in the repository:

| Candidate | Model Path | SHA-256 | Eval Seed | Frames | Learned Macro-F1 | Rule Macro-F1 | Moving False Trans Rate | Gate Verdict | Preserved Diagnostic Report |
| :--- | :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :--- |
| **Candidate 0** | `models/learned_intent_logistic.json` | `041a7eb...` | 44 | 2,033 | 0.3331 | 0.4497 | 25.22% (313/1,241) | **BLOCKED** | [`MILESTONE_5_PROSPECTIVE_CONFIRMATION_REPORT.md`](file:///d:/Ms%20Data%20Science%20files/projects/aircontrol-ai/docs/MILESTONE_5_PROSPECTIVE_CONFIRMATION_REPORT.md) |
| **Candidate 2** | `models/learned_intent_candidate2.json` | `506a7d0...` | 45 | 2,281 | 0.4633 | 0.3315 | 16.42% (169/1,029) | **BLOCKED** | [`MILESTONE_5_FINAL_ACCEPTANCE_REPORT.md`](file:///d:/Ms%20Data%20Science%20files/projects/aircontrol-ai/docs/MILESTONE_5_FINAL_ACCEPTANCE_REPORT.md) |
| **Candidate 3** | `models/learned_intent_candidate3.json` | `90eff23...` | 46 | 2,115 | 0.4479 | 0.4156 | **4.86%** (60/1,235) | **PASS** | [`MILESTONE_5_OFFLINE_ACCEPTANCE_REPORT.md`](file:///d:/Ms%20Data%20Science%20files/projects/aircontrol-ai/docs/MILESTONE_5_OFFLINE_ACCEPTANCE_REPORT.md) |

---

## 5. Frozen Accepted Model Specifications

- **Model Identifier:** `Candidate 3 (Kinematic-Gated Intent Classifier)`
- **Model Path:** [`models/learned_intent_candidate3.json`](file:///d:/Ms%20Data%20Science%20files/projects/aircontrol-ai/models/learned_intent_candidate3.json)
- **Model SHA-256 Digest:** `90eff236320be5f5ae0caebdcb5bbec8e7b9d963c33a77db744e16f3ea4f7a60`
- **Manifest:** [`configs/learned_intent_model_manifest.json`](file:///d:/Ms%20Data%20Science%20files/projects/aircontrol-ai/configs/learned_intent_model_manifest.json)
- **Temporal Features (7):**
  1. `cursor_velocity` (px/s)
  2. `cursor_acceleration` (px/s$^2$)
  3. `path_efficiency_ratio` ($[0, 1]$)
  4. `direction_changes_count` (turns $\ge 60^\circ$)
  5. `speed_variance` (px$^2$/s$^2$)
  6. `continuous_stationary_duration_ms` (ms)
  7. `pinch_distance_rate_of_change` (1/s)
- **Kinematic Decision Gates:**
  - `proximity_gate_enabled = True` ($d_{\text{pinch}} \le 0.36$)
  - `directional_onset_enabled = True` ($\dot{d}_{\text{pinch}} \le 0.05$ 1/s, closing)
  - `min_transition_prob = 0.50` ($P(\text{GESTURE\_TRANSITION}) \ge 0.50$)
  - `high_speed_threshold_px_s = 65.0` px/s
  - `high_speed_min_closing_rate = 0.40` 1/s
- **Pure NumPy Inference Latency:** `0.023 ms` per frame ($8.7\times$ under the $0.20$ ms budget).

---

## 6. Formal Milestone 5 Offline Acceptance Verdict

### Formal Verdict: **`PASS — OFFLINE ACCEPTANCE`**

1. **Dual-Gate Pass Confirmed:** Candidate 3 achieved Macro-F1 superiority ($\Delta = +0.0323$) and passed the transit safety gate ($4.86\% \le 10.0\%$).
2. **Offline-Only Authorization:** Acceptance applies **strictly to offline algorithmic validation**. It does NOT authorize live OS click dispatch integration.
3. **Safety Invariant Maintained:** Production configuration retains `config.intent.enabled = False`. Runtime click dispatch remains 100% ruled by the frozen Milestone 3/4 baseline.
4. **Zero Live Activation:** Learned intent will NOT be wired into the live dispatcher until the Milestone 6 phased shadow-mode integration protocol is fully executed and accepted.
