# AirControl AI — Milestone 4.4.3: Controlled Reachability and Selection Recovery Acceptance Report

**Date:** October 26, 2026  
**System:** AirControl AI Desktop Pointing & Gesture Interface (Windows 11, x64)  
**Status:** **NOT YET ACCEPTED** (Pending Operator Human-in-the-Loop Calibration and Physical Selection Pilot)  
**Learned Intent Classifier Gate:** **STRICTLY BLOCKED** (0 models trained, 0 weights exported)  
**Milestone 5 Status:** **STRICTLY NOT STARTED**  

---

## Executive Summary

Milestone 4.4.3 focuses on diagnosing and recovering physical cursor reachability and target acquisition after the 0% completion rate observed across historical physical sessions (including Session A Run 2: 29 misses, 5 timeouts).

Crucially, rather than applying ad-hoc heuristics or compromising measurement validity, Milestone 4.4.3 implements:
1. **Evidence-Based Diagnostic Reconciliation:** Mathematical reconciliation of the 29 MISS / 5 TIMEOUT outcomes across the 5-category failure taxonomy; clear demarcation of retrospective observational trace envelopes from human-confirmed calibration; independent recalculation of Run 2 stationary jitter; and complete verification of the forward/inverse coordinate transformation pipeline and Windows DPI scaling.
2. **The `m4_calibrated` Opt-In Preset:** An opt-in preset inheriting from `m4_pinch_lock` incorporating:
   - User-specific 9-point reachability calibration with explicit schema versioning (`1.0.0`) and display geometry metadata.
   - Validated monotonic calibration transforms preserving screen-edge accessibility ($scale_x > 0, scale_y > 0$).
   - Pinch-lock timeout of 450 ms with a 30 px spatial drag-breakout radius.
   - Configurable pinch press/release thresholds (0.32 and 0.40).
   - Strict click de-duplication via `_pinch_down_active` latching preventing secondary or duplicate clicks during a continuous pinch hold.
   - Automatic calibration invalidation when camera geometry, screen resolution, or mapping bounds change.
   - **Zero modifications** to the frozen `m3_pinch_aware` baseline or existing ablation presets.
3. **Decoupled Multi-Attempt Recovery Protocol:** An opt-in multi-attempt mode in `InteractionTaskRunner` (`--multi-attempt`) that logs first-attempt hit rate, failed attempts count, eventual completion rate within a 10s window, time to success, and target entry/exit stability, reported in a separate Section 3.5 without altering the historical one-shot benchmark tables.
4. **Interactive Human Calibration Protocol (Phase 5):** An interactive 9-point calibration CLI (`scripts/calibrate_reachability.py --live`) requiring explicit human confirmation (dwell 1.0s or Space key) for each target.

---

## 1. Phase 1 — Diagnostic Evidence Reconciliation

### 1.1 Outcome Reconciliation (34 Target Acquisition Trials)

In `logs/session_physical_m4_pinch_lock_A_run2.jsonl`, 34 target-acquisition trials (trials 6 to 39) resulted in 29 MISS and 5 TIMEOUT outcomes. These outcomes reconcile with the five-category failure taxonomy as follows:

| Failure Category | Miss Count | Timeout Count | Total Trials | Root Cause & Operational Mechanism |
| :--- | :---: | :---: | :---: | :--- |
| **`UNREACHABLE_BOUND`** | 7 | 2 | 9 | Target generated at extreme screen margins/corners ($X \ge 1800$ px or $Y \ge 980$ px). Physical cursor could not reach target within camera field of view; operator pinched off-target or timed out. |
| **`BALLISTIC_MISS`** | 16 | 0 | 16 | Operator reached into proximity but clicked during ballistic transit with error $> R$ (offset 32–98 px from target boundary). |
| **`TIMEOUT_NO_CLICK`** | 0 | 3 | 3 | Operator attempted approach but failed to stabilize within target or initiate click before the 10.0s trial duration expired. |
| **`PREMATURE_TRANSIT_CLICK`** | 4 | 0 | 4 | Inadvertent pinch closure during transit stroke $> 120$ px away from target. |
| **`TARGET_ENTRY_SLIP_OUT`** | 2 | 0 | 2 | Cursor successfully entered target circle but physiological finger flexure caused cursor to slip out ($> R$) immediately prior to click dispatch. |
| **Total** | **29** | **5** | **34** | **Reconciliation Exact: 29 MISS + 5 TIMEOUT = 34 Completed Trials** |

### 1.2 Retrospective Trace Envelope vs. Human-Confirmed Calibration

- **Retrospective Trace Analysis:** Purely observational estimation computed post-hoc from cursor trajectory samples during uncalibrated Fitts trials. It does **not** reflect active human agreement or intentional reach limits. All results generated via `run_session_trace_calibration` are explicitly flagged:
  ```json
  "is_valid": false,
  "invalidation_reason": "Retrospective trace analysis from uncalibrated session; not human-confirmed."
  ```
- **Human-Confirmed Calibration:** Requires intentional, sequential visual presentation of all 9 grid targets on screen with explicit confirmation by the operator via continuous dwell ($1.0\text{ s}$), deliberate pinch, or Space key confirmation.

### 1.3 Independent Calculation of Run 2 Stationary Jitter

Stationary jitter was independently calculated specifically on `logs/session_physical_m4_pinch_lock_A_run2.jsonl` (3 HOLD_STILL trials, 600 total frames, 590 tracked frames):

- **Settled Interval ($\ge 2.0\text{ s}$ settling debounced, $n=481$ samples):**
  - **Raw RMS Jitter:** **134.20 px** (Median: 120.12 px, 95th Percentile: 182.38 px)
  - **Filtered RMS Jitter (One Euro):** **135.57 px** (Median: 120.70 px, 95th Percentile: 179.47 px)
  - **Frame-to-Frame Jump Displacement:**
    - Raw Mean: 8.34 px (Median: 6.00 px, P95: 22.47 px)
    - Filtered Mean: 4.28 px (Median: 1.41 px, P95: 14.82 px)
    - **Step Discontinuity Reduction:** **76.5% reduction** in frame-to-frame median jump.
- **Clarification:** The previously reported $57.6\text{ px}$ jitter figure corresponded to Run 1 (`session_physical_m4_pinch_lock_A.jsonl`), whereas Run 2 settled jitter is $135.57\text{ px}$. Both metrics are preserved with explicit session provenance.

### 1.4 Coordinate Transformation Pipeline & Windows DPI Awareness

The forward and inverse transformations were verified across all pipeline stages:

```
[Camera Landmark (x_norm, y_norm)]
       │
       ▼ (Mirroring: x_m = 1 - x_norm if mirror_x else x_norm)
[Mirrored Camera Space [0, 1]]
       │
       ▼ (Margin Rescaling: x_m' = (x_m - margin_x) / (1 - 2*margin_x))
[Active Margin Normalized Space [0, 1]]
       │
       ▼ (Calibration Offset & Scaling: x_c = (x_m' - offset_x) * scale_x)
[Calibrated Normalized Space]
       │
       ▼ (Screen Bounds Mapping: X_scr = round(x_c * (W_scr - 1)))
[Physical Desktop Pixel Space (X_scr, Y_scr)]
```

- **Invertibility:** Exact mathematical inverse implemented in `CoordinateMapper.screen_to_anchor_norm()`.
- **DPI Scaling:** `aircontrol/control/windows.py::init_process_dpi_awareness()` initializes `DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2` on startup, ensuring that target generation space ($1920 \times 1080$), Qt viewport rendering, and Win32 `SendInput` desktop pixels align 1:1 without OS virtualization scaling distortion.

---

## 2. Phase 2 — Isolated Opt-In Fixes: `m4_calibrated`

### 2.1 Configuration Profile

Preset `m4_calibrated` inherits from `m4_pinch_lock` and applies:
- `pinch_lock_enabled = True`
- `pinch_lock_timeout_s = 0.45` (increased from 0.25s to accommodate low ~14 FPS camera delivery)
- `pinch_lock_radius_px = 30.0` (drag breakout preserved)
- `press_threshold = 0.32` (expanded from 0.28 to ease pinch closure)
- `release_threshold = 0.40` (expanded from 0.38 to ensure reliable release hysteresis)
- `dwell.enabled = False`
- `intent.enabled = True`
- `precision_gain_enabled = True`
- `filters.filter_type = "one_euro"`

### 2.2 Strict Click De-Duplication

In `aircontrol/control/dispatcher.py`, the `_pinch_down_active` latch enforces that:
1. `PINCH_DOWN` dispatches `mouse_down` strictly once.
2. Subsequent `PINCH_HOLD` frames or duplicate down transitions are blocked from dispatching secondary clicks.
3. Continuous hold suppresses dwell clicks while a pinch is held.
4. `PINCH_UP`, emergency stop, coordinator disarm, or tracking loss resets the latch and guarantees clean button release.

### 2.3 Calibration Transform Validation & Provenance Invalidation

In `aircontrol/evaluation/calibration.py` and `aircontrol/control/mapping.py`:
- Transforms require strictly positive scales ($scale_x > 0, scale_y > 0$) to preserve monotonicity.
- Offsets are constrained to $[0.0, 0.8]$ and screen right-edge accessibility ($offset_x + 1/scale_x \le 1.25$) is verified.
- Calibration files specify schema version `1.0.0` and screen geometry. If runtime screen resolution or bounds change, calibration is automatically invalidated:
  ```python
  mapper.invalidate_calibration(f"Screen resolution changed from {old_w}x{old_h} to {new_w}x{new_h}")
  ```

---

## 3. Phase 3 — Preserving Measurement Integrity: Multi-Attempt Mode

To resolve the confounding between one-shot target acquisition and pointing recovery:
- `InteractionTaskRunner` provides an opt-in `multi_attempt_enabled: bool = False` flag.
- **Default Mode (`multi_attempt_enabled=False`):** Identical to frozen M3/M4 benchmark. An off-target click terminates the trial immediately as `MISS`.
- **Multi-Attempt Mode (`multi_attempt_enabled=True`):** An off-target click records a miss attempt event, but the trial continues within the 10.0s window. If the operator re-positions and successfully clicks the target, `eventual_success=True` is recorded along with `attempts_count`, `time_to_first_entry_s`, and `target_entries_count`.
- **Reporting Separation:** In `scripts/evaluate_milestone4.py`, multi-attempt data is reported strictly in **Section 3.5**, preserving Sections 3.2 and 3.3 for one-shot comparisons.

---

## 4. Phase 4 — Verification Suite Results

| Test Suite | Command | Result | Details |
| :--- | :--- | :---: | :--- |
| **Reachability Calibration Suite** | `pytest tests/test_reachability_calibration.py -v` | **PASS (8/8)** | Production landmark mapping, Space/pinch confirmation, and mocked live end-to-end shutdown verified. |
| **Milestone 4.4.3 Regressions** | `pytest tests/test_milestone4_4_3.py -v` | **PASS (10/10)** | Calibrated preset, click de-duplication, provenance, invalidation, and multi-attempt protocol verified. |
| **Synthetic Reachability** | `python scripts/calibrate_reachability.py --synthetic` | **PASS (9/9)** | 100% synthetic grid points reachable; monotonic scales ($1.136, 1.137$) generated. |
| **Full Milestone 4 Evaluation** | `python -m scripts.evaluate_milestone4` | **PASS** | Synthetic benchmark, physical replay, and comparison table updated with `m4_calibrated`. |
| **Frozen M3 Baseline Replay** | `python -m scripts.replay_session logs/session_20261019_185033.jsonl --preset m3_pinch_aware --strict` | **PASS** | 100% exact bit-level determinism preserved (1147/1147 frames). |
| **Full Repository Test Suite** | `pytest -v` | **PASS (198/198)** | 198 passed, 6 hardware/live deselected in 175s with zero regressions. |

---

## 5. Phase 5 — Human Calibration Execution Protocol (ACTION REQUIRED)

Human participation is required to generate the user-specific 9-point reachability calibration file.

### Step 5.1 — Launch 9-Point Calibration

Open PowerShell in `D:\Ms Data Science files\projects\aircontrol-ai` and execute:

```powershell
.\.venv\Scripts\python.exe scripts/calibrate_reachability.py --preset m4_calibrated --live --output configs/reachability_calibration_m4_calibrated.json
```

#### Operator Instructions:
1. Ensure your webcam is connected and your hand is visible in the frame.
2. The calibration window will present 9 targets sequentially (Center, Top, Bottom, Left, Right, and 4 Corners).
3. Move your hand to position the red cursor reticle inside the active circle target.
4. **Confirm Target:** Hold steady inside the circle for **1.0 second** (dwell ring will fill green) OR press the **SPACEBAR** while inside the circle.
5. If a corner is physically unreachable without excessive strain, press **'S'** to skip the point.
6. Press **ESC** at any time to abort.
7. Upon completion, the calibration results will be saved to `configs/reachability_calibration_m4_calibrated.json`.

---

### Step 5.2 — Launch Calibrated Physical Selection Pilot

Once the calibration file is saved, run the standardized selection recovery pilot:

```powershell
.\.venv\Scripts\python.exe aircontrol/main.py --preset m4_calibrated --task-mode TARGET_ACQUISITION --multi-attempt --calibration-file configs/reachability_calibration_m4_calibrated.json --session-tag session_calibrated_pilot --output logs/session_physical_m4_calibrated_A.jsonl
```

---

## 6. Milestone Acceptance Verdict

- **Milestone 4 Status:** **NOT YET ACCEPTED**  
  *Justification:* The software infrastructure, reachability calibration engine, click de-duplication latch, and multi-attempt evaluation pipeline are fully implemented and verified. Acceptance remains gated on the operator running the live 9-point calibration and verifying physical target acquisition.
- **Learned Intent Gate:** **STRICTLY BLOCKED** (0 models trained, 0 weights exported).
- **Milestone 5 Status:** **STRICTLY NOT STARTED**.
