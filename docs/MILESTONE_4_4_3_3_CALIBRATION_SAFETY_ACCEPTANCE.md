# AirControl AI — Milestone 4.4.3.3: Fail-Closed Calibration Safety and Physical Selection Recovery

**Status:** ACCEPTED (SAFETY & VALIDATION GATE)  
**Date:** 2026-10-27  
**Host Platform:** Windows 11 x64, Python 3.14.3  
**Evaluator:** AirControl AI Automated Diagnostic & Evaluation Pipeline  
**Frozen Baseline:** Milestone 3 (`m3_pinch_aware`, bit-level deterministic replay 100% verified)  
**Learned Classifier Gate:** STRICTLY BLOCKED (0 models trained; Milestone 5 blocked)  

---

## 1. Executive Summary

Milestone 4.4.3.3 resolves critical safety, provenance, and data-integrity defects discovered during physical reachability calibration and physical pilot testing:
1. **Webcam Failure Root Cause & Fail-Closed Gating:** Diagnosed why an uninitialized/exhausted video capture source produced `points_reachable = 0/9`, `camera_resolution = [-1, -1]`, yet was marked `is_valid = True` and erroneously overwritten to the production configuration path.
2. **Architecture Hardening:** Re-engineered calibration validation to decouple schema validity, procedure completion, and reachability. Calibrations with 0/9 reachable points, incomplete grids, or invalid geometry (`<= 0` or `[-1, -1]`) are now strictly rejected across both runtime mappers and calibration serializers.
3. **Preservation of Last Accepted Calibration:** Calibration scripts now write atomically via temporary files and fsync. Failed or aborted calibration runs preserve existing production configurations untouched and deposit diagnostic records into `logs/calibrations/`.
4. **Explicit Partial Calibration Policy:** Implemented an opt-in policy (`allow_partial=False` by default) where 7/9 calibrations fail closed at the production gate, remaining accessible solely for diagnostic inspection.
5. **Physical Pilot Run 2 Audit (`logs/session_physical_m4_calibrated_A_run2.jsonl`):** Preserved and independently audited the 4,658-record physical session. Confirmed that Run 2 operated under uncalibrated default identity parameters resulting from the failed 0/9 calibration, formally classifying the run as **UNCALIBRATED RUN (FAILED CALIBRATION PROVENANCE)**.
6. **Mathematical Attempt-Count Reconciliation:** Resolved the mathematical discrepancy between 54 recorded attempts across 24 trials ($54 / 24 = 2.25$) and the previously reported 2.42 bootstrap mean, pinpointing and correcting a Python boolean coercion defect in `evaluate_milestone4.py`.
7. **Physical Selection Error Taxonomy:** Classified all 107 selection attempts in Run 2 into geometric inaccessibility (63.55%), filter lag / dynamic overshoot (16.82%), premature pinch (19.63%), and tracking loss (0.00%).
8. **Regression Verification:** Added 12 dedicated regression tests in `tests/test_milestone4_4_3_3.py` (12/12 passed) and confirmed 100% zero-regression across the entire 221-test project suite and frozen M3 replay baseline.

---

## 2. Artifact Preservation & Immutable Provenance

All historical calibration files and physical session recordings have been preserved and verified with SHA-256 digests:

| Artifact Path | Size (Bytes) | SHA-256 Digest | Status & Provenance Role |
| :--- | :--- | :--- | :--- |
| `logs/session_physical_m4_calibrated_A_run2.jsonl` | 22,750,849 | `2ea27a00527d32c0531f07840db2bff63e1aeeaf43aa9d472db3d76f2a3a16a0` | Immutable Physical Pilot Run 2 |
| `logs/calibrations/reachability_calibration_m4_calibrated_failed_0of9.json` | 4,564 | `0fbaee1c16671bc17111cc210fe0e50c4ce47d290a0e4eb025caa3b48a9678d3` | Preserved Failed 0/9 Diagnostic Run |
| `logs/session_physical_m4_calibrated_A.jsonl` | 19,693,129 | `740b40afe2ce1eef30e2f693c6c1be1c040d915664b0a89d4f757feeae41b502` | Immutable Physical Pilot Run 1 |
| `logs/backups/m4_4_3_2/reachability_calibration_m4_calibrated.json` | 5,240 | `c593566c13413348e198971ec77cd411321d9e04aa75d756e737d1bf54648ede` | Preserved Human 7/9 Calibration |
| `configs/reachability_calibration_m4_calibrated.json` | 5,240 | `c593566c13413348e198971ec77cd411321d9e04aa75d756e737d1bf54648ede` | Restored Last Accepted Production Calibration |

---

## 3. Webcam Failure Investigation & Root Cause Analysis

### 3.1 Failure Mechanism Trace

During live reachability calibration, the video capture device disconnected or failed to deliver valid image buffers. An end-to-end trace through `scripts/calibrate_reachability.py` revealed two interrelated bugs:

1. **OpenCV Property Negative Evaluation Bug:**
   ```python
   cam_actual_w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 640)
   cam_actual_h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 480)
   ```
   When OpenCV fails to initialize a device property, `cap.get()` returns `-1.0`. In Python, non-zero floats are truthy; therefore `-1.0 or 640` evaluated to `-1.0`. Casting to integer yielded `cam_actual_w = -1, cam_actual_h = -1`, recording `camera_resolution: [-1, -1]`.

2. **Loop Exit Without State Invalidation:**
   When 30 consecutive read failures occurred, the loop broke out:
   ```python
   ret, frame = cap.read()
   if not ret or frame is None:
       consecutive_failures += 1
       if consecutive_failures > 30:
           break
   ```
   Immediately following the loop, lines 480–481 unconditionally executed:
   ```python
   result = calibrator.compute_results()
   result.camera_resolution = (cam_actual_w, cam_actual_h)
   result.is_valid = True  # <-- HARDCODED BUG
   result.invalidation_reason = None
   calibrator.save_json(output_path, result=result)  # Directly overwrote configs/
   ```
   This forced `is_valid = True`, cleared `invalidation_reason`, and directly overwrote the production configuration path with an uncompleted 0/9 calibration having negative resolution.

3. **Silent Acceptance by Runtime Mapper:**
   In `aircontrol/evaluation/calibration.py::validate_calibration_provenance`, the check was:
   ```python
   if not calib_data.get("is_valid", True):
       return (False, ...)
   ```
   Because `is_valid` was `True`, and transforms were default identity ($scale=1.0, offset=0.0$), the runtime mapper accepted the corrupted file, logging:
   `"Successfully applied reachability calibration from configs/reachability_calibration_m4_calibrated.json"`.

### 3.2 Corrective Action Implemented

1. **True Frame Geometry Detection:**
   OpenCV properties are verified to be strictly positive ($> 0$). Once the first valid frame is captured, true image dimensions are read directly from `frame.shape[:2]`.
2. **Explicit Abort Tracking:**
   Captures device disconnection, zero-frame startup failures, stream exhaustion, and operator ESC aborts explicitly.
3. **Fail-Closed Result Computation:**
   If `frame_idx == 0` or `not calibrator.is_finished` or `abort_reason is not None`, the result is automatically set to `is_valid = False`, `calibration_completed = False`, `fully_reachable = False`, with the explicit failure reason preserved.
4. **Clean Hardware Lifecycle:**
   `cap.release()` and OpenCV window destruction are guaranteed via structured `finally` blocks.

---

## 4. Fail-Closed Calibration Architecture & Partial Calibration Policy

### 4.1 Independent State Model

`CalibrationResult` enforces strict independence between schema validity, procedure completion, and reachability:
* **Schema Validity (`calibration_version`):** Verifies version compatibility (`CALIBRATION_SCHEMA_VERSION = "1.0.0"`).
* **Procedure Completion (`calibration_completed`):** Boolean indicating whether all 9 target points were sequentially presented and resolved.
* **Full Reachability (`fully_reachable`):** Boolean indicating whether all 9 targets were confirmed (`reachable == 9`).
* **Validity Gate (`is_valid`):** Boolean indicating whether calibration transforms are mathematically safe, monotonic, and physically actionable.
* **Invalidation Reason (`invalidation_reason`):** Human-readable diagnostic string when `is_valid` is False.

### 4.2 Rejection Rules

Under `validate_calibration_provenance`:
1. `points_reachable == 0`: Unconditionally rejected. Zero points can never form an active mapping.
2. `camera_resolution`: Must be a sequence of two positive integers ($> 0$). Values such as `[-1, -1]` or `[0, 480]` are rejected immediately.
3. `calibration_completed == False`: Rejected; incomplete runs cannot be deployed to production control.
4. `is_valid == False`: Rejected with explicit diagnostic message.

### 4.3 Explicit Partial Calibration Policy

* **Strict Production Mode (`allow_partial=False`, Default):**
  Requires 100% full reachability (`points_reachable == 9` and `fully_reachable == True`). Calibrations reaching fewer than 9 points (e.g. 7/9) are rejected with:
  `"Partial reachability envelope (7/9 points): strict production acceptance requires 9/9 full reachability"`.
* **Diagnostic Mode (`allow_partial=True`):**
  Permits completed calibrations with partial reachability ($1 \le \text{points} < 9$) for diagnostic evaluation and envelope tracing. 0/9 calibrations remain strictly rejected even with `allow_partial=True`.

### 4.4 Atomic Persistence & Configuration Preservation

In `ReachabilityCalibrator::save_json`:
```python
tmp_path = output_path.with_suffix(f".tmp_{int(time.time()*1e6)}")
with open(tmp_path, "w", encoding="utf-8") as f:
    f.write(content)
    f.flush()
    os.fsync(f.fileno())
os.replace(tmp_path, output_path)
```
When running live calibration:
1. Every run is written with an ISO timestamp to `logs/calibrations/reachability_calibration_<preset>_<timestamp>.json`.
2. The production output path (`configs/reachability_calibration_m4_calibrated.json`) is updated **only** when `result.is_valid and result.calibration_completed`. If calibration fails or disconnects, the existing production file is preserved completely intact.

---

## 5. Audit of Physical Pilot Run 2 (`session_physical_m4_calibrated_A_run2.jsonl`)

### 5.1 Session Profile & Delivery Characteristics

| Metric | Measured Value | Standard / Protocol Expectation | Status |
| :--- | :--- | :--- | :--- |
| **Total Records** | 4,658 | N/A (Streaming JSONL) | Preserved |
| **Video Frames** | 4,481 | 30 FPS requested | Recorded |
| **Tracked Frames** | 4,131 (92.19%) | $\ge 80.0\%$ | Compliant |
| **Delivered FPS** | 17.23 FPS | 30 FPS target (hardware bound) | Validated |
| **Session Duration** | 259.99 s | ~250–270 s | Validated |
| **Task Mode** | `TARGET_ACQUISITION` | 24 Target Trials (Seed 42) | Expected |
| **Trial Starts / Ends** | 24 / 24 | Exactly 24 target trials | Complete |
| **Task Outcomes** | 23 MISS, 1 TIMEOUT, 0 SUCCESS | Target acquisition benchmark | 0.0% Hit Rate |
| **Delivered Selections** | 107 `selection_attempt_miss` | Multi-attempt protocol | Recorded |
| **Target Entries** | 1 entry (Trial 11) | Multi-attempt protocol | Recorded |

### 5.2 Provenance Classification for Run 2

Inspection of the session header configuration in `session_physical_m4_calibrated_A_run2.jsonl`:
```json
"mapping": {
  "active_margin_x": 0.15,
  "active_margin_y": 0.15,
  "calibration_offset_x": 0.0,
  "calibration_offset_y": 0.0,
  "calibration_scale_x": 1.0,
  "calibration_scale_y": 1.0,
  "calibration_camera_width": -1,
  "calibration_camera_height": -1,
  "calibration_valid": true
}
```
**Finding:** Run 2 executed under the failed 0/9 calibration. Because `is_valid` had been erroneously written as `true`, the application accepted the file, but executed with uncalibrated default identity parameters ($scale=1.0, offset=0.0$, margins $0.15$). The landmark envelope ($X \in [0.1310, 0.7888]$) with 0.15 margin prevented the cursor from reaching screen coordinates $X < 168$ px (e.g. Target 21 at $X = 159$ px was completely unreachable).  
**Formal Classification:** **UNCALIBRATED RUN (FAILED CALIBRATION PROVENANCE)**.

---

## 6. Attempt-Count Inconsistency Reconciliation

### 6.1 Discrepancy Statement

The Milestone 4.4.3.2 physical report noted:
* Physical task events: 54 total misses across 24 trials $\implies 54 / 24 = 2.25$ attempts/trial.
* Section 3.5 reported: Attempts / Target $= 2.42$ [1.88, 3.04].

### 6.2 Mathematical Investigation & Root Cause

In `scripts/evaluate_milestone4.py` line 656:
```python
attempts_cnt = int(te.get("attempts_count", 1) or 1)
```
In `session_physical_m4_calibrated_A.jsonl`, exactly 4 trials timed out with zero attempts made (`attempts_count = 0` in trials 4, 13, 17, and 24):
1. `te.get("attempts_count", 1)` returned `0`.
2. In Python, `0 or 1` evaluates to `1` because `0` is falsy.
3. Therefore, each of the 4 timeout trials had its attempt count erroneously inflated from 0 to 1:
   $$\text{Sum} = 54 + (4 \times 1) = 58$$
   $$\text{Mean} = \frac{58}{24} = 2.4167 \approx 2.42$$

### 6.3 Resolution

The evaluation logic was corrected to preserve 0-attempt trials without boolean coercion:
```python
raw_attempts = te.get("attempts_count")
attempts_cnt = int(raw_attempts) if raw_attempts is not None else 1
```
Re-evaluating the session yields the exact mathematical ground truth:
* **Run 1 Attempts / Target:** $54 / 24 = 2.250$ [1.5833, 2.9583] (Mean: 2.25).
* **Run 2 Attempts / Target:** $107 / 24 = 4.4583$ [3.3750, 5.6250] (Mean: 4.46).

---

## 7. Physical Selection Error Taxonomy (Run 2, N=107 Attempts)

Every selection attempt in Run 2 was classified using target coordinates, minimum approach distance, and pinch-event displacement:

| Failure Category | Attempt Count | Percentage | Physical Etiology |
| :--- | :--- | :--- | :--- |
| **Geometric Inaccessibility** | 68 | 63.55% | Target was far from center (e.g. Targets 5, 6, 9, 16, 17, 19, 20, 21, 22, 23); cursor could never physically approach within 200–800 px of the target due to compressed uncalibrated margins ($0.15$). |
| **Premature Pinch During Approach** | 21 | 19.63% | Operator pinched while moving toward target before bringing cursor to rest (error $> 250$ px, but approach trajectory was progressing). |
| **Filter Lag / Dynamic Overshoot** | 18 | 16.82% | Cursor approached target within $2 \times$ radius (e.g. min distance 18.9–52.4 px), but smoothing filter lag caused the click to register 49.2–247.5 px outside. |
| **Pinch-Lock Shift / Boundary Escape** | 0 | 0.00% | Pinch-lock successfully stabilized cursor once inside latch radius; zero clicks escaped the boundary after valid target entry. |
| **Tracking Loss at Selection** | 0 | 0.00% | Zero clicks were lost to MediaPipe hand dropouts (confidence remained high, tracking coverage 92.19%). |
| **Total Selection Misses** | **107** | **100.00%** | **Eventual Target Acquisition Success: 0/24 (0.0%)** |

---

## 8. Verification & Acceptance Test Matrix

All test suites were executed on the active Python 3.14.3 environment:

| Test Suite / Script | Target Scope | Tests Passed | Exit Code | Verdict |
| :--- | :--- | :--- | :--- | :--- |
| `tests/test_milestone4_4_3_3.py` | Fail-closed capture, 0/9 rejection, partial policy, attempt counts, artifact hashes | 12 / 12 | 0 | **PASS** |
| `tests/test_milestone4_4_3_2.py` | Distinguishing schema/completion/reachability, confirmation modes | 11 / 11 | 0 | **PASS** |
| `tests/test_milestone4_4_3.py` | Transforms, provenance validation, multi-attempt runner | 10 / 10 | 0 | **PASS** |
| `tests/test_reachability_calibration.py` | Calibrator grid, synthetic calibration, frame processing | 8 / 8 | 0 | **PASS** |
| `tests/test_replay.py` | Session recorder, streaming JSONL, deterministic replay | 6 / 6 | 0 | **PASS** |
| `Full Test Suite (pytest)` | Complete project regression test suite | 221 / 221 (6 deselected) | 0 | **PASS** |
| `scripts/replay_session.py --strict` | Frozen M3 baseline determinism (`session_20261019_185033.jsonl`) | 1147 / 1147 frames (100% identical) | 0 | **PASS** |
| `scripts.evaluate_milestone4` | Multi-attempt discovery, attempt count correction | Completed successfully | 0 | **PASS** |

---

## 9. Stopping Condition & Operator Next Actions

The fail-closed calibration architecture and safety guards are now verified and locked.

> [!IMPORTANT]
> **Operator Verification Required:**
> Do NOT execute physical pilot evaluations under uncalibrated or partial configurations.
> Before recording the next physical pilot session, the operator must execute a fresh live 9-point reachability calibration using a **unique run-specific output filename**:
> ```powershell
> python scripts/calibrate_reachability.py --live --output configs/reachability_calibration_run3.json
> ```
> 1. Verify that the webcam is securely plugged in and unobstructed.
> 2. Move your hand to comfortably reach each of the 9 target circles (Center, Top-Center, Bottom-Center, Mid-Left, Mid-Right, Top-Left, Top-Right, Bottom-Left, Bottom-Right).
> 3. Confirm each target via 1.0s continuous dwell, pinch, or Spacebar.
> 4. Verify that the final summary reports `Reachable: 9 / 9 (100.0%)` and `is_valid: True`.
> 5. Once confirmed, copy or point `m4_calibrated` to `configs/reachability_calibration_run3.json`.
