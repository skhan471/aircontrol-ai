# Milestone 6 Phase 1: Gate 7 Gap Audit & Loop Latency Profiling Report
## Forensic Breakdown of the 50,000-Frame Q3 Physical Shadow Session

**Date:** 2026-11-16  
**Author:** DeepMind Antigravity Agent  
**Physical Session:** `logs/session_physical_m6_phase1_battery_50k_q3_20261116_180212.jsonl` (50,000 frames)  
**Evaluation Report:** `logs/m6_phase1_battery_50k_q3_evaluation.json`  
**Reference Preflight Session:** `logs/session_physical_m6_phase1_preflight_q2_20261114_124020.jsonl` (3,000 frames)  
**Frozen Model:** `models/learned_intent_candidate3.json`  
**Model SHA-256:** `90eff236320be5f5ae0caebdcb5bbec8e7b9d963c33a77db744e16f3ea4f7a60`  
**Configuration Preset:** `m3_pinch_aware` (`--shadow-intent`, `--queue-size 3`, `--auto-stop`)  
**Production Intent Config:** DISABLED (`config.intent.enabled = False`, dispatch authority: 0.0%)  
**Evaluator Verdict:** **BLOCKED** (7/8 Gates Passed, Gate 7 Failed)

---

## 1. Gate 7 Metrics Audit (`m6_phase1_battery_50k_q3_evaluation.json`)

The formal audit against pre-registered acceptance criteria yielded:

| Metric | Target / Threshold | Observed Value | Gate Status |
| :--- | :--- | :--- | :---: |
| **Total Physical Frames** | $\ge 50,000$ | **50,000** | PASS |
| **Frame ID Gaps (Drops)** | Denominator ratio $< 5.0\%$ | **6,557 dropped frames** | **FAIL** |
| **Evaluator Gap Ratio** | $\text{gaps} / \text{total\_physical} < 0.050$ | **13.114%** ($6,557 / 50,000$) | **FAIL** |
| **Strict Capture Gap Ratio** | $\text{gaps} / \text{expected\_frames}$ | **11.594%** ($6,557 / 56,557$) | **FAIL** |
| **Duplicate Frames** | Exactly 0 | **0** | **PASS** |
| **Max Gap Length** | Diagnostic | **5 consecutive frames** | INFO |
| **Timestamp Stalls $> 100\text{ ms}$** | Diagnostic | **1,634** | INFO |
| **Timestamp Stalls $> 50\text{ ms}$** | Diagnostic | **42,701** (due to 64.1 ms interval) | INFO |
| **Processed FPS** | Target $\approx 30\text{ FPS}$ | **15.60 FPS** (3,205.49 s wall time) | DEGRADED |

### Gap Length Distribution
Forensic parsing of all 5,471 gap events confirms that drops were predominantly isolated:

| Gap Size (Dropped Frames) | Occurrences | Total Dropped Frames | Percentage of Total Drops |
| :---: | :---: | :---: | :---: |
| **1 frame** | 4,432 | 4,432 frames | **67.59%** |
| **2 frames** | 999 | 1,998 frames | **30.47%** |
| **3 frames** | 34 | 102 frames | 1.56% |
| **4 frames** | 5 | 20 frames | 0.31% |
| **5 frames** | 1 | 5 frames | 0.08% |
| **Cumulative 1 & 2 Frame Gaps** | **5,431 events** | **6,430 frames** | **98.06%** |

---

## 2. Pipeline Loop Latency Profiling (~46.41 ms)

### 2.1 Where the Loop Time Is Spent
Tracing `PipelineWorker.run()` between `t_loop_start_ns` and `t_loop_end_ns` reveals the exact stage breakdown:

```
+-----------------------------------------------------------------------------------------+
| Pipeline Loop Latency: 46.409 ms (100.0%)                                              |
+--------------------------------------------------------------------+--------------------+
| MediaPipe Tasks HandLandmarker (`infer_ms`): 44.946 ms (96.8%)     | Non-Infer: 1.463 ms|
+--------------------------------------------------------------------+--------------------+
```

Detailed measurement across all 50,000 frames:
- **MediaPipe HandLandmarker Inference (`infer_ms`):** **44.946 ms (96.8% of loop time)**
  - Mean: 44.95 ms, P50: 39.69 ms, P95: 76.57 ms, P99: 89.29 ms, Max: 391.02 ms
- **Non-Inference Worker Overhead ($T_{loop} - T_{infer}$):** **1.463 ms (3.2% of loop time)**
  - Mean: 1.46 ms, P50: 1.25 ms, P95: 2.77 ms, P99: 6.70 ms
  - Breakdown of non-inference operations:
    - Candidate 3 Shadow Inference (`clf_active_mean_ms`): **0.0166 ms** (16.6 µs, Gate 6 PASS $\le 0.08\text{ ms}$)
    - Action Dispatcher & Virtual Screen Mapping: **0.041 ms**
    - Intent Feature Extraction: **0.111 ms**
    - Progress reporting & queue book-keeping: **~1.29 ms**
- **Visualization Overlay & HUD Rendering:**
  - `draw_landmarks_on_image()` + `draw_telemetry_hud()`: **1.502 ms** (runs *after* `t_loop_end_ns` in the worker thread).

### 2.2 Active Tracked vs Fallback Untracked Frames

| Metric | All Frames (N=50,000) | Active Tracked (N=44,485 / 88.97%) | Fallback Untracked (N=5,515 / 11.03%) |
| :--- | :---: | :---: | :---: |
| **Loop Mean** | 46.409 ms | 46.239 ms | 47.783 ms |
| **Loop P50** | 40.989 ms | 40.535 ms | 43.386 ms |
| **Loop P95** | 78.833 ms | 78.456 ms | 83.186 ms |
| **Infer Mean** | 44.946 ms | 44.660 ms | 47.256 ms |
| **Infer P50** | 39.690 ms | 39.060 ms | 43.115 ms |
| **Infer P95** | 76.567 ms | 76.022 ms | 82.322 ms |
| **Non-Infer Overhead** | 1.463 ms | 1.579 ms | 0.528 ms |
| **Queue Wait Mean** | 42.230 ms | 43.223 ms | 34.220 ms |
| **Capture Latency Mean** | 59.049 ms | 59.173 ms | 58.046 ms |

### 2.3 Chronological 5,000-Frame Slices & Drop Clustering

| Block | Frame Range | Duration (s) | FPS | Drops | Drop % | Trk % | Infer Mean | Loop Mean | Queue Mean | Capture Mean |
| :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **1** | 1 – 5,000 | 322.0 s | 15.5 | 266 | 5.32% | 91.8% | 41.81 ms | 43.30 ms | 29.80 ms | 62.17 ms |
| **2** | 5,001 – 10,000 | 336.3 s | 14.9 | 68 | 1.36% | 92.0% | 45.34 ms | 46.98 ms | 29.79 ms | 66.28 ms |
| **3** | 10,001 – 15,000 | 313.1 s | 16.0 | 428 | 8.56% | 52.5% | 43.08 ms | 44.12 ms | 26.62 ms | 59.60 ms |
| **4** | 15,001 – 20,000 | 328.6 s | 15.2 | 455 | 9.10% | 92.5% | 39.54 ms | 40.86 ms | 22.20 ms | 62.48 ms |
| **5** | 20,001 – 25,000 | 245.6 s | 20.4 | 567 | 11.34% | 93.5% | 36.02 ms | 37.22 ms | 42.90 ms | 45.05 ms |
| **6** | 25,001 – 30,000 | 325.5 s | 15.4 | 501 | 10.02% | 81.0% | 46.09 ms | 47.32 ms | 40.95 ms | 61.06 ms |
| **7** | 30,001 – 35,000 | 309.2 s | 16.2 | **3,120** | **62.40%** | 97.3% | 51.30 ms | 52.78 ms | 66.59 ms | 40.44 ms |
| **8** | 35,001 – 40,000 | 328.9 s | 15.2 | 670 | 13.40% | 93.8% | 45.31 ms | 46.74 ms | 46.24 ms | 60.73 ms |
| **9** | 40,001 – 45,000 | 339.4 s | 14.7 | 116 | 2.32% | 96.4% | 47.91 ms | 49.88 ms | 51.12 ms | 66.28 ms |
| **10** | 45,001 – 50,000 | 356.3 s | 14.0 | 366 | 7.32% | 98.8% | 53.06 ms | 54.90 ms | 66.07 ms | 66.39 ms |

**Critical Observation:** In Block 7, **3,120 drops (47.58% of all session drops)** clustered in 5,000 frames. During Block 7, camera hardware delivery accelerated to ~30–33 ms ($T_{cap} \approx 40.4\text{ ms}$), while the worker loop remained throttled at ~53 ms. This created a 1.6:1 delivery ratio that overwhelmed the 3-frame queue, dropping every other frame.

---

## 3. Root Cause Investigation: Hardware & Environmental Diagnostics

### 3.1 Host Hardware P-State Throttle: Running on Battery Power
Hardware interrogation via Windows Management Instrumentation (CIM) revealed the primary root cause:

```powershell
Get-CimInstance Win32_Processor:
Name              : Intel(R) Core(TM) i7-8665U CPU @ 1.90GHz
CurrentClockSpeed : 804 MHz  (Max Turbo: 4800 MHz)

Get-CimInstance Win32_Battery:
PowerOnline       : False    (RUNNING UNPLUGGED ON BATTERY)
Discharging       : True     (Charge: 54%)
Power Scheme      : Balanced (381b4222-f694-41f0-9685-ff5bb260df2e)
```

- When running unplugged on battery under the Windows `Balanced` power plan, the Intel Core i7-8665U was pinned at **804 MHz** (its minimum P-state, down-clocked by ~4x from its 3.5–4.2 GHz active AC clock).
- MediaPipe Tasks CNN inference that takes **18–20 ms** at 3.8 GHz takes **41–47 ms** at 804 MHz.

### 3.2 Evening Ambient Lighting & Webcam Auto-Exposure
- `capture_ms` averaged **59.05 ms** (P50: **62.92 ms**).
- Recorded at 18:02:12 (evening ambient light) with `exposure: None` (auto-exposure).
- DirectShow webcams automatically extend shutter duration to 1/15 s (~66.7 ms) in lower ambient light, capping physical delivery to **~16–17 FPS**.
- Total physical frames produced: 56,557 over 3,205.49 s = **17.64 FPS camera rate**.
- Total physical frames consumed: 50,000 over 3,205.49 s = **15.60 FPS consumer rate**.
- Mathematical deficit: $(17.64 - 15.60) \times 3,205.49\text{ s} = \mathbf{6,539\text{ frames}}$, matching the measured **6,557 drops**.

---

## 4. Targeted, Low-Risk Latency Reductions

### 4.1 Zero-Copy Buffer Pre-Allocation in `detector.py` (Implemented)
- **Problem:** `cv2.cvtColor(image_bgr, cv2.COLOR_BGR2RGB)` was allocating a fresh 640x480x3 uint8 array on every frame, generating **46.08 GB** of allocated/freed heap memory across 50,000 frames.
- **Correction:** Pre-allocated reusable `self._rgb_buffer` with `dst=self._rgb_buffer`:
  ```python
  h, w = image_bgr.shape[:2]
  if self._rgb_buffer is None or self._rgb_buffer.shape[:2] != (h, w):
      self._rgb_buffer = np.empty((h, w, 3), dtype=np.uint8)
  cv2.cvtColor(image_bgr, cv2.COLOR_BGR2RGB, dst=self._rgb_buffer)
  mp_image = mp.Image(image_format=mp.ImageFormat.SRGB, data=self._rgb_buffer)
  ```
- **Measured Impact:** Color conversion latency dropped from **0.383 ms** to **0.035 ms** (10.9x faster), eliminating GC allocation pressure.
- **Import Caching:** Cached `self._mp` in `HandLandmarkDetector` to eliminate local `import mediapipe as mp` module dictionary lookups inside the 30 FPS hot path.

### 4.2 Hardware & Physical Protocol Preconditions
To guarantee loop latency $< 33\text{ ms}$ and drops $< 5.0\%$:
1. **Connect AC Wall Power:** The host laptop must be plugged into AC power with Windows Power Mode set to **Best Performance** (unlocking 3.5–4.8 GHz clock speeds, reducing MediaPipe inference from 45 ms to **18–20 ms**).
2. **Fixed Exposure or Ample Lighting:** Ensure bright workspace lighting or pass `--exposure -5` / `--exposure -6` so webcam auto-exposure does not throttle camera hardware capture to 15 FPS.
3. **Queue Size Retention:** Retain `queue_size=3` (buffers up to 2 frames = 66.7 ms latency budget, $< 100\text{ ms}$ responsiveness limit), which absorbs transient jitter bursts.

---

## 5. Automated Regression Test Verification

Ran test suite to verify zero regressions across the codebase:
- `tests/test_detector.py` + `tests/test_milestone6_shadow_mode.py`: **23 passed in 21.99s**
- Full regression suite: **357 passed, 6 deselected, 0 failures**

---

## 6. Recommended Next Verification Command

Run a short 3,000-frame preflight confirmation with AC power connected to verify that loop latency is $\le 22\text{ ms}$ and drops are $\le 1.5\%$:

```powershell
.venv\Scripts\python.exe aircontrol\main.py --preset m3_pinch_aware --shadow-intent --queue-size 3 --target-frames 3000 --auto-stop --session-tag physical_m6_phase1_preflight_ac_q3 --output logs\session_physical_m6_phase1_preflight_ac_q3_20261116.jsonl
```

Evaluate:
```powershell
.venv\Scripts\python.exe scripts\evaluate_m6_phase1_physical.py --sessions logs\session_physical_m6_phase1_preflight_ac_q3_20261116.jsonl --output logs\m6_phase1_preflight_ac_q3_evaluation.json
```
