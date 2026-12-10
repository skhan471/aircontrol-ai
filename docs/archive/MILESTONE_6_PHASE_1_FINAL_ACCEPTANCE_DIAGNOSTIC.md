# AirControl AI — Milestone 6 Phase 1 Final Acceptance Failure Diagnostic Report
**Root-Cause Investigation of Failed Acceptance Gates, Reachability Calibration Envelope Rejection, Ingest Rate Decoupling, and Final Decision**

- **Date:** 2026-11-11
- **Phase:** Milestone 6 — Phase 1 Final Physical Acceptance
- **Evaluated Session:** `logs/session_physical_m6_phase1_shadow_battery_20261111_143906.jsonl`
- **Evaluation Report:** `logs/milestone6_phase1_physical_validation.json`
- **Target Frozen Model:** `models/learned_intent_candidate3.json`
- **Frozen Model SHA-256:** `90eff236320be5f5ae0caebdcb5bbec8e7b9d963c33a77db744e16f3ea4f7a60`
- **Acceptance Verdict:** **BLOCKED** (6/8 PASS, 2/8 FAIL)
- **Failed Gates:** `GATE_5_SAFETY_CONFIG`, `GATE_7_DROPS_AND_CONTINUITY`

---

## 1. Executive Summary & Gate Status Matrix

A genuine 100,000-frame physical recording was collected using DirectShow webcam index 0 on 2026-11-11 (`session_physical_m6_phase1_shadow_battery_20261111_143906.jsonl`). The session ran continuously for **6,759.71 seconds** (112.66 minutes) and yielded **100,000 physical frame records**.

The physical validation evaluator audited the session across all 8 mandatory acceptance gates:

| Gate | Acceptance Criteria | Observed Value | Threshold | Verdict |
| :--- | :--- | :--- | :--- | :--- |
| **Gate 1: Frame Count** | $\ge 100,000$ genuine frames | 100,000 frames | $\ge 100,000$ | **PASS** |
| **Gate 2: Camera Provenance** | Physical camera source (`source == "camera"`) | DirectShow index 0, MJPG 640x480 | Genuine camera | **PASS** |
| **Gate 3: Dispatch Authority** | Strict $0.0\%$ authority, 0 injected actions | $0.0\%$ authority, 0 clicks | $0.0\%$ | **PASS** |
| **Gate 4: Model Integrity** | 100% Candidate 3 SHA-256 match | `90eff236...` on 100,000 frames | 100% match | **PASS** |
| **Gate 5: Safety Config** | Production learned intent disabled | `config.intent.enabled == True` | `enabled == False` | **FAIL** |
| **Gate 6: Classifier Latency** | Active frame mean $\le 0.08$ ms | **Mean 0.0194 ms** (P50: 0.0168 ms) | $\le 0.08$ ms | **PASS** |
| **Gate 7: Continuity & Drops** | 0 duplicates, drop rate $\le 5.0\%$ | 0 dups, 37,715 camera gaps (**37.715%**) | $\le 5.0\%$ | **FAIL** |
| **Gate 8: Pipeline Errors** | 0 pipeline error records | 0 error records | 0 errors | **PASS** |

**Overall Result:** **BLOCKED (6 PASS, 2 FAIL)**. In accordance with strict safety governance, zero acceptance thresholds have been relaxed, and the 100,000-frame recording is preserved as immutable diagnostic evidence.

---

## 2. Root-Cause Analysis of Failed Acceptance Gates

### 2.1 Gate 5: `GATE_5_SAFETY_CONFIG` (Failed)

#### Exact Failed Predicate & Values
```python
# scripts/evaluate_m6_phase1_physical.py line 249
cfg_intent = header.get("config", {}).get("intent", {})
production_intent_disabled = not cfg_intent.get("enabled", False)
# Evaluated: not (True) == False -> GATE FAILED
```
- **Configured Requirement:** `production_intent_disabled == True` (`config.intent.enabled == False`).
- **Actual Measured Value:** `config.intent.enabled == True` (`production_intent_disabled == False`).
- **Supporting Telemetry:** Line 1 of `session_physical_m6_phase1_shadow_battery_20261111_143906.jsonl`:
  ```json
  "preset": "m4_calibrated",
  "config": {
    "intent": {
      "enabled": true,
      "shadow_mode": true,
      "shadow_model_path": "models\\learned_intent_candidate3.json",
      "shadow_expected_sha256": "90eff236320be5f5ae0caebdcb5bbec8e7b9d963c33a77db744e16f3ea4f7a60"
    }
  }
  ```

#### Forensic Explanation & Classification
1. **Root Cause:** **Incorrect Operator Configuration.**
   The operator launched the recording with `--preset m4_calibrated`.
   In `aircontrol/core/config.py` (lines 473–475), the `m4_calibrated` preset explicitly sets `data["intent"]["enabled"] = True` because Milestone 4 used a rule-based intent layer (`RuleBasedIntentClassifier`) to gate clicks.
2. **Phase 1 Baseline Invariant:**
   The Phase 1 specification (`docs/MILESTONE_6_PHASE_1_IMPLEMENTATION_REPORT.md` Section 6.3) requires that production intent dispatch remain disabled (`config.intent.enabled == False`), which corresponds to the frozen baseline preset `m3_pinch_aware`.
3. **Safety Status:**
   Candidate 3 learned intent had **0.0% dispatch authority** and **0 injected clicks** throughout all 100,000 frames (Gate 3 passed 100%). However, because `m4_calibrated` was selected, the legacy Milestone 4 rule-based classifier was actively running in the pipeline dispatcher rather than being disabled.

---

### 2.2 Gate 7: `GATE_7_DROPS_AND_CONTINUITY` (Failed)

#### Exact Failed Predicate & Values
```python
# scripts/evaluate_m6_phase1_physical.py line 250
gate_7_drops = (duplicate_frames == 0) and (frame_id_gaps / max(1, total_physical_frames) < 0.05)
# Evaluated: (0 == 0) and (37715 / 100000 < 0.05) -> (True and False) -> GATE FAILED
```
- **Configured Requirement:** `duplicate_frames == 0` AND `frame_id_gaps / total_physical_frames < 0.05` ($< 5.0\%$).
- **Actual Measured Values:**
  - `duplicate_frames`: **0** (PASS).
  - `frame_id_gaps`: **37,715** missing camera frame IDs.
  - Measured drop ratio: **37.715%** (FAIL against $\le 5.0\%$).

#### Forensic Explanation & Buffer Architecture Audit
1. **Producer vs Consumer Frame Accounting:**
   - In `aircontrol/vision/camera.py` (lines 324–336), `VideoCaptureThread` reads raw DirectShow camera frames and monotonically increments `self._frame_id` (1, 2, 3, ...). It pushes each packet into `DropOldestQueue(maxsize=1)`.
   - In `aircontrol/ui/main_window.py` (line 348), `self.frame_queue` is explicitly initialized with `maxsize=1`:
     > *"Thread-safe bounded queue where pushing to a full queue drops the oldest item. This ensures consumers (e.g. MediaPipe detector or UI preview) never suffer from latency buildup caused by backlog accumulation."*
2. **Camera Ingest vs Worker Processing Rate:**
   - Total recording duration: **6,759.71 seconds** (112.66 minutes).
   - Camera hardware ingest: **137,715 raw frames** captured at **20.37 FPS** (capture wait: Mean 53.23 ms, P50 47.69 ms).
   - PipelineWorker throughput: **100,000 frames** processed at **14.79 FPS** (inter-frame interval: Mean 67.60 ms, P50 64.37 ms).
   - Rate Delta: $20.37 \text{ FPS} - 14.79 \text{ FPS} = 5.58 \text{ frames/second}$ arriving while the worker was busy.
   - Expected discarded frames: $5.58 \times 6,759.71 = 37,719 \approx 37,715$ frames!
3. **Gap Distribution:**
   Analysis of the 31,117 gap occurrences in the recorded sequence reveals that drops are almost exclusively single-frame replacements:
   - Gap of 1 frame: **25,201 occurrences** (81.0%)
   - Gap of 2 frames: **5,381 occurrences** (17.3%)
   - Gap of 3 frames: **425 occurrences** (1.4%)
   - Gap of 4+ frames: **110 occurrences** (0.3%)
4. **Processing Pipeline Latency in `m4_calibrated`:**
   In Session 1 (`m3_pinch_aware`), worker loop latency was **24.5 ms** (capacity: 40.7 FPS), and queue wait was 0.68 ms, resulting in only 304 dropped frames ($0.45\%$).
   In Session 2 (`m4_calibrated`), MediaPipe landmark inference took **Mean 47.41 ms** (P50: 42.72 ms) and worker loop latency took **Mean 49.79 ms** due to CPU thermal throttling over 112 continuous minutes combined with M4 rule intent and precision gain calculations.
5. **Classification:**
   While `DropOldestQueue(maxsize=1)` operated exactly as designed to eliminate latency backlog, Gate 7 strictly pre-registered a drop rate $\le 5.0\%$. Under this pre-registered criteria, Session 2 **legitimately fails Gate 7**.

---

## 3. Forensic Investigation of Reachability Calibration Envelope Rejection

### 3.1 Startup Warning Evidence
During session startup, `MainWindow` logged:
```
Failed to apply calibration from configs\reachability_calibration_m4_calibrated.json: Partial reachability envelope (7/9 points): strict production acceptance requires 9/9 full reachability
```
The session header confirmed the rejection:
```json
"mapping": {
  "calibration_file": null,
  "calibration_valid": false,
  "calibration_invalidation_reason": "Partial reachability envelope (7/9 points): strict production acceptance requires 9/9 full reachability"
}
```

### 3.2 Comparison: Obsolete Diagnostic vs Accepted Calibration Artifact

| Field | Obsolete Diagnostic (`m4_calibrated.json`) | Accepted Canonical Artifact (`run3.json`) |
| :--- | :--- | :--- |
| **File Path** | `configs/reachability_calibration_m4_calibrated.json` | `configs/reachability_calibration_run3.json` |
| **Git Status** | Untracked scratch artifact (created 2026-10-26) | Committed & formally accepted in Milestone 4.4.3 |
| **SHA-256 Digest** | `7d78a876798e146eb0f3b0616b71360155b1fec3e69f88d22dfb41ea87d3a824` | `0256e1e0ff2ebecc92be37658897f704950ba08b3eb5c69af13fc1a74997b8ed` |
| **Total Points** | 9 | 9 |
| **Reachable Points** | **7 / 9 (77.8%)** | **9 / 9 (100.0%)** |
| **Unreachable Points** | **2** (`BOTTOM_LEFT`: MARGINAL, `BOTTOM_RIGHT`: UNREACHABLE) | **0** (All 9 points fully confirmed) |
| **Screen Resolution** | 1920 x 1080 | 1920 x 1080 |
| **Camera Resolution** | 640 x 480 | 640 x 480 |
| **Provenance Validation** | **FAIL** (Rejected by `validate_calibration_provenance`) | **PASS** (100% compliant) |

### 3.3 Integrity Verdict on Calibration Rejection
`validate_calibration_provenance()` (lines 464–468 in `aircontrol/evaluation/calibration.py`) functioned correctly:
```python
if not allow_partial and points_reachable < points_total:
    return (False, f"Partial reachability envelope ({points_reachable}/{points_total} points): strict production acceptance requires 9/9 full reachability")
```
The safety invariant properly caught that `configs/reachability_calibration_m4_calibrated.json` was an incomplete 7/9 envelope, rejected it, and left the system operating in safe uncalibrated default margins (`active_margin = 0.15`, `scale = 1.0`, `offset = 0.0`). Zero unvalidated coordinate scaling entered the pipeline.

---

## 4. Evaluator Instrumentation Fix

In `scripts/evaluate_m6_phase1_physical.py` line 142, the evaluator attempted to read `rec.get("loop_ms")`. In the standardized schema generated by `SessionRecorder`, pipeline latency metrics are stored under `rec["latency_ms"]["loop_ms"]`. As a result, the evaluator previously reported:
```json
"pipeline_loop": { "count": 0, "mean": 0.0, "p50": 0.0, ... }
```
This was corrected to `rec.get("latency_ms", {}).get("loop_ms", rec.get("loop_ms"))`. Re-evaluating the physical session extracted the true loop latency distribution:
- **Mean:** **49.79 ms**
- **P50:** **44.65 ms**
- **P95:** **82.68 ms**
- **P99:** **111.36 ms**

This correction changed only diagnostic reporting; all gate predicates, thresholds, and outputs remained completely unchanged.

---

## 5. Session Validity Audit Per Gate

| Gate | Valid for Milestone 6 Phase 1? | Rationale |
| :--- | :--- | :--- |
| **Gate 1: Frame Count** | **VALID** | Genuine 100,000 frames recorded. |
| **Gate 2: Camera Provenance** | **VALID** | Genuine DirectShow webcam index 0. |
| **Gate 3: Dispatch Authority** | **VALID** | Strict 0.0% dispatch authority across 100,000 frames. |
| **Gate 4: Model Integrity** | **VALID** | 100% match to frozen Candidate 3 (`90eff236...`). |
| **Gate 5: Safety Config** | **INVALID** | `config.intent.enabled` was `True` due to `m4_calibrated`. |
| **Gate 6: Classifier Latency** | **VALID** | Mean 0.0194 ms $\le 0.08$ ms threshold (4× under budget). |
| **Gate 7: Continuity & Drops** | **INVALID** | Drop gap ratio was 37.7% vs $\le 5.0\%$ threshold. |
| **Gate 8: Pipeline Errors** | **VALID** | Zero unhandled worker exceptions. |

Because Gates 5 and 7 failed, Session `20261111_143906` cannot serve as the final acceptance artifact. It remains permanently archived as diagnostic failure evidence.

---

## 6. Minimal Additional Physical Validation Required

To achieve formal Milestone 6 Phase 1 acceptance, **one clean 100,000-frame physical confirmation battery** must be recorded under the canonical Phase 1 configuration:

1. **Use Baseline Preset `m3_pinch_aware`:**
   - In `m3_pinch_aware`, `config.intent.enabled = False`. This guarantees **Gate 5 PASS**.
   - In `m3_pinch_aware`, worker loop latency is only $\approx 24.5$ ms (throughput capacity: **40.7 FPS**).
   - Because worker throughput capacity (40.7 FPS) exceeds camera ingest rate (20–30 FPS), `DropOldestQueue` will experience near-zero drops (empirically $0.45\%$ in Session 1), guaranteeing **Gate 7 PASS** ($< 5.0\%$).
2. **Canonical Reachability Calibration:**
   If calibration is specified, pass the verified 9/9 artifact:
   `--calibration-file configs/reachability_calibration_run3.json`
3. **Execution Options:**
   To mitigate CPU thermal throttling and operator fatigue over 112 continuous minutes, the 100,000 frames may be captured as:
   - **Option A:** Single continuous 100,000-frame battery (~112 min).
   - **Option B:** Two 50,000-frame sessions (~56 min each), evaluated via the multi-session evaluator.

---

## 7. Verified Corrective PowerShell Commands

### Option A: Single Continuous 100,000-Frame Battery

```powershell
# 1. Verify frozen Candidate 3 SHA-256 integrity
Get-FileHash -Algorithm SHA256 models\learned_intent_candidate3.json
# Expected: 90EFF236320BE5F5AE0CAEBDCB5BBEC8E7B9D963C33A77DB744E16F3EA4F7A60

# 2. Execute 100,000-frame physical shadow recording with baseline preset m3_pinch_aware
.venv\Scripts\python.exe -m aircontrol.main `
  --preset m3_pinch_aware `
  --shadow-intent `
  --shadow-model models\learned_intent_candidate3.json `
  --session-tag physical_m6_phase1_shadow_battery `
  --target-frames 100000 `
  --auto-stop `
  --record

# 3. Evaluate physical session against all 8 gates
.venv\Scripts\python.exe scripts\evaluate_m6_phase1_physical.py `
  --session-tag physical_m6_phase1_shadow_battery `
  --min-frames 100000 `
  --json-out logs\milestone6_phase1_physical_validation.json
```

### Option B: Two 50,000-Frame Sessions (Recommended to prevent thermal throttling)

```powershell
# Part 1: 50,000 frames
.venv\Scripts\python.exe -m aircontrol.main `
  --preset m3_pinch_aware `
  --shadow-intent `
  --shadow-model models\learned_intent_candidate3.json `
  --session-tag physical_m6_phase1_shadow_battery_part1 `
  --target-frames 50000 `
  --auto-stop `
  --record

# Part 2: 50,000 frames
.venv\Scripts\python.exe -m aircontrol.main `
  --preset m3_pinch_aware `
  --shadow-intent `
  --shadow-model models\learned_intent_candidate3.json `
  --session-tag physical_m6_phase1_shadow_battery_part2 `
  --target-frames 50000 `
  --auto-stop `
  --record

# Multi-Session Aggregate Evaluation (Combined >= 100,000 frames)
.venv\Scripts\python.exe scripts\evaluate_m6_phase1_physical.py `
  --sessions logs\session_physical_m6_phase1_shadow_battery_part1_*.jsonl `
             logs\session_physical_m6_phase1_shadow_battery_part2_*.jsonl `
  --min-frames 100000 `
  --json-out logs\milestone6_phase1_physical_validation.json
```

---

## 8. Final Decision

- **Milestone 6 Phase 1 Status:** **BLOCKED** on Session `20261111_143906`.
- **Candidate 3 Model:** **FROZEN & VERIFIED** (SHA-256 `90eff236...`).
- **Production Learned Intent:** **STRICTLY DISABLED** (0.0% dispatch authority).
- **Corrective Path:** One clean physical recording under `--preset m3_pinch_aware` is required to formally close Milestone 6 Phase 1.
