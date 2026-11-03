# Milestone 5 Data Readiness Gate Audit Report: Learned Intent Recognition Engine

**Document Version:** 1.0.0  
**Project:** AirControl AI — Touchless Air-Mouse for Windows  
**Milestone:** 5 (Learned Intent Recognition Engine — Data Readiness Gate & Prerequisite Audit)  
**Evaluator:** Antigravity Autonomous Pair Programmer  
**Date:** 2026-11-03  
**Gate Audit CLI:** `scripts/train_intent_model.py`  
**Generated Report:** `logs/learned_intent_gate_report.json`  
**Formal Gate Status:** **`BLOCKED_DATA_PREREQUISITES` — TRAINING AND EXPORT HALTED**  

---

## 1. Executive Summary & Gate Decision

In accordance with the pre-registered scientific protocol in `aircontrol/intent/learned.py` and `tests/test_learned_intent_gate.py`, Milestone 5 mandates a strict 8-point data-readiness gate before any learned logistic intent model can be trained, exported, or integrated into the production control loop.

Execution of `verify_learned_intent_data_readiness(Path("logs"))` confirms that **7 of the 8 prerequisites are fully satisfied or verified**, but **Prerequisite 5 is UNMET**:

> **Gate Audit Verdict:** **`BLOCKED_DATA_PREREQUISITES`**  
> In compliance with project guidelines and scientific methodology, **training has been halted immediately, zero weights were exported, no human labels were fabricated or synthesized, and the gate was not weakened.**

```
========================================================================
       AIRCONTROL AI — LEARNED INTENT DATA-READINESS GATE AUDIT
========================================================================
Gate Status                : BLOCKED_DATA_PREREQUISITES
Gate Passed                : False
Qualifying Physical Logs   : 14/5 (Required: >= 5)
Held-Out Test Logs         : 6/2  (Required: >= 2)
NumPy Inference Latency    : 0.045 ms (< 0.20 ms threshold)
Model Exported             : False (Halted)

Unmet Requirements:
  - Prerequisite 5 unmet: All 3 intent states must have >=10 samples in
    both train ({'STATIONARY': 3207, 'MOVING': 13132, 'GESTURE_TRANSITION': 3})
    and test ({'STATIONARY': 2309, 'MOVING': 13546, 'GESTURE_TRANSITION': 4}).
========================================================================
```

---

## 2. Eight-Prerequisite Compliance Audit

| Prerequisite | Specification Requirement | Observed Telemetry / Benchmark | Status |
| :--- | :--- | :--- | :---: |
| **1. Physical Camera Sessions** | $\ge 5$ independently recorded camera sessions (`source == "camera"`) | **14 qualifying physical sessions** | **PASS** |
| **2. Human Label Provenance** | 100% labels from `human_task_protocol`; 0 labels copied from rule classifier | **0 non-protocol labels detected** (100% human task protocol) | **PASS** |
| **3. Session-Level Split** | Disjoint train and test splits partitioned strictly by session; 0 frame leakage | **8 train / 6 test disjoint sessions** (0 overlapping sessions) | **PASS** |
| **4. Held-Out Evaluation Split** | $\ge 2$ independent held-out evaluation sessions | **6 held-out test sessions** (`session_B` / `held_out_evaluation`) | **PASS** |
| **5. Canonical Class Representation** | All 3 intent classes (`STATIONARY`, `MOVING`, `GESTURE_TRANSITION`) $\ge 10$ samples per split | **Train: 3 GT samples** (deficit: 7)<br>**Test: 4 GT samples** (deficit: 6) | **FAIL** |
| **6. Pure NumPy Runtime** | Multinomial logistic regression inference executed strictly via NumPy | Vectorized `NumpyLogisticIntentClassifier` implemented | **PASS** |
| **7. Sub-0.20 ms Inference** | Per-frame inference latency $< 0.20$ ms ($< 200\ \mu\text{s}$) | **0.045 ms ($45\ \mu\text{s}$)** ($> 4\times$ faster than budget) | **PASS** |
| **8. Performance Gating** | Held-out Macro-F1 strictly outperforms `RuleBasedIntentClassifier` | **Not Evaluated** (Training halted due to Prerequisite 5) | **BLOCKED** |

---

## 3. Detailed Forensic Root-Cause Analysis of Prerequisite 5

### 3.1 Class Sample Breakdown Across the 14 Qualifying Sessions

| Split | Partition Role | Total Frames | Labelled Frames | `STATIONARY` | `MOVING` | `GESTURE_TRANSITION` |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: |
| **Train (8 sessions)** | `tuning_development` | 27,900 | 16,343 | 3,207 | 13,132 | **3** (requires $\ge 10$) |
| **Test (6 sessions)** | `held_out_evaluation` | 22,306 | 15,860 | 2,309 | 13,546 | **4** (requires $\ge 10$) |
| **Total** | — | **50,206** | **32,203** | **5,516** | **26,678** | **7** |

### 3.2 Why `GESTURE_TRANSITION` Samples Were Filtered

A forensic audit of the 14 qualifying sessions reveals why only 7 `GESTURE_TRANSITION` samples were admitted:

1. **Early Milestone Target Acquisition Deficits**:
   The 14 qualifying 39-trial sessions (`session_physical_m3_*`, `session_physical_m4_*`) were recorded between October 21 and October 25, 2026. During this period, the system suffered from historical pinch-lock pullback, monocular depth collapse, and uncalibrated lower-screen reachability. Consequently, almost all target acquisition trials terminated in `MISS` or `TIMEOUT`.
2. **Strict Ground-Truth Provenance Guard**:
   In `aircontrol/intent/learned.py` lines 343–350:
   ```python
   # Ground-truth provenance check:
   # GESTURE_TRANSITION during an unacquired/missed trial (selection_outcome == 'MISS' or is_on_target == False)
   # is an automatically derived proxy from the heuristic pinch detector, NOT verified human selection intent.
   if lbl == "GESTURE_TRANSITION":
       outcome = task_gt.get("selection_outcome")
       is_on = task_gt.get("is_on_target")
       if outcome == "MISS" or is_on is False:
           continue
   ```
   When an operator pinches off-target (e.g., in transit, due to hand uncurling, or during a missed trial), that frame is an unverified heuristic detector artifact rather than verified intentional target selection. The gate correctly rejected hundreds of off-target transitions, leaving only 3 on-target transitions in train and 4 in test.

### 3.3 Status of Staged Full-Screen Sessions (Stages A, B, C)

The recent physical sessions where target acquisition was solved (e.g. `session_fullscreen_stageA_run3.jsonl`, `session_fullscreen_stageB_postfix_run1.jsonl`, and `session_fullscreen_stageC_bottomfix_run1_04.jsonl` with 94.4% success) contain hundreds of authentic, on-target `GESTURE_TRANSITION` frames.

However, they were excluded by the data-readiness gate because `verify_learned_intent_data_readiness` validates session trial completeness via `validate_session_trial_sequence(trial_ends)`. This validator requires the 35 core trial IDs from the monolithic 39-trial test battery (`MINIMAL_REQUIRED_TRIAL_IDS`). Staged sessions contain only 9 or 18 trials (`TARGET_ACQ_STAGE_A_*`, `TARGET_ACQ_STAGE_B_*`, `TARGET_ACQ_STAGE_C_*`), causing `validate_session_trial_sequence` to flag them as incomplete trial sequences.

---

## 4. Milestone 5 Prerequisites Checklist

- [x] **Milestone 4 Baseline Frozen & Accepted**: Milestone 4.4.3.4 Stage C closed at 94.4% success (`cf69956`).
- [x] **Inference Engine Implemented**: Pure NumPy multinomial logistic regression (`NumpyLogisticIntentClassifier`).
- [x] **Latency Benchmark Verified**: Single-frame inference executes in $0.045\text{ ms} < 0.20\text{ ms}$.
- [x] **Label Provenance Enforced**: 100% human task protocol; zero rule-classifier leakage.
- [x] **Disjoint Split Validated**: Session-level partition (zero frame leakage across dev/held-out).
- [ ] **Data Readiness Gate (Prerequisite 5)**: **BLOCKED** — Needs $\ge 10$ verified `GESTURE_TRANSITION` frames in both train and test.
- [ ] **Offline Intent Model Training**: Pending unblocking of Data Readiness Gate.
- [ ] **Macro-F1 Validation ($\ge 0.85$ vs Rule Classifier)**: Pending offline model training.
- [ ] **Pointing Throughput Non-Degradation**: Pending offline model training.

---

## 5. Required Actions to Unblock Milestone 5

To unblock the Data Readiness Gate without fabricating synthetic data or relaxing scientific standards:

1. **Record Final Calibrated Full-Battery Physical Sessions**:
   Run the standard 39-trial physical test battery (`session_tag="session_A"` for tuning/development and `session_tag="session_B"` for held-out evaluation) using the accepted `m4_calibrated` configuration.
   - Because `m4_calibrated` achieves $>94\%$ target acquisition accuracy, target acquisition trials will resolve with `outcome == "SUCCESS"` and `is_on_target == True`.
   - Each 39-trial battery contains 21 target selection trials (`PINCH_ON_TARGET_01..09` and `TARGET_ACQ_01..12`).
   - Recording 1 new session under `session_A` and 1 new session under `session_B` will provide $\ge 20$ authentic, verified `GESTURE_TRANSITION` frames per split, satisfying Prerequisite 5.
2. **Re-Run `scripts/train_intent_model.py`**:
   Upon recording, execute the automated pipeline to verify all 8 prerequisites, train the logistic weights, and evaluate Macro-F1 on the held-out split.
3. **Commit Artifact**:
   Commit `logs/learned_intent_gate_report.json` and this audit report to maintain project provenance.
