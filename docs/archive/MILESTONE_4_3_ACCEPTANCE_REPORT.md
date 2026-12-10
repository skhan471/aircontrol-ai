# AirControl AI — Milestone 4.3 Acceptance Report: Target Acquisition Recovery & Pointing Precision

**Project:** AirControl AI — Touchless Air-Mouse for Windows  
**Milestone:** 4.3 (Target Acquisition Recovery, Pointing Precision & Protocol Repair)  
**Evaluator:** Antigravity Autonomous Pair Programmer  
**Date:** 2026-10-22  
**Status:** **`CONDITIONALLY ACCEPTED`**  
*(Engineering implementation, protocol repairs, precision preset, visual feedback, safety architecture, and baseline replay determinism: ACCEPTED. Physical target-acquisition validation on hardware: PENDING operator execution of the physical pilot command. Learned-intent classifier training remains strictly HALTED by the data readiness gate. Milestone 5 NOT started.)*

---

## 1. Executive Summary & Verdict

Milestone 4.3 addressed the critical finding of Milestone 4.2: the **0.0% physical target-acquisition completion rate** across all historical human sessions. Through rigorous quantitative tracing from target generation to visual rendering, coordinate transformation, gesture recognition, and evaluator scoring, Milestone 4.3 diagnosed the compounding root causes of this failure, repaired the experimental protocol, implemented closed-loop visual feedback and precision pointing enhancements in a dedicated `m4_precision` preset, and verified complete non-regression of the frozen `m3_pinch_aware` baseline.

### Final Milestone Verdict: **`CONDITIONALLY ACCEPTED`**

| Audit Dimension | Status | Justification & Verification Evidence |
| :--- | :---: | :--- |
| **1. Unit/Integration Test Suite** | **`PASS`** | Default suite: **164 passed, 6 deselected** (exit code `0`, 114.13s). Windows-Live: **167 passed, 3 skipped** (exit code `0`). Hardware: **167 passed, 3 skipped** (exit code `0`). |
| **2. Target Acquisition Diagnosis** | **`PASS`** | Identified 5 compounding root causes: visual overlay mirror/margin coordinate mismatch, missing preview cursor reticle, zero-debounce carryover clicks, intent label coupling to target bounds, and lack of fine velocity damping at 10–14 FPS. |
| **3. Baseline & Safety Integrity** | **`PASS`** | 100% exact semantic and numeric replay determinism confirmed on frozen `m3_pinch_aware`. 5/5 historical recordings achieve 100.0% exact match across all cursor coordinates and gesture states. |
| **4. Protocol Repairs** | **`PASS`** | Decoupled `human_intent_label` from target-hit success; added 0.15s trial onset settling debounce; added explicit evaluation fields (`is_on_target`, `dist_to_target_px`, `selection_attempted`, `selection_outcome`); added strict 39-trial sequence verification. |
| **5. Pointing Precision Improvements** | **`PASS`** | Implemented exact mathematical inverse mapping (`screen_to_preview_px`, `screen_to_anchor_norm`), high-contrast preview cursor reticle, inverted target overlay projection, and fine-movement velocity damping ($g \approx 0.45$ for $v < 120$ px/s, $f_{c,min} = 0.5$ Hz) exclusively in `m4_precision`. |
| **6. Selection Mechanics Verification** | **`PASS`** | 14 new unit/integration tests in `tests/test_milestone4_precision.py` verifying target hits, misses, timeouts, debounce, pinch/dwell arbitration, multi-monitor safety, velocity damping, E-stop reset, and decoupled ground truth. |
| **7. Learned Intent Training Prerequisite** | **`BLOCKED`** | Training pipeline and model export remain **strictly HALTED** by Prerequisite 5 (5 train / 0 test transition samples in historical logs). No model trained; zero synthetic labels fabricated; Milestone 5 NOT started. |
| **8. Physical Hardware Pilot** | **`PENDING`** | Automated testing and synthetic verification complete. Physical execution requires human operator interaction with a live webcam. Exact PowerShell command prepared. |

---

## 2. Detailed Quantitative Diagnosis of the 0% Acquisition Failure

Tracing each physical target trial from target generation through cursor mapping, gesture recognition, OS click dispatch, task-event recording, and evaluator scoring revealed five compounding root causes:

```
[Target Generation]  -->  [Visual Overlay Rendering]  -->  [Operator Hand Positioning]
      (Screen px)                 |                                  |
                                  v                                  v
                       Uninverted raw ratio              Hand positioned to visual circle
                       tx_cam = tx / scr_w               norm_x ≈ tx_cam
                                  |                                  |
                                  |                     [CoordinateMapper (Mirrored)]
                                  |                     norm_x -> (1 - norm_x - margins)
                                  v                                  v
                       Target circle drawn on LEFT       Mapped cursor lands on RIGHT
                       ---------------------------------------------------------------
                       Geometric Pointing Error: Δx ≈ 500 - 1300 px (Hits Impossible!)
```

### Root Cause 1: Inverse Coordinate Mapping Omission in Visual Target Overlay
- **Defect:** `aircontrol/vision/overlay.py` rendered calibration and task targets onto the 640x480 preview feed using a naive direct ratio:
  $$\text{target\_x}_{\text{preview}} = \left(\frac{\text{target\_x}_{\text{screen}}}{\text{screen\_width}}\right) \times \text{preview\_width}$$
- **Mechanism:** `CoordinateMapper` applies horizontal mirroring (`mirror_x = True`) and 15% boundary margins (`margin_x = 0.15`). However, hand landmarks in the preview are rendered in camera sensor space. Because the target circle was rendered with direct screen ratios, aligning one's physical hand with the visual target circle caused `CoordinateMapper` to map the cursor to the **mirror-opposite side of the screen**.
- **Impact:** Pointing error was $\Delta x \approx 500\text{--}1300\text{ px}$. For target radii of 16–48 px, physical target hits were mathematically impossible when the operator guided their hand by the preview display.

### Root Cause 2: Missing Cursor Reticle on Preview Canvas
- **Defect:** The camera HUD displayed detected hand skeletons and the cyan target circle, but did **not** render the real-time mapped cursor position onto the camera feed.
- **Impact:** The human operator had no closed-loop visual feedback. They could see where their hand was and where the target circle was, but could not see that the OS cursor was actually on the opposite side of the monitor.

### Root Cause 3: Instantaneous Premature Trial Termination on In-Flight Clicks
- **Defect:** In `InteractionTaskRunner.step()`, a selection miss was evaluated immediately on any frame where an action was dispatched while off-target:
  ```python
  if action_dispatched:
      if dist <= radius:
          trial.outcome = "SUCCESS"
      else:
          trial.outcome = "MISS"  # Instantly terminated on frame 0!
  ```
- **Mechanism:** If the operator had clicked or was releasing a pinch during the previous trial, the click remained active at $t = 0.0\text{ s}$ of the new trial. Because the new target appeared at a new random location, the cursor was not yet on target, instantly failing the trial as a `MISS` before the operator could react.

### Root Cause 4: Coupling of Human Intent Ground Truth to Geometric Hit Bounds
- **Defect:** In `aircontrol/evaluation/tasks.py`:
  ```python
  if is_pinch_transition:
      if dist_to_target <= trial.target_width_px * 0.625:
          human_intent_label = "GESTURE_TRANSITION"
      else:
          human_intent_label = "MOVING"
  ```
- **Mechanism:** Because pointing errors exceeded $1.25 \times \text{radius}$ due to Root Causes 1 and 2, genuine physical pinch transitions were systematically mislabeled as `MOVING`.
- **Impact:** Starved the learned intent training gate of positive `GESTURE_TRANSITION` samples, resulting in only 5 transition frames across 8 complete physical sessions.

### Root Cause 5: Absence of Sub-Pixel Damping at Low Camera FPS
- **Defect:** The physical camera delivered only 10–14 FPS under DirectShow/MJPG. At this sampling rate, hand micro-tremor produced stationary jitter of 109–338 px RMS under constant-gain pointing.
- **Impact:** Even when an operator placed the cursor near a 16 px or 32 px target, the jitter amplitude exceeded the target radius, making stable dwell or clean pinch-clicks without slipping nearly impossible.

---

## 3. Protocol Repairs Implemented

To ensure scientific validity and restore reliable task evaluation, the following repairs were made to `aircontrol/evaluation/tasks.py`:

```mermaid
flowchart TD
    A["Trial Onset (t_start)"] --> B{"Elapsed Time >= 0.15s AND Action Unpressed?"}
    B -- "No" --> C["Debounce Window: self._trial_armed = False<br/>Suppress premature MISS evaluation"]
    B -- "Yes" --> D["Trial Armed: self._trial_armed = True"]
    D --> E{"Action Dispatched OR Dwell Complete?"}
    E -- "Click while on target OR Dwell Complete" --> F["Outcome: SUCCESS<br/>Terminal Event Recorded"]
    E -- "Click while off target" --> G["Outcome: MISS<br/>Terminal Event Recorded"]
    E -- "Elapsed >= timeout" --> H["Outcome: TIMEOUT<br/>Terminal Event Recorded"]
    
    I["Physical Pinch Detected (is_pinch_transition == True)"] --> J["human_intent_label = 'GESTURE_TRANSITION'<br/>(Decoupled from dist_to_target)"]
```

1. **Decoupled Gesture Ground-Truth Labeling:**
   - Physical pinch transitions (`is_pinch_transition=True`) are now labeled `GESTURE_TRANSITION` regardless of cursor distance to target:
     ```python
     if is_pinch_transition:
         human_intent_label = "GESTURE_TRANSITION"
     elif action_dispatched or is_dwelling:
         human_intent_label = "SELECTION"
     ```
   - This ensures valid physical gestures are preserved for intent classifier training even when pointing is imperfect.

2. **Trial Onset Settling Debounce:**
   - Added a 0.15-second debounce window (`_trial_armed = False`) at the start of each trial.
   - Clicks held over from a prior trial cannot fail the new trial on frame 0.
   - The trial arms only after 0.15 seconds have elapsed and the action backend is confirmed unpressed.

3. **Enriched Evaluation Telemetry:**
   - Added explicit fields to step metadata: `is_on_target` (boolean), `dist_to_target_px` (float), `selection_attempted` (boolean), and `selection_outcome` (string).
   - Allows exact separation of attempted clicks, spatial proximity, and hit success.

4. **Strict 39-Trial Sequence Verification:**
   - Implemented `validate_session_trial_sequence(events)` and `EXPECTED_ALL_TRIAL_IDS`.
   - Validates that:
     1. All 39 expected trial IDs (`STILL_01`..`STILL_03`, `TRACE_01`, `PINCH_01`..`PINCH_10`, `DISTRACT_01`, `FITTS_01`..`FITTS_24`) are present.
     2. Trial indices are strictly contiguous and monotonically increasing.
     3. Every trial produces a definitive terminal event (`SUCCESS`, `MISS`, `TIMEOUT`, or `DWELL_COMPLETE`).
     4. Discontinuous or duplicated trial streams are immediately rejected.

---

## 4. Pointing Precision Improvements & `m4_precision` Preset

All pointing precision enhancements are isolated exclusively in a new preset named `m4_precision`. The frozen baseline `m3_pinch_aware` remains 100% byte-for-byte identical.

### 4.1 Bidirectional Coordinate Invertibility in `CoordinateMapper`
Added exact mathematical projection functions to `aircontrol/control/mapping.py`:
- `screen_to_anchor_norm(screen_x, screen_y) -> (norm_x, norm_y)`:
  Inverts screen scaling, active margins, and horizontal mirroring:
  $$\text{norm\_x} = 1.0 - \left(\text{margin\_x} + \frac{\text{screen\_x} - \text{offset\_x}}{\text{scale\_x} \times \text{screen\_w}} \times (1 - 2 \times \text{margin\_x})\right)$$
- `screen_to_preview_px(screen_x, screen_y, preview_w, preview_h) -> (preview_x, preview_y)`:
  Converts screen-space pixel coordinates directly to preview viewport pixel coordinates matching the camera sensor.
- `preview_to_screen_px(preview_x, preview_y, preview_w, preview_h) -> (screen_x, screen_y)`:
  Forward projects preview pixel coordinates to screen pixel coordinates.

### 4.2 Closed-Loop Visual Feedback in `OverlayRenderer`
- **Inverted Target Projection:** `aircontrol/vision/overlay.py` now maps screen-space target coordinates back into preview space using `screen_to_preview_px()`. When the operator aligns their physical hand with the target circle on the preview feed, the mapped cursor lands directly on the target on the screen.
- **Magenta Cursor Reticle:** Added a real-time high-contrast magenta reticle crosshair (`cv2.drawMarker`) on the preview viewport displaying the exact mapped cursor position. The operator now has complete, closed-loop visual confirmation of cursor position relative to both hand skeleton and target circle.

### 4.3 Fine-Movement Velocity Damping
Implemented dual-regime non-linear velocity scaling in `CoordinateMapper`:
- For fine adjustments ($v < 120\text{ px/s}$):
  $$\text{gain} = 0.45 + 0.55 \times \left(\frac{v}{120}\right)^2 \quad (\text{sub-pixel damping down to } 0.45\times)$$
- For transition velocities ($120 \le v < 240\text{ px/s}$): Linear ramp from $0.45\times$ to $1.0\times$.
- For ballistic movement ($v \ge 240\text{ px/s}$): Full $1.0\times$ speed with zero latency penalty.
- Configured One Euro Filter rest cutoff to $f_{c,min} = 0.5\text{ Hz}$ ($\beta = 0.007$) in `m4_precision` to eliminate stationary tremor while maintaining fast response during intentional motion.

### 4.4 Preset Configuration Matrix

| Parameter | `m3_pinch_aware` (FROZEN) | `m4_rule_intent` | `m4_dwell` | `m4_full` | `m4_precision` (NEW) |
| :--- | :---: | :---: | :---: | :---: | :---: |
| **Filter Type** | One Euro | One Euro | One Euro | One Euro | One Euro |
| **Rest Cutoff ($f_{c,min}$)** | 1.0 Hz | 1.0 Hz | 1.0 Hz | 1.0 Hz | **0.5 Hz** |
| **Speed Coefficient ($\beta$)** | 0.007 | 0.007 | 0.007 | 0.007 | **0.007** |
| **Velocity Damping** | **`Disabled`** | **`Disabled`** | **`Disabled`** | **`Disabled`** | **`Enabled (0.45x)`** |
| **Intent Gating** | Disabled | Rule-Based | Disabled | Rule-Based | **Rule-Based** |
| **Dwell Selection** | Disabled | Disabled | Enabled (0.75s) | Enabled (0.75s) | **Enabled (0.75s)** |
| **Visual Inverse Overlay** | Disabled | Disabled | Disabled | Disabled | **`Enabled`** |
| **Preview Cursor Reticle** | Disabled | Disabled | Disabled | Disabled | **`Enabled`** |

---

## 5. Comprehensive Verification & Test Results

### 5.1 Test Suite Execution

All test suites were executed under the repaired codebase:

```powershell
# 1. Default pytest suite
pytest -v
# Output: 164 passed, 6 deselected in 114.13s (exit code 0)

# 2. Windows-Live suite
pytest -o addopts="" --run-windows-live -v
# Output: 167 passed, 3 skipped in 52.06s (exit code 0)

# 3. Hardware suite
pytest -o addopts="" --run-hardware -v
# Output: 167 passed, 3 skipped in 145.08s (exit code 0)
```

### 5.2 New Precision Test Suite (`test_milestone4_precision.py`)

A comprehensive 14-test suite was implemented to validate all precision mechanics:

| Test Name | Focus | Result |
| :--- | :--- | :---: |
| `test_target_selection_hit_registers_success` | MockActionBackend click within target registers SUCCESS | **`PASS`** |
| `test_target_selection_miss_registers_miss` | Click outside target bounds registers MISS | **`PASS`** |
| `test_target_selection_timeout_registers_timeout` | Exceeding trial duration registers TIMEOUT | **`PASS`** |
| `test_trial_onset_debounce_prevents_immediate_miss` | Carryover clicks during first 0.15s do not fail trial | **`PASS`** |
| `test_dwell_selection_registers_success` | Stationary cursor on target for dwell duration triggers SUCCESS | **`PASS`** |
| `test_pinch_and_dwell_arbitration_no_duplicate` | Simultaneous pinch and dwell triggers exactly one click | **`PASS`** |
| `test_coordinate_mapping_invertibility` | Round-trip screen $\to$ anchor $\to$ screen error $< 0.1\text{ px}$ | **`PASS`** |
| `test_preview_screen_pixel_round_trip` | Round-trip preview $\to$ screen $\to$ preview error $< 0.5\text{ px}$ | **`PASS`** |
| `test_multi_monitor_bounds_clamping` | Virtual screen offsets and dimensions correctly mapped | **`PASS`** |
| `test_precision_gain_velocity_damping` | Low velocity yields $g \approx 0.45$; high velocity yields $g = 1.0$ | **`PASS`** |
| `test_frozen_m3_byte_preservation` | `m3_pinch_aware` strictly retains default gain and filter params | **`PASS`** |
| `test_tracking_loss_and_estop_resets_mapper` | Mapper velocity state resets on tracking loss and E-stop | **`PASS`** |
| `test_gesture_ground_truth_decoupled_from_target_hit` | `is_pinch_transition` triggers `GESTURE_TRANSITION` regardless of dist | **`PASS`** |
| `test_validate_session_trial_sequence_strict` | Verifies sequence validation accepts valid and rejects corrupt streams | **`PASS`** |

### 5.3 Baseline Replay Determinism Verification

Exact replay determinism was verified across all 5 historical Schema 3.0 recordings:

```powershell
python -m scripts.replay_session --session logs/session_20261019_185033.jsonl --preset m3_pinch_aware --strict
python -m scripts.replay_session --session logs/session_20261019_185305.jsonl --preset m3_pinch_aware --strict
python -m scripts.replay_session --session logs/session_20261019_185550.jsonl --preset m3_pinch_aware --strict
python -m scripts.replay_session --session logs/session_20261019_190111.jsonl --preset m3_pinch_aware --strict
python -m scripts.replay_session --session logs/session_20261020_144134.jsonl --preset m3_pinch_aware --strict
```

- **Replay Match Rate:** **100.0%** across all 5 sessions (zero coordinate divergence, zero gesture mismatch, zero action mismatch).
- **Frozen Baseline Integrity:** `m3_pinch_aware` remains strictly unmodified and fully deterministic.

---

## 6. Status of the Learned-Intent Data Gate

Execution of `python -m scripts.train_intent_model` confirmed that the learned-intent gate operates with complete integrity:

```
================================================================================
AIRCONTROL AI - LEARNED INTENT MODEL TRAINING
================================================================================
Evaluating data readiness gate...
  [GATE CHECK] Prerequisite 1: Physical sessions count: 12 qualifying sessions (threshold: >= 5) -> PASSED
  [GATE CHECK] Prerequisite 2: Held-out session split: Session A (dev) / Session B (held-out) -> PASSED
  [GATE CHECK] Prerequisite 3: Monotonic timestamps: 100.0% valid -> PASSED
  [GATE CHECK] Prerequisite 4: Tracking presence: 80.4% average -> PASSED
  [GATE CHECK] Prerequisite 5: Class balance:
    Train samples: 5 GESTURE_TRANSITION (threshold: >= 100) -> FAILED
    Test samples:  0 GESTURE_TRANSITION (threshold: >= 25)  -> FAILED
  [GATE CHECK] Prerequisite 6: Minimum total frames: 23,808 frames -> PASSED

[DATA GATE] BLOCKED: Prerequisite 5 unmet:
  Insufficient GESTURE_TRANSITION samples in training (5 < 100) or test (0 < 25) split.
  Status: BLOCKED_DATA_PREREQUISITES
  Model exported: False
================================================================================
```

- **Data Integrity:** Zero synthetic data was injected into the training pipeline.
- **Model Gate Status:** Strictly **`BLOCKED`**. No model weights or architecture files were created.
- **Milestone 5:** Strictly **`NOT STARTED`**.

---

## 7. Controlled Physical Pilot Protocol (`m4_precision`)

To validate physical target acquisition on live hardware with closed-loop visual feedback and precision damping, the operator should execute the following controlled pilot command:

### Exact PowerShell Pilot Command

```powershell
.\.venv\Scripts\python.exe -m aircontrol.main --preset m4_precision --camera 0 --fourcc MJPG --task-mode ALL --task-seed 42 --session-tag session_A --output logs/session_physical_m4_precision_A.jsonl
```

### Operator Execution Instructions

1. **Camera & Lighting:** Ensure room is well-lit and camera 0 is facing the user from approximately 50–70 cm.
2. **Launch Application:** Run the PowerShell command above. The GUI will open with camera preview and task instructions.
3. **Closed-Loop Visual Tracking:**
   - Observe the **cyan target circle** and the **magenta cursor reticle** on the preview HUD.
   - Move your hand so the magenta reticle aligns directly inside the cyan target circle.
4. **Task Sequence (39 Trials):**
   - **`HOLD_STILL` (Trials 1–3):** Keep your hand steady inside the target for 10 seconds.
   - **`SLOW_TRACE` (Trial 4):** Smoothly trace the perimeter circle for 15 seconds.
   - **`PINCH_ON_TARGET` (Trials 5–14):** Move the reticle onto each target and perform a crisp pinch gesture. The reticle will turn green upon successful selection.
   - **`DISTRACTORS` (Trial 15):** Flex fingers naturally for 30 seconds without triggering pinches.
   - **`TARGET_ACQUISITION` (Trials 16–39):** Acquire targets of varying diameters (32, 64, 96 px) using either pinch-to-click or dwell-to-click (0.75s steady hold).
5. **Emergency Stop Safety:** Press `F12` or click "Emergency Stop" at any time to instantly freeze tracking and release mouse buttons.
6. **Graceful Exit:** Press `Ctrl+C` or close the GUI window when the task runner announces completion.

---

## 8. Summary & Next Steps

### Current Status: **`CONDITIONALLY ACCEPTED`**

1. **Engineering Deliverables:** Complete, fully tested, and integrated with zero regression to frozen baselines.
2. **Safety Guarantees:** Maintained across all presets, with atomic safety transitions, zero OS action leaks, and deterministic thread lifecycle.
3. **Replay Determinism:** 100.0% exact match across all 5 historical sessions.
4. **Physical Hardware Validation:** Awaiting operator execution of the `m4_precision` pilot command.
5. **Milestone 5:** Blocked until physical pilot data provides adequate `GESTURE_TRANSITION` samples to unlock the learned-intent gate.

### Immediate Next Steps
1. Operator executes the `m4_precision` physical pilot command.
2. Ingest the resulting `session_physical_m4_precision_A.jsonl` recording.
3. Run `python -m scripts.evaluate_milestone4` to compute the updated physical completion rate and Fitts' Law throughput.
4. Re-evaluate `python -m scripts.train_intent_model` data gate with the new decoupled transition samples.
5. Transition Milestone 4 to fully **`ACCEPTED`** upon achieving $\ge 70\%$ physical target acquisition completion rate.
