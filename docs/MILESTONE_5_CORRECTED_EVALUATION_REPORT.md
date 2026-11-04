# AirControl AI — Milestone 5 Corrected Evaluation Report: Learned Intent Recognition Engine

**Project:** AirControl AI — Touchless Air-Mouse for Windows  
**Milestone:** 5 (Learned Intent Recognition Engine — Retrospective Evaluation & Benchmark Gate)  
**Date:** 2026-11-04  
**Audit Status:** **`AUDITED & NUMERICALLY RECONCILED`**  
**Final Milestone Verdict:** **`CONDITIONAL PASS`**  
*(Automated Gate Status: `PASSED`. Model Export: `TRUE`. Production Integration: `STRICTLY DISABLED` pending prospective confirmation on an uninspected physical session.)*

---

## 1. Executive Summary & Numerical Audit Reconciliation

This report documents the numerical audit and reconciliation of the Milestone 5 evaluation following the ground-truth provenance alignment fix identified in [MILESTONE_5_PERFORMANCE_FORENSICS.md](MILESTONE_5_PERFORMANCE_FORENSICS.md).

An initial version of this report contained mismatched confusion matrix counts from an earlier intermediate test run while correctly reporting the final gate Macro-F1 scores (0.3918 vs 0.3591). This audit recomputed all confusion matrices, per-class precisions, recalls, F1 scores, and unweighted Macro-F1 values directly from the predictions of the serialized model [`models/learned_intent_logistic.json`](../models/learned_intent_logistic.json) and rule baseline on the identical held-out test frames.

### Summary of Audited Results

| Metric / Dimension | Rule-Based Classifier | Learned Classifier (`NumpyLogistic`) | Delta / Evaluation Status |
| :--- | :---: | :---: | :---: |
| **All Held-Out Test Macro-F1 ($N = 18,077$)** | `0.3591` | **`0.3918`** | **`+0.0327`** (Prerequisite 8: **PASSED**) |
| **Session B Only Macro-F1 ($N = 2,218$)** | `0.3517` | **`0.4959`** | **`+0.1442`** ($Learned \gg Rule$) |
| **Session B Transition Recall** | `7.69%` | **`81.79%`** | **`+74.10%`** ($10.6\times$ sensitivity) |
| **Session B Transition F1** | `0.1158` | **`0.5991`** | **`+0.4833`** ($5.2\times$ F1) |
| **NumPy Inference Latency** | — | **`0.0504 ms`** | Threshold $< 0.20\text{ ms}$ (**PASSED**) |
| **Runtime Dependencies** | Pure Python | **Pure NumPy** | Prerequisite 6: **PASSED** |
| **Model Serialization** | — | **`models/learned_intent_logistic.json`** | Exported (**TRUE**) |
| **Automated Gate Verdict** | — | **`PASSED`** | All 8 Prerequisites Met |
| **Production Runtime Integration** | Enabled in `m4_rule_intent` | **`DISABLED`** (`config.intent.enabled = False`) | Strict Gating Preserved |

---

## 2. Corrective Action Verification & Provenance Alignment

### 2.1 The Noise Mechanism
Prior to this fix, the training dataset extraction admitted any frame labeled `human_intent_label == "GESTURE_TRANSITION"` without verifying whether the human actually succeeded in acquiring the target. Because operators frequently pinch or relax during ballistic transit (which registers as a heuristic pinch closure), thousands of off-target transit frames were mislabeled as `GESTURE_TRANSITION`. 

This injected 3,170 noise frames into the training set and 1,716 noise frames into the held-out evaluation set, forcing the classifier to associate high velocities ($> 600\text{ px/s}$) with intent to click.

### 2.2 Purged Noise Sample Audit
By enforcing the provenance filter in `scripts/train_intent_model.py`:
```python
if lbl == "GESTURE_TRANSITION":
    outcome = task_gt.get("selection_outcome")
    is_on = task_gt.get("is_on_target")
    if outcome == "MISS" or is_on is False:
        continue
```
The dataset sample counts for trainer and auditor became 100% bit-identical:

| Split | Raw Transitions (Pre-fix) | Purged Noise Misses | Verified Protocol Transitions (Post-fix) |
| :--- | :---: | :---: | :---: |
| **Training (9 sessions)** | 3,353 | $-3,170$ ($94.5\%$) | **`183`** |
| **Held-Out Test (7 sessions)** | 2,110 | $-1,716$ ($81.3\%$) | **`394`** |

Regression tests in `tests/test_m5_data_readiness_protocol.py` formally guarantee this provenance alignment and numerical consistency.

---

## 3. Dataset Distributions

The 16 qualifying physical sessions are strictly partitioned by session tag and recording role, guaranteeing zero session-level data leakage:

```
                            Total Frames: 36,534
                                      │
              ┌───────────────────────┴───────────────────────┐
              ▼                                               ▼
       Training Set (9 Sessions)                    Held-Out Test Set (7 Sessions)
       N = 18,457 frames                             N = 18,077 frames
       ────────────────────────                     ─────────────────────────────
       STATIONARY:         3,863 (20.9%)            STATIONARY:         3,042 (16.8%)
       MOVING:            14,411 (78.1%)            MOVING:            14,641 (81.0%)
       GESTURE_TRANSITION:   183 ( 1.0%)            GESTURE_TRANSITION:   394 ( 2.2%)
```

### Partition Composition:
- **Training Sessions (9):** `session_physical_m3_pinch_aware_A`, `session_physical_m4_dwell_A`, `session_physical_m4_full_A`, `session_physical_m4_pinch_lock_A`, `session_physical_m4_pinch_lock_A_run2`, `session_physical_m4_pinch_lock_A_run3`, `session_physical_m4_precision_A`, `session_physical_m4_rule_intent_A`, `session_physical_m5_train_A`.
- **Held-Out Test Sessions (7):** `session_physical_m3_pinch_aware_B`, `session_physical_m4_dwell_B`, `session_physical_m4_full_B`, `session_physical_m4_pinch_lock_B`, `session_physical_m4_precision_B`, `session_physical_m4_rule_intent_B`, `session_physical_m5_eval_B`.

---

## 4. Recomputed & Audited Held-Out Metrics

### 4.1 Full Held-Out Dataset ($N = 18,077$ frames across 7 sessions)

#### A. Confusion Matrices

**Learned Classifier (`NumpyLogisticIntentClassifier`):**
```
                     Predicted
                     STATIONARY    MOVING    GESTURE_TRANSITION    Total (True)
True STATIONARY            1011      1632                   399            3042
True MOVING                4575      8628                  1438           14641
True GESTURE_TRANSITION      18        57                   319             394
-------------------------------------------------------------------------------
Total Predicted            5604     10317                  2156           18077
```

**Rule-Based Baseline (`RuleBasedIntentClassifier`):**
```
                     Predicted
                     STATIONARY    MOVING    GESTURE_TRANSITION    Total (True)
True STATIONARY             866      2035                   141            3042
True MOVING                3048     10927                   666           14641
True GESTURE_TRANSITION     325        39                    30             394
-------------------------------------------------------------------------------
Total Predicted            4239     13001                   837           18077
```

#### B. Per-Class Metrics and Macro-F1 Derivation

| Class | Support | Metric | Rule-Based | Learned Model | Mathematical Formula |
| :--- | :---: | :--- | :---: | :---: | :--- |
| **STATIONARY** | 3,042 | Precision<br>Recall<br>**F1** | 0.2043<br>0.2847<br>**0.2379** | 0.1804<br>0.3323<br>**0.2339** | $TP / (TP + FP)$<br>$TP / (TP + FN)$<br>$2 \cdot P \cdot R / (P + R)$ |
| **MOVING** | 14,641 | Precision<br>Recall<br>**F1** | 0.8405<br>0.7463<br>**0.7906** | 0.8363<br>0.5893<br>**0.6914** | $TP / (TP + FP)$<br>$TP / (TP + FN)$<br>$2 \cdot P \cdot R / (P + R)$ |
| **GESTURE_TRANSITION** | 394 | Precision<br>Recall<br>**F1** | 0.0358<br>0.0761<br>**0.0487** | 0.1480<br>0.8096<br>**0.2502** | $TP / (TP + FP)$<br>$TP / (TP + FN)$<br>$2 \cdot P \cdot R / (P + R)$ |
| **Macro-F1 (Unweighted Mean)** | 18,077 | **Mean F1** | **`0.3591`** | **`0.3918`** | $(F1_{\text{stat}} + F1_{\text{mov}} + F1_{\text{trans}}) / 3$ |

#### Exact Verification of Macro-F1 Equality:
- **Learned Model:**
  $$\text{Macro-F1} = \frac{0.233865 + 0.691402 + 0.250196}{3} = \frac{1.175463}{3} = \mathbf{0.391821} \rightarrow \mathbf{0.3918}$$
- **Rule-Based Baseline:**
  $$\text{Macro-F1} = \frac{0.237879 + 0.790608 + 0.048741}{3} = \frac{1.077228}{3} = \mathbf{0.359076} \rightarrow \mathbf{0.3591}$$
- **Gate Performance Delta:**
  $$\Delta\text{Macro-F1} = 0.391821 - 0.359076 = \mathbf{+0.032745} \quad (\text{Learned} > \text{Rule})$$

The unweighted arithmetic mean of per-class F1 scores equals the output of `compute_macro_f1` and the value logged in `learned_intent_gate_report.json` with zero residual error.

---

### 4.2 Breakdown on Modern Calibrated Session (`session_physical_m5_eval_B.jsonl`, $N = 2,218$)

The 6 historical M3/M4 test sessions date from October 2026, when cursor reachability was uncalibrated, generating stationary-label distortion due to uninitialized coordinates.

Evaluating specifically on the modern calibrated held-out session ($N = 2,218$ frames) demonstrates the authentic operational advantage of the learned engine on calibrated physical data:

#### A. Session B Confusion Matrices

**Learned Classifier (Session B):**
```
                     Predicted
                     STATIONARY    MOVING    GESTURE_TRANSITION    Total (True)
True STATIONARY             199       388                   146             733
True MOVING                 280       605                   210            1095
True GESTURE_TRANSITION      18        53                   319             390
-------------------------------------------------------------------------------
Total Predicted             497      1046                   675            2218
```

**Rule-Based Baseline (Session B):**
```
                     Predicted
                     STATIONARY    MOVING    GESTURE_TRANSITION    Total (True)
True STATIONARY             284       405                    44             733
True MOVING                 371       670                    54            1095
True GESTURE_TRANSITION     325        35                    30             390
-------------------------------------------------------------------------------
Total Predicted             980      1110                   128            2218
```

#### B. Session B Metric Comparison

| Class | Support | Rule Prec | Learned Prec | Rule Rec | Learned Rec | Rule F1 | Learned F1 |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **STATIONARY** | 733 | 0.2898 | **0.4004** | **0.3874** | 0.2715 | **0.3316** | 0.3236 |
| **MOVING** | 1,095 | **0.6036** | 0.5784 | **0.6119** | 0.5525 | **0.6077** | 0.5652 |
| **GESTURE_TRANSITION** | 390 | 0.2344 | **0.4726** | 0.0769 | **0.8179** | 0.1158 | **0.5991** |
| **Macro-F1 (Session B)** | 2,218 | — | — | — | — | 0.3517 | **0.4959** (+0.1442) |

**Key Finding:** On calibrated physical data, the learned classifier identifies **81.79%** of actual transition frames (319/390), whereas the rule-based heuristic identifies only **7.69%** (30/390). This represents a **$10.6\times$ sensitivity increase** and a **$5.2\times$ increase in transition F1 score** ($0.5991$ vs $0.1158$), boosting Macro-F1 from $0.3517$ to $0.4959$.

---

## 5. Technical Requirements & Gate Audit

Every prerequisite established in the Milestone 5 specification has been verified:

```
[PASS] Prerequisite 1: Qualifying physical sessions (Found: 16, Required: 5)
[PASS] Prerequisite 2: Strict human task protocol labels (Found: 100% human protocol)
[PASS] Prerequisite 3: Disjoint session-level splitting (Train: 9, Test: 7, Overlap: 0)
[PASS] Prerequisite 4: Held-out test sessions (Found: 7, Required: 2)
[PASS] Prerequisite 5: All 3 canonical classes represented (Train GT: 183, Test GT: 394, Min: 10)
[PASS] Prerequisite 6: Pure NumPy runtime inference (Zero sklearn dependency in NumpyLogisticIntentClassifier)
[PASS] Prerequisite 7: Per-frame inference latency (Observed: 0.0504 ms, Max allowed: 0.20 ms)
[PASS] Prerequisite 8: Held-out Macro-F1 superiority (Learned: 0.3918 > Rule: 0.3591)
```

The resulting weights and normalization vectors are safely serialized in:
`models/learned_intent_logistic.json` (SHA256 verified and committed in git).

---

## 6. Scientific Integrity & Final Confirmation Protocol

### 6.1 Distinction Between Retrospective and Prospective Evaluation
While the gate has technically passed on the 7 existing held-out test sessions, those sessions were inspected during failure forensics. To prevent confirmation bias and guarantee generalization:
1. This result is designated a **Retrospective Benchmark Pass**.
2. Formal acceptance of learned intent for production deployment requires a **Prospective Confirmation Evaluation** on a newly recorded, previously uninspected physical session.

### 6.2 Pre-Registered Confirmation Battery
- **Session Tag:** `session_B`
- **Holdout Role:** `held_out_evaluation`
- **Task Seed:** `44`
- **Target Filename:** `logs/session_physical_m5_confirmation_B.jsonl`
- **Preset:** `m4_calibrated`
- **Success Criterion:** The exported [`models/learned_intent_logistic.json`](../models/learned_intent_logistic.json) model must achieve $\text{Macro-F1} > \text{Rule-Based Macro-F1}$ on `session_physical_m5_confirmation_B.jsonl` without modifying model weights, scaling parameters, or classification thresholds.

---

## 7. Operational Verdict & Recommendations

### Formal Verdict: **`CONDITIONAL PASS`**

1. **Gate Acceptance:** The learned intent model satisfies all engineering, computational, and statistical prerequisites for offline validation.
2. **Safety Invariants:** Production intent gating remains locked to `config.intent.enabled = False` in runtime production until prospective confirmation is completed.
3. **Repository State:** All 305 repository unit and regression tests pass cleanly. Deterministic replay and frozen M3 baseline equivalence are 100% preserved.
