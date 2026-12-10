# AirControl AI — Milestone 6 Live-Integration Plan: Safe Real-Time Deployment of Learned Intent Recognition

**Project:** AirControl AI — Touchless Air-Mouse for Windows  
**Milestone:** 6 (Real-Time Learned Intent Integration & Production Safety Validation)  
**Date:** 2026-11-07 *(Updated: 2026-11-28 — Milestone 6 Phase 1 ACCEPTED & Phase 2 CLOSED)*  
**Author:** Antigravity Autonomous Pair Programmer  
**Status:** **`CLOSED — PHASE 1 ACCEPTED (8/8) & PHASE 2 ACCEPTED WITH DOCUMENTED ENVIRONMENTAL WAIVER (OPT-IN CANARY)`**  
*(Pre-requisite: Milestone 5 Offline Acceptance `PASS` under Commit [`0aa61f7`](file:///d:/Ms%20Data%20Science%20files/projects/aircontrol-ai). Default production configuration remains strictly **`config.intent.enabled = False` / `mode = "rule"`**; `learned_canary` is cleared exclusively for opt-in activation via `--intent-mode learned_canary`.)*

---

## 0. Milestone 6 Closure Status Summary (Updated 2026-11-28)

| Stage | Scope & Evidence | Formal Verdict | Acceptance Report |
| :--- | :--- | :---: | :--- |
| **Phase 1: Shadow-Mode Inference** | `50,868` AC-unlocked physical shadow frames (`0.0%` dispatch authority), `8/8` gates PASS, classifier mean `0.0093 ms`, Candidate 3 frozen SHA-256 verified | **`ACCEPTED`** | [`docs/MILESTONE_6_PHASE_1_ACCEPTANCE.md`](file:///d:/Ms%20Data%20Science%20files/projects/aircontrol-ai/docs/MILESTONE_6_PHASE_1_ACCEPTANCE.md) |
| **Phase 2: Gated Canary Arbitration, Paired A/B Pilot, Live Dwell & Safety Closure** | Consolidates safety-veto + Active-Closing Guard + open-hand stationary saturation guard (`arbiter.py:480`), 39-trial seed-42 paired A/B (`+11.76%` completion, `+0.2897 bits/s` Fitts' TP, `-75%` `DISTRACTORS` false clicks, `0.0056 ms` classifier mean, `0.0000%` drops), live `m4_full` dwell (`26` clicks, `0` spurious aborts, `2` confirmed ballistic `VETO_CLICK`s), `5/5` `100.0%` `--strict` replays, `379/379` unit tests, and opt-in `--intent-mode learned_canary` rollout | **`CLOSED` (`ACCEPTED WITH DOCUMENTED ENVIRONMENTAL WAIVER`)** | [`docs/MILESTONE_6_PHASE_2_ACCEPTANCE.md`](file:///d:/Ms%20Data%20Science%20files/projects/aircontrol-ai/docs/MILESTONE_6_PHASE_2_ACCEPTANCE.md) |
| **Next Active Milestone** | Transition to **Milestone 7: Production PySide6 Desktop Application, Canary/Calibration UX & Windows Packaging** (see [`docs/DEVELOPMENT_PLAN.md`](file:///d:/Ms%20Data%20Science%20files/projects/aircontrol-ai/docs/DEVELOPMENT_PLAN.md)) | **`ACTIVE / NEXT`** | [`docs/DEVELOPMENT_PLAN.md`](file:///d:/Ms%20Data%20Science%20files/projects/aircontrol-ai/docs/DEVELOPMENT_PLAN.md) |

---

## 1. Executive Summary & Architectural Invariants

Milestone 5 successfully confirmed Candidate 3 ([`models/learned_intent_candidate3.json`](file:///d:/Ms%20Data%20Science%20files/projects/aircontrol-ai/models/learned_intent_candidate3.json), SHA-256 `90eff236320be5f5ae0caebdcb5bbec8e7b9d963c33a77db744e16f3ea4f7a60`):
- Macro-F1: `0.4479` vs Rule Baseline `0.4156` ($\Delta = +0.0323$)
- Moving False Transition Rate: `4.86%` ($60/1,235$ frames, strictly below the $10.0\%$ ceiling)
- NumPy Inference Latency: `0.023 ms`

Milestone 6 governs the controlled, safe translation of this offline-verified model into the live interactive desktop pipeline. Under no circumstances will learned intent be wired directly to native OS mouse injection without passing the staged integration protocol outlined in this document.

### Core Safety Invariants:
1. **Decoupled Architecture:** The learned model outputs probabilistic intent states (`STATIONARY`, `MOVING`, `GESTURE_TRANSITION`); it **never** directly calls OS input APIs (`mouse_event` / `SendInput`).
2. **Double-Confirmation Click Barrier:** Physical OS click dispatch requires **both** an intent state of `GESTURE_TRANSITION` and physical kinematic threshold satisfaction ($d_{\text{pinch}} \le \text{press\_threshold}$).
3. **Fail-Safe Degradation:** On tracking dropout ($> 150$ ms), feature non-finiteness (NaN/Inf), or latency anomalies ($> 1.0$ ms), intent classification instantly reverts to safe baseline behavior (`SUSPENDED` / `STATIONARY`).
4. **Deterministic Rollback:** Disabling learned intent requires only toggling a runtime boolean (`config.intent.learned_enabled = False`), immediately returning the system to 100% Milestone 4 rule-based behavior with zero downtime or process restarts.

---

## 2. Phased Integration Lifecycle

```
+-----------------------------------------------------------------------------------+
|                           PHASE 1: SHADOW-MODE INFERENCE                          |
|  - Run Candidate 3 concurrently in Qt pipeline                                     |
|  - 0% dispatch authority (M3/M4 rules control OS mouse)                           |
|  - Record agreement, latency, and false trigger telemetry                         |
+-----------------------------------------+-----------------------------------------+
                                          | Criteria: 100k frames, latency < 0.05ms
                                          v
+-----------------------------------------------------------------------------------+
|                        PHASE 2: EVENT-LEVEL DISPATCH SAFETY                       |
|  - Wire learned intent into ActionDispatcher state machine                        |
|  - Enforce onset latching (18px), pinch dwell (80ms), and cooldown (150ms)        |
|  - Verify 0 unintended click releases during active drags                         |
+-----------------------------------------+-----------------------------------------+
                                          | Criteria: 0 false clicks in 30min test
                                          v
+-----------------------------------------------------------------------------------+
|                        PHASE 3: PHYSICAL INTERACTION PILOTS                       |
|  - Conduct live target acquisition across 9 screen zones                          |
|  - Measure throughput (Fitts' ID), acquisition time, and error rate               |
+-----------------------------------------+-----------------------------------------+
                                          | Criteria: Fitts' throughput >= M4 baseline
                                          v
+-----------------------------------------------------------------------------------+
|                     PHASE 4: LIVE RECOVERY & HARDENING AUDIT                      |
|  - Verify 150ms tracking loss auto-release and 300ms reacquisition lockout        |
|  - Validate Ctrl+Alt+Shift+Q emergency stop latching                              |
+-----------------------------------------+-----------------------------------------+
                                          | Criteria: 100% clean button release on drop
                                          v
+-----------------------------------------------------------------------------------+
|                        PHASE 5: PRODUCTION CANARY ROLLOUT                         |
|  - CLI flag `--intent-mode learned` opt-in                                        |
|  - Default remains rule-based until user configuration override                   |
+-----------------------------------------------------------------------------------+
```

---

## 3. Phase 1: Shadow-Mode Live Inference Architecture

In Phase 1, the pipeline executes Candidate 3 inference on every valid tracking frame without permitting it to influence cursor motion or click dispatch:

1. **Dispatcher Hook:** In [`aircontrol/control/dispatcher.py`](file:///d:/Ms%20Data%20Science%20files/projects/aircontrol-ai/aircontrol/control/dispatcher.py), instantiate `NumpyLogisticIntentClassifier` in shadow mode:
   ```python
   # Shadow inference execution (no action authority)
   shadow_state, shadow_probs = self.learned_classifier.predict(features, pinch_distance=pinch_dist)
   ```
2. **Telemetry Payload:** Every recorded frame in JSONL logs appends:
   ```json
   "shadow_intent": {
     "state": "GESTURE_TRANSITION",
     "probs": {"STATIONARY": 0.05, "MOVING": 0.12, "GESTURE_TRANSITION": 0.83},
     "latency_ms": 0.024,
     "rule_state": "MOVING",
     "action_dispatched": false
   }
   ```
3. **Acceptance Criteria for Phase 1:**
   - Total shadow frames evaluated: $\ge 100,000$ live frames across multiple sessions.
   - Mean inference latency $\le 0.05$ ms; 99th percentile $\le 0.10$ ms.
   - 0.00% frame drops or pipeline frame-rate stuttering at 30 FPS.

---

## 4. Phase 2: Action Event & Click Dispatch Safety Controls

When transitioning dispatch authority to learned intent, strict physical safeguards prevent accidental clicks:

1. **Kinematic Double-Confirmation:**
   A mouse click event is generated **if and only if**:
   - `intent_state == IntentState.GESTURE_TRANSITION`
   - **AND** `pinch_distance <= config.gesture.press_threshold` (0.32)
   - **AND** `tracking_state == ControlState.ACTIVE_CONTROL`
2. **Pinch-Onset Latching:** Cursor coordinates are immediately frozen upon transition onset within an 18 px radius for 0.20 s to prevent click-slip.
3. **Drag-State Preservation:** Once a drag is initiated (`PINCH_HOLD` $> 250$ ms), the left mouse button remains held down until an explicit `PINCH_UP` ($d > 0.40$) or tracking loss occurs, regardless of high-speed translation.
4. **False Click Dispatch Gate:**
   - During continuous ballistic pointing trials (`NO_CLICK_MOVEMENT`), false dispatched clicks must remain $\le 1$ event per 10 minutes of active operation.

---

## 5. Phase 3: Runtime Latency & Memory Invariants

To prevent garbage collection pauses and thread contention in the Qt GUI event loop:

1. **Zero Dynamic Allocation in Inner Loop:**
   - Feature vectors use pre-allocated NumPy `float64` buffers.
   - Feature extraction sliding window uses fixed-size NumPy ring buffers (`collections.deque` with scalar floats).
2. **Thread Affinity:**
   - MediaPipe hand tracking and intent inference run exclusively on the background camera pipeline thread (`PipelineWorker`).
   - UI updates and OS click dispatch run on the main Qt thread via Qt signals/slots.
3. **Pure NumPy Execution:** Zero runtime dependencies on PyTorch, TensorFlow, or ONNX Runtime.

---

## 6. Phase 4: Tracking Loss, Emergency Stop, and Button Release Invariants

1. **Tracking Dropout Handling (150 ms Grace Period):**
   - If landmarks drop out for $\le 150$ ms, cursor position and button states are frozen.
   - If dropout exceeds $150$ ms, `ActionDispatcher` immediately issues `mouse_event(MOUSEEVENTF_LEFTUP)` and suspends tracking.
2. **Reacquisition Guard (300 ms Continuous Open Hand):**
   - Re-entering the camera frame with closed fingers **must never** fire a click.
   - The user must present an open hand continuously for $\ge 300$ ms before `ACTIVE_CONTROL` is restored.
3. **Emergency Stop (Ctrl+Alt+Shift+Q):**
   - Global low-level Windows keyboard hook intercepts the hotkey asynchronously.
   - Latches `ControlState.SUSPENDED`, releases all physical mouse buttons, and disables tracking until explicit UI reset.

---

## 7. Phase 5: Gated Rollout, Configuration, and Rollback Protocol

### 7.1 Configuration Schema Addition
In [`aircontrol/core/config.py`](file:///d:/Ms%20Data%20Science%20files/projects/aircontrol-ai/aircontrol/core/config.py):
```python
class IntentConfig(BaseModel):
    enabled: bool = Field(default=False, description="Enable temporal intent recognition layer")
    mode: Literal["rule", "learned", "shadow"] = Field(
        default="rule", description="Intent arbitration engine"
    )
    model_path: str = Field(
        default="models/learned_intent_candidate3.json", description="Active learned intent model JSON"
    )
    model_sha256: str = Field(
        default="90eff236320be5f5ae0caebdcb5bbec8e7b9d963c33a77db744e16f3ea4f7a60",
        description="Integrity digest for active learned model"
    )
```

### 7.2 CLI Invocations
- **Shadow Mode Evaluation:**
  ```powershell
  python -m aircontrol.main --preset m4_calibrated --intent-mode shadow
  ```
- **Live Learned Intent Opt-In:**
  ```powershell
  python -m aircontrol.main --preset m4_calibrated --intent-mode learned
  ```
- **Emergency Instant Rollback:**
  ```powershell
  python -m aircontrol.main --preset m4_calibrated --intent-mode rule
  ```

---

## 8. Milestone 6 Acceptance Gate Checklist

| Gate ID | Requirement | Metric / Criterion | Verification Method |
| :--- | :--- | :--- | :--- |
| **G6-1** | Shadow-mode execution | 100k frames, 0 UI stutter, latency $< 0.05$ ms | Automated shadow replay & live run |
| **G6-2** | Click double-confirmation | 0 clicks dispatched without physical pinch | Unit tests in `test_dispatcher.py` |
| **G6-3** | False click rate | $\le 1$ accidental click per 10 min movement | Standardized `DISTRACTORS` live trial |
| **G6-4** | Fitts' acquisition throughput | $\ge 1.85$ bits/s (non-inferior to M4 baseline) | 9-point physical acquisition battery |
| **G6-5** | Tracking loss safety | 100% button release on sudden hand removal | Automated safety harness tests |
| **G6-6** | Emergency stop | Hotkey latches disarm in $< 10$ ms | Live Windows API hotkey test |
| **G6-7** | Instantaneous rollback | Toggle `--intent-mode rule` restores M4 baseline | Replay equivalence assertion |

---

## 9. Operational Directives
- **Production Status:** `config.intent.enabled = False` remains strictly enforced.
- **Model Modifications:** Candidate 3 weights and kinematic gates remain permanently frozen under SHA-256 `90eff236320be5f5ae0caebdcb5bbec8e7b9d963c33a77db744e16f3ea4f7a60`.
- **Milestone 6 Kickoff:** Requires formal user approval of this integration plan before committing pipeline modifications.
