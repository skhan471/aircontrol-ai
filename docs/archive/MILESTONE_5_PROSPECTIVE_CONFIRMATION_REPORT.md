# AirControl AI — Milestone 5 Prospective Confirmation Report

**Project:** AirControl AI — Touchless Air-Mouse for Windows  
**Milestone:** 5 (Learned Intent Recognition Engine — Prospective Confirmation Stage)  
**Date:** 2026-11-04  
**Evaluator:** Antigravity Autonomous Pair Programmer  
**Confirmation Status:** **`BLOCKED`**  
*(Learned Macro-F1 `0.3331` did not exceed Rule-Based Macro-F1 `0.4497` on prospective physical recording `logs/session_physical_m5_confirmation_B.jsonl`. Model weights remain frozen; production intent integration remains strictly `DISABLED`.)*

---

## 1. Executive Summary & Verdict

Following the retrospective offline benchmark pass (`0.3918` vs `0.3591`), a prospective confirmation evaluation was conducted on an untouched, independent physical session recorded with `task_seed = 44`: [`logs/session_physical_m5_confirmation_B.jsonl`](file:///d:/Ms%20Data%20Science%20files/projects/aircontrol-ai/logs/session_physical_m5_confirmation_B.jsonl).

Evaluation was executed strictly using the fail-closed tool [`scripts/evaluate_m5_confirmation.py`](file:///d:/Ms%20Data%20Science%20files/projects/aircontrol-ai/scripts/evaluate_m5_confirmation.py) against the frozen model [`models/learned_intent_logistic.json`](file:///d:/Ms%20Data%20Science%20files/projects/aircontrol-ai/models/learned_intent_logistic.json) (SHA-256: `041a7eb96754ebe063e0c877ed07a17f08f80d96a162f4fc5fc1a3d860518db9`).

### Key Evaluation Findings:
1. **Prospective Performance Failure:** The frozen learned model achieved an unweighted **Macro-F1 of `0.3331`**, underperforming the heuristic rule-based baseline (**`0.4497`**) by **`-0.1166`**.
2. **Excessive False Pinch Transitions during Ballistic Movement:** The learned model classified **313 out of 1,241 MOVING frames as `GESTURE_TRANSITION` (25.22%)**, compared to only **90 frames (7.25%)** for the rule-based baseline.
3. **Severe Gesture Transition Precision Collapse:** The learned model generated 500 false positive transition predictions, resulting in a transition precision of only **`0.0347` (3.47%)** and transition F1 of **`0.0662`**, compared to **`0.1554` (15.54%)** precision and **`0.2644`** F1 for the rule baseline.
4. **Final Milestone 5 Decision:** **`BLOCKED`**. In accordance with scientific integrity standards, no thresholds were relaxed, no weights were retuned, and production runtime deployment remains strictly **`DISABLED`** (`config.intent.enabled = False`).

---

## 2. Audited 39-Trial Task Protocol & Category Ordering

Inspection of [`aircontrol/evaluation/tasks.py`](file:///d:/Ms%20Data%20Science%20files/projects/aircontrol-ai/aircontrol/evaluation/tasks.py#L167-L378) and `EXPECTED_ALL_TRIAL_IDS` establishes the exact category sequence and operator actions for the 39-trial `ALL` battery:

```
                                  ALL Task Battery (39 Trials)
                                                │
         ┌──────────────────┬───────────────────┼──────────────────┬─────────────────┐
         ▼                  ▼                   ▼                  ▼                 ▼
   Phase 1 (3 Trials)  Phase 2 (1 Trial)   Phase 3 (10 Trials) Phase 4 (1 Trial)  Phase 5 (24 Trials)
      HOLD_STILL          SLOW_TRACE        PINCH_ON_TARGET      DISTRACTORS      TARGET_ACQUISITION
   (Trials 01 - 03)      (Trial 01)         (Trials 01 - 10)     (Trial 01)        (Trials 01 - 24)
```

| Phase | Trial IDs | Duration | Action Required | Ground Truth Label |
| :--- | :--- | :---: | :--- | :--- |
| **1. HOLD_STILL** | `HOLD_STILL_01` to `_03` | 10.0s / trial | Hold cursor steady inside blue target circle across 3 screen anchors without clicking. | `STATIONARY` |
| **2. SLOW_TRACE** | `SLOW_TRACE_01` | 15.0s | Smoothly follow moving target along 250 px circular trajectory with open hand. | `MOVING` |
| **3. PINCH_ON_TARGET** | `PINCH_ON_TARGET_01` to `_10` | 8.0s / trial | Reach target, stabilize inside circle, and deliberate pinch-and-hold for ~300ms. | `MOVING` (Transit)<br>`GESTURE_TRANSITION` (Pinch) |
| **4. DISTRACTORS** | `DISTRACTORS_01` | 30.0s | Free hand movement across field of view without intending to click. | `MOVING` |
| **5. TARGET_ACQUISITION** | `TARGET_ACQ_01` to `_24` | 10.0s / trial | Rapid transit across 3 Fitts' Law widths and distances; acquire and pinch-select. | `MOVING` (Transit)<br>`GESTURE_TRANSITION` (Pinch) |

The session was verified to have completed all 39 trials in exact sequence with zero sequence errors.

---

## 3. Dedicated Confirmation Evaluator Tooling

To eliminate complex or error-prone command-line invocations, a dedicated evaluation script was engineered and committed: [`scripts/evaluate_m5_confirmation.py`](file:///d:/Ms%20Data%20Science%20files/projects/aircontrol-ai/scripts/evaluate_m5_confirmation.py).

### Fail-Closed Invariants:
1. **SHA-256 Model Digest Verification:** Directly asserts `hashlib.sha256(model_bytes).hexdigest() == "041a7eb96754ebe063e0c877ed07a17f08f80d96a162f4fc5fc1a3d860518db9"`.
2. **Metadata Integrity:** Verifies `source == "camera"`, `session_tag == "session_B"`, `holdout_role == "held_out_evaluation"`, `task_seed == 44`, `task_mode == "ALL"`, and `preset == "m4_calibrated"`.
3. **Trial Completeness:** Verifies `len(trial_ends) == 39` and `validate_session_trial_sequence(trial_ends, expected_ids=EXPECTED_ALL_TRIAL_IDS)`.
4. **Provenance Filtering:** Enforces the verified ground-truth provenance policy (excluding off-target heuristic pinch proxy frames).
5. **Regression Verification:** Backed by 12 dedicated automated unit and integration tests in [`tests/test_m5_confirmation_evaluator.py`](file:///d:/Ms%20Data%20Science%20files/projects/aircontrol-ai/tests/test_m5_confirmation_evaluator.py) (**12/12 passed**).

---

## 4. Prospective Performance Evaluation ($N = 2,033$ frames)

### 4.1 Ground-Truth Class Distribution
- **`STATIONARY`:** 766 frames (37.68%)
- **`MOVING`:** 1,241 frames (61.04%)
- **`GESTURE_TRANSITION`:** 26 frames (1.28%)
- **Total Qualifying Frames:** 2,033 frames

---

### 4.2 Confusion Matrices

#### A. Learned Classifier (`NumpyLogisticIntentClassifier`):
```
                     Predicted
                     STATIONARY    MOVING    GESTURE_TRANSITION    Total (True)
True STATIONARY             250       329                   187             766
True MOVING                 317       611                   313            1241
True GESTURE_TRANSITION       5         3                    18              26
-------------------------------------------------------------------------------
Total Predicted             572       943                   518            2033
```

#### B. Rule-Based Baseline (`RuleBasedIntentClassifier`):
```
                     Predicted
                     STATIONARY    MOVING    GESTURE_TRANSITION    Total (True)
True STATIONARY             371       360                    35             766
True MOVING                 440       711                    90            1241
True GESTURE_TRANSITION       0         3                    23              26
-------------------------------------------------------------------------------
Total Predicted             811      1074                   148            2033
```

---

### 4.3 Per-Class Performance Comparison

| Class | Support | Metric | Rule-Based | Learned Model | Winner |
| :--- | :---: | :--- | :---: | :---: | :---: |
| **STATIONARY** | 766 | Precision<br>Recall<br>**F1** | **0.4575**<br>**0.4843**<br>**0.4705** | 0.4371<br>0.3264<br>0.3737 | **Rule-Based (+0.0968 F1)** |
| **MOVING** | 1,241 | Precision<br>Recall<br>**F1** | **0.6620**<br>**0.5729**<br>**0.6143** | 0.6479<br>0.4923<br>0.5595 | **Rule-Based (+0.0548 F1)** |
| **GESTURE_TRANSITION** | 26 | Precision<br>Recall<br>**F1** | **0.1554**<br>**0.8846**<br>**0.2644** | 0.0347<br>0.6923<br>0.0662 | **Rule-Based (+0.1982 F1)** |
| **Macro-F1 (Unweighted Mean)** | 2,033 | **Mean F1** | **`0.4497`** | **`0.3331`** | **Rule-Based (+0.1166 Macro-F1)** |

$$\Delta\text{Macro-F1} = 0.3331 - 0.4497 = \mathbf{-0.1166}$$

The rule-based heuristic classifier outperformed the learned model across **all three canonical intent classes**.

---

## 5. Transit Safety & False Activation Audit

A key requirement for touchless mouse interaction is that the cursor must not register accidental clicks or gesture locks while the user is actively translating the cursor (`MOVING` state).

| Safety Dimension | Rule Baseline | Learned Classifier | Safety Impact |
| :--- | :---: | :---: | :--- |
| **Total `MOVING` Frames** | 1,241 | 1,241 | Ground-truth transit duration |
| **False `GESTURE_TRANSITION` Triggers** | **90** | **313** | **$3.5\times$ more false activations** |
| **False Trigger Rate during Movement** | **`7.25%`** | **`25.22%`** | Unacceptable in production |

The learned model's high false trigger rate during ballistic transit ($25.22\%$) would cause frequent accidental clicks and cursor latching mid-screen during ordinary navigation.

---

## 6. Scientific Root Cause of Generalization Failure

Why did the model pass retrospective evaluation (`0.3918` vs `0.3591`) but fail prospective confirmation (`0.3331` vs `0.4497`)?

1. **Class Weighting Distortion under Extreme Imbalance:** In the training set, transition samples represent only $0.99\%$ of frames (183/18,457). Inverse-frequency weighting assigns high penalty to transition errors. When deployed on unseen trajectory profiles, the classifier over-generalizes deceleration and finger-distance variance, triggering `GESTURE_TRANSITION` across $25.5\%$ of all frames (518/2,033 predicted vs 26 actual).
2. **Deterministic State Guards in Rule-Based Engine:** The rule-based classifier incorporates temporal hysteresis deadbands, explicit tracking-loss state resets, and strict speed-gated transitions ($v < 45\text{ px/s}$). The stateless single-frame logistic model lacks this explicit state-machine memory and predicts purely on normalized feature snapshots.

---

## 7. Operational Decision & Production Gating

### Formal Verdict: **`BLOCKED`**

1. **Milestone 5 Performance Gate:** **FAILED** (Learned Macro-F1 $0.3331 \le 0.4497$).
2. **Production Runtime Gating:** Production intent recognition remains **strictly locked** to `config.intent.enabled = False`.
3. **Model Freeze Integrity:** The model was NOT retrained, tuned, or replaced.
4. **Baseline Invariants:** Frozen Milestone 3 baseline deterministic replay (`logs/session_20261019_185033.jsonl`) remains 100% bit-identical.
5. **Next Steps:** Prior to any future production consideration, learned intent requires architectural evolution beyond linear logistic regression (e.g. sequence-aware temporal models with explicit transit suppression or velocity deadbands). Until then, Milestone 4 rule-based intent remains the active, safe baseline.
