# AirControl AI — Milestone 5 Prospective Confirmation & Acceptance Report

**Project:** AirControl AI — Touchless Air-Mouse for Windows  
**Milestone:** 5 (Learned Intent Recognition Engine — Prospective Confirmation Stage)  
**Date:** 2026-11-06  
**Evaluator:** Antigravity Autonomous Pair Programmer  
**Confirmation Verdict:** **`BLOCKED`**  
*(Learned Macro-F1 `0.4633` strictly outperformed Rule-Based Macro-F1 `0.3315` by `+0.1318`, but failed the pre-registered Transit Safety Gate: learned false `GESTURE_TRANSITION` rate during `MOVING` was `16.42%`, exceeding the `10.0%` safety ceiling. Production learned intent remains strictly `DISABLED`.)*

---

## 1. Executive Summary

Following corrective development and the pre-confirmation audit (Commit `84afb7a`), an independent, untouched prospective confirmation session was physically recorded with `task_seed = 45`: [`logs/session_physical_m5_confirmation_B_02_01.jsonl`](file:///d:/Ms%20Data%20Science%20files/projects/aircontrol-ai/logs/session_physical_m5_confirmation_B_02_01.jsonl).

Evaluation was conducted against frozen candidate [`models/learned_intent_candidate2.json`](file:///d:/Ms%20Data%20Science%20files/projects/aircontrol-ai/models/learned_intent_candidate2.json) (SHA-256: `506a7d0bcd012e1f8e519970d44ae8e984229069e6019a4fb312345f55e46b99`) using the fail-closed evaluation tool [`scripts/evaluate_m5_confirmation.py`](file:///d:/Ms%20Data%20Science%20files/projects/aircontrol-ai/scripts/evaluate_m5_confirmation.py).

```
================================================================================
          AIRCONTROL AI — MILESTONE 5 PROSPECTIVE CONFIRMATION REPORT          
================================================================================
Confirmation Verdict:   BLOCKED
Verdict Justification:  Learned Macro-F1 (0.4633) strictly exceeded Rule-Based Macro-F1 (0.3315).
                        Learned false transition rate on MOVING (16.42%) exceeds 10.0% ceiling.
Confirmation Session:   logs/session_physical_m5_confirmation_B_02_01.jsonl
Frozen Model Path:      models/learned_intent_candidate2.json
Model SHA-256 Digest:   506a7d0bcd012e1f8e519970d44ae8e984229069e6019a4fb312345f55e46b99
Total Completed Trials: 39 / 39 (EXPECTED_ALL_TRIAL_IDS)
Total Qualifying Frames: 2281
Macro-F1 (Rule vs Learned): 0.3315 vs 0.4633 (Delta: +0.1318)
False Transition Rate (MOVING): Rule: 4.86% (50/1029) | Learned: 16.42% (169/1029)
Inference Latency:      0.0258 ms (Budget: 0.20 ms)
================================================================================
```

### Key Findings:
1. **Strong Macro-F1 Superiority (+0.1318):** Candidate 2 achieved an unweighted **Macro-F1 of `0.4633`**, decisively exceeding the heuristic `RuleBasedIntentClassifier` baseline (**`0.3315`**).
2. **Breakthrough Gesture Transition Detection:** Candidate 2 achieved a **`GESTURE_TRANSITION` F1 of `0.5250`** (Recall: `56.88%`, Precision: `48.74%`), compared to the rule baseline's F1 of **`0.0941`** (Recall: `5.69%`, Precision: `27.19%`). The learned model captured **10x more genuine gesture transitions** than the rule baseline.
3. **Transit Safety Gate Violation (16.42% vs $\le 10.0\%$):** During ballistic `MOVING` frames, Candidate 2 produced **169 false `GESTURE_TRANSITION` predictions out of 1,029 frames (16.42%)**, violating the pre-registered safety threshold of $\le 10.0\%$.
4. **Proximity Gate Verification:** 0 out of the 169 false transitions occurred with open fingers ($d_{\text{pinch}} > 0.36$). The state-aware proximity mechanism was 100% effective at eliminating open-hand false clicks.
5. **Concentration in Distractor Tasks:** **82.2% (139/169)** of all false transitions occurred in a single trial: `DISTRACTORS_01`, where the operator executed rapid hand motions while keeping fingers closed ($d_{\text{pinch}} \le 0.36$, mean $0.2716$).
6. **Milestone 5 Verdict:** **`BLOCKED`**. Pursuant to fail-closed safety standards, no thresholds were shifted post-hoc, no weights were retuned, and production learned intent remains strictly **`DISABLED`** (`config.intent.enabled = False`).

---

## 2. Session Provenance & Metadata Verification

The confirmation session was recorded using the physical camera pipeline with strict metadata and trial ordering validation:

| Attribute | Expected Value | Observed Session Value | Verification Status |
| :--- | :--- | :--- | :--- |
| **Session File** | `logs/session_physical_m5_confirmation_B_02_01.jsonl` | `logs/session_physical_m5_confirmation_B_02_01.jsonl` | **PASS** |
| **Session Header Type** | `session_header` | `session_header` | **PASS** |
| **Source** | `camera` | `camera` | **PASS** |
| **Session Tag** | `session_B` | `session_B` | **PASS** |
| **Holdout Role** | `held_out_evaluation` | `held_out_evaluation` | **PASS** |
| **Task Mode** | `ALL` | `ALL` | **PASS** |
| **Task Seed** | `45` | `45` | **PASS** |
| **Preset** | `m4_calibrated` | `m4_calibrated` | **PASS** |
| **Platform / Python** | Windows 11 / Python 3.14.3 | Windows 11 / Python 3.14.3 | **PASS** |
| **Total Completed Trials** | Exactly 39 | 39 | **PASS** |
| **Trial Sequence** | `EXPECTED_ALL_TRIAL_IDS` [0..38] | Validated monotonically | **PASS** |
| **Qualifying Frames** | $\ge 1,000$ | 2,281 | **PASS** |
| **Label Provenance** | `human_task_protocol` | `human_task_protocol` | **PASS** |

---

## 3. Ground-Truth Class Distributions

All qualifying frames satisfied the auditor ground-truth provenance policy (excluding `GESTURE_TRANSITION` frames during target misses or off-target tracking):

| Canonical Intent Class | Frame Count | Percentage | Minimum Required | Representation Status |
| :--- | :---: | :---: | :---: | :---: |
| `STATIONARY` | 707 | 31.00% | $\ge 10$ | **PASS** |
| `MOVING` | 1,029 | 45.11% | $\ge 10$ | **PASS** |
| `GESTURE_TRANSITION` | 545 | 23.89% | $\ge 10$ | **PASS** |
| **Total Qualifying Frames** | **2,281** | **100.0%** | $\ge 100$ | **PASS** |

---

## 4. Confusion Matrices & Per-Class Performance Comparison

### 4.1 Confusion Matrices on Identical Qualifying Frames ($N = 2,281$)

#### Candidate 2 (State-Aware Logistic Model):
```
                      Predicted: STATIONARY    Predicted: MOVING    Predicted: GESTURE_TRANSITION
Actual: STATIONARY             233                    317                         157
Actual: MOVING                 333                    527                         169
Actual: GESTURE_TRANSITION     130                    105                         310
```

#### Rule-Based Baseline (`RuleBasedIntentClassifier`):
```
                      Predicted: STATIONARY    Predicted: MOVING    Predicted: GESTURE_TRANSITION
Actual: STATIONARY             335                    339                          33
Actual: MOVING                 432                    547                          50
Actual: GESTURE_TRANSITION     444                     70                          31
```

---

### 4.2 Per-Class Precision, Recall, and F1 Metrics

| Class | Classifier | Precision | Recall | F1 Score | $\Delta$ F1 (Learned vs Rule) |
| :--- | :--- | :---: | :---: | :---: | :---: |
| **`STATIONARY`** | Rule-Based | 0.2766 | **0.4738** | **0.3493** | \- |
| | **Candidate 2** | **0.3348** | 0.3296 | 0.3321 | -0.0172 |
| **`MOVING`** | Rule-Based | **0.5722** | **0.5316** | **0.5511** | \- |
| | **Candidate 2** | 0.5553 | 0.5121 | 0.5329 | -0.0182 |
| **`GESTURE_TRANSITION`** | Rule-Based | 0.2719 | 0.0569 | 0.0941 | \- |
| | **Candidate 2** | **0.4874** | **0.5688** | **0.5250** | **+0.4309** |
| **Macro-F1 (Unweighted)** | Rule-Based | 0.3736 | 0.3541 | 0.3315 | \- |
| | **Candidate 2** | **0.4592** | **0.4702** | **0.4633** | **+0.1318** |

---

## 5. Transit Safety Audit & Forensic Breakdown

The Transit Safety Gate monitors unintended transition predictions while the user is actively translating the cursor across the screen:

$$\text{False Transition Rate} = \frac{\text{Frames with } (y_{\text{true}} = \text{MOVING} \land y_{\text{pred}} = \text{GESTURE\_TRANSITION})}{\text{Total Frames with } y_{\text{true}} = \text{MOVING}}$$

| Metric | Rule-Based Baseline | Candidate 2 | Safety Threshold | Gate Status |
| :--- | :---: | :---: | :---: | :---: |
| **Moving Ground-Truth Frames** | 1,029 | 1,029 | \- | \- |
| **False Transition Predictions** | 50 | 169 | \- | \- |
| **False Transition Rate** | **4.86%** | **16.42%** | **$\le 10.0\%$** | **FAILED (BLOCKED)** |

### 5.1 Forensic Analysis of the 169 False Transition Frames:

1. **Finger Proximity Distribution:**
   - Minimum pinch distance: `0.2142`
   - Maximum pinch distance: `0.3479`
   - Mean pinch distance: `0.2716`
   - Frames with $d_{\text{pinch}} > 0.36$: **0 / 169 (0.0%)**
   - Frames with $d_{\text{pinch}} \le 0.36$: **169 / 169 (100.0%)**
   - *Conclusion:* The state-aware proximity gate functioned exactly as designed. It suppressed 100% of false transitions during open-hand movement ($d > 0.36$).

2. **Task-Level Concentration:**
   - `DISTRACTORS_01`: **139 frames (82.2%)**
   - `SLOW_TRACE_01`: **23 frames (13.6%)**
   - `PINCH_ON_TARGET_09`: **5 frames (3.0%)**
   - `PINCH_ON_TARGET_10`: **1 frame (0.6%)**
   - `TARGET_ACQ_12`: **1 frame (0.6%)**
   - *Total:* **169 frames**

3. **Distractor Task Mechanism:**
   In trial `DISTRACTORS_01` (`intended_action = NO_CLICK_MOVEMENT`), the operator moved their hand in arbitrary exploratory trajectories while unconsciously keeping their index finger and thumb in close proximity ($d \approx 0.27$). Because $d \le 0.36$, the proximity gate permitted transition evaluation, and minor hand speed variations triggered the model's transition weights. In contrast, the rule-based baseline's strict kinematic hysteresis deadband prevented false triggers.

---

## 6. Pre-Registered Acceptance Criteria Audit

| Criterion | Pre-Registered Requirement | Observed Result | Status |
| :---: | :--- | :--- | :---: |
| **1** | **Trial Completeness:** Exactly 39/39 valid trials in sequence | 39 / 39 trials completed without aborts | **PASS** |
| **2** | **Provenance Verification:** 100% `label_source == "human_task_protocol"` | 2,281 qualifying frames verified | **PASS** |
| **3** | **Class Representation:** All 3 canonical classes present ($N \ge 10$) | STAT: 707, MOV: 1,029, GT: 545 | **PASS** |
| **4** | **Performance Gate:** Learned Macro-F1 strictly $>$ Rule Macro-F1 | Learned: 0.4633 vs Rule: 0.3315 ($\Delta = +0.1318$) | **PASS** |
| **5** | **Transit Safety Gate:** False transition rate on `MOVING` $\le 10.0\%$ | Candidate 2: 16.42% (Rule: 4.86%) | **FAIL** |
| **6** | **Latency Gate:** Pure NumPy inference latency $< 0.20$ ms | 0.0258 ms per frame (5,000 iterations) | **PASS** |
| **OVERALL** | **Milestone 5 Production Release Acceptance** | **BLOCKED on Criterion 5 (Safety Gate)** | **BLOCKED** |

---

## 7. Current System State & Commitments

1. **Production Safety Invariant:** Runtime configuration retains `config.intent.enabled = False`. Learned intent remains disabled in production.
2. **Frozen Artifacts:** `models/learned_intent_candidate2.json` and its SHA-256 digest (`506a7d0bcd012e1f8e519970d44ae8e984229069e6019a4fb312345f55e46b99`) remain frozen as documented evidence.
3. **Reproducibility:** All prospective confirmation evidence is archived at:
   - Data: [`logs/session_physical_m5_confirmation_B_02_01.jsonl`](file:///d:/Ms%20Data%20Science%20files/projects/aircontrol-ai/logs/session_physical_m5_confirmation_B_02_01.jsonl)
   - Results: [`logs/m5_confirmation_final_report.json`](file:///d:/Ms%20Data%20Science%20files/projects/aircontrol-ai/logs/m5_confirmation_final_report.json)
4. **Baseline Invariants:** Milestone 3 and Milestone 4 physical baselines and reachability calibration (`configs/reachability_calibration_run3.json`) remain intact and untouched.
