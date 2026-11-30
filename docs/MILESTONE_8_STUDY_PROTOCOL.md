# AirControl AI — Milestone 8 Multi-Participant Evaluation Study Protocol

**Protocol Version:** `1.0`  
**Date:** 2026-11-29  
**Generator & Manifest Schema:** [`aircontrol/evaluation/study_protocol_m8.py`](file:///d:/Ms%20Data%20Science%20files/projects/aircontrol-ai/aircontrol/evaluation/study_protocol_m8.py)  
**Cohort Aggregator CLI:** [`scripts/run_m8_cohort.py`](file:///d:/Ms%20Data%20Science%20files/projects/aircontrol-ai/scripts/run_m8_cohort.py)  
**Frozen Learned Intent Artifact:** [`models/learned_intent_candidate3.json`](file:///d:/Ms%20Data%20Science%20files/projects/aircontrol-ai/models/learned_intent_candidate3.json) (SHA-256 `90eff236320be5f5ae0caebdcb5bbec8e7b9d963c33a77db744e16f3ea4f7a60`)

> [!IMPORTANT]
> **Scientific Scope & Evidence Separation:**  
> This protocol defines both (a) **live closed-loop paired A/B evaluation** (`m4_calibrated/rule` vs. opt-in `m4_calibrated/learned_canary`) and (b) **offline open-loop 6-configuration ablation replay** (`C1`–`C6`) over identical recorded landmark streams. All software tooling and synthetic 6-participant validation are complete and verified in Milestone 8; live recruitment of external human participants (`P01`–`P08`) is an optional human-subjects execution phase governed by this protocol.

---

## 1. Experimental Design & Counterbalancing Architecture

The study uses a **within-subject counterbalanced factorial design** across `N = 6` participants (configurable `5–8` via `--participants`):

- **Sessions per Participant:** `2` sessions (`S1`, `S2`) separated by at least `24` hours to evaluate day-to-day repeatability and wash out single-session motor fatigue.
- **Lighting Factor (3 Levels):**
  1. `bright_daylight` — Uniform ambient/daylight illumination (`~400–800 lux`), locked manual DirectShow exposure `-6 EV`.
  2. `dim_room` — Low-light indoor desk environment (`~40–100 lux`), locked manual DirectShow exposure `-4 EV`.
  3. `backlit_high_contrast` — Strong light source / window behind the operator creating high foreground-background contrast, locked manual DirectShow exposure `-5 EV`.
- **Movement Speed Factor (2 Levels):**
  1. `slow_deliberate` — Precision-prioritized pointing ("prioritize landing cleanly inside the center of each target with steady deliberate motion").
  2. `fast_ballistic` — Throughput-prioritized pointing ("acquire and click each target as quickly as possible while maintaining control").
- **Live A/B Arm Order (Counterbalanced Within Every Cell):**
  - `["rule", "learned_canary"]` (`rule_first`) vs. `["learned_canary", "rule"]` (`canary_first`).
- **Offline 6-Configuration Ablation Ladder (Replayed on Identical Landmark Streams):**
  - `C1` (`baseline_raw/rule`) → `C2` (`m3_fixed/rule`) → `C3` (`m3_one_euro/rule`) → `C4` (`m3_pinch_aware/rule`) → `C5` (`m4_calibrated/rule`) → `C6` (`m4_calibrated/learned_canary`).

### Canonical Exact Balance Properties (`N = 6`, `36` Scheduled Cells)

| Marginal / Design Constraint | Exact Balance Achieved (`N = 6`, `seed = 42`) |
| :--- | :--- |
| **Per Participant (`P01`–`P06`)** | `6` unique `(lighting, speed)` cells (`3` in `S1`, `3` in `S2`); `2` of each lighting; `3` slow / `3` fast; `3` `rule_first` / `3` `canary_first` |
| **Per Session (`S1`, `S2`)** | `18` cells each: `6` per lighting (`2/2/2` exact Latin-square balance at Block 1, Block 2, Block 3); `9` slow / `9` fast; `9` `rule_first` / `9` `canary_first` |
| **Per Lighting Level (`3` levels)** | `12` cells each: `6` slow / `6` fast; `6` `rule_first` / `6` `canary_first` |
| **Per Movement Speed (`2` levels)** | `18` cells each: `9` `rule_first` / `9` `canary_first`; `9` in `S1` / `9` in `S2` |
| **Per `(Lighting × Speed)` Combination (`6` cells)** | `6` participants each: exact `3` `rule_first` / `3` `canary_first` |

---

## 2. Ethics, Informed Consent & Zero-PII Checklist

Before recording any external participant, the study facilitator must verify every item below:

- [ ] **Voluntary Informed Consent:** Written/recorded consent obtained explaining task duration (~35–40 min per session), right to pause or withdraw at any time without penalty, and mild arm-fatigue ergonomics.
- [ ] **Zero Raw Video Storage:** Confirm AirControl AI logs **21 MediaPipe hand landmarks, timestamps, cursor coordinates, and task events ONLY** (`.jsonl`). No webcam frames, RGB video, audio, or face images are written to disk.
- [ ] **Strict Anonymization (Zero PII):** Assign only an anonymized code `P01`–`P08`. Never store participant names, emails, demographics, or contact details inside `manifest.json`, `.jsonl` headers, or calibration filenames. `StudyManifest` and `StudyCellSpec` enforce `ConfigDict(extra="forbid")` and `^P\d{2}$` regex validation.
- [ ] **Physical & OS Safety Brief:** Demonstrate the **Arm / Disarm** button, safe startup (`ControlState.DISABLED`), and the **Global Emergency Stop** (`Ctrl+Alt+Shift+Q` or `Esc`) before starting calibration. Confirm participants can rest their arm at any moment (auto-suspension releases all OS mouse buttons within `150 ms`).

---

## 3. Hardware, Power & DirectShow Lighting Preflight

Every recording session MUST satisfy the following reproducible hardware lock:

1. **AC Power & CPU Performance Lock:** Connect the laptop/desktop to AC mains power and set Windows Power Plan to *Best Performance*. All generated CLI commands pass **`--require-ac-perf`**, which runs the Windows WMI preflight (`PowerOnline == True` and `CurrentClockSpeed > 1000 MHz`) and exits fail-fast before opening the camera if throttled.
2. **Configuration Isolation:** All generated commands pass **`--ignore-user-settings`** so persisted `%APPDATA%\AirControlAI\settings.json` preferences can never leak across cells or operators.
3. **Camera Stream & Manual Exposure Lock:**
   - Capture parameters: `--camera 0 --width 640 --height 480 --fps 30 --fourcc MJPG --queue-size 3`.
   - Manual DirectShow exposure is locked per lighting condition (`--exposure -6` for `bright_daylight`, `-4` for `dim_room`, `-5` for `backlit_high_contrast`) to eliminate Windows UVC auto-exposure frame-rate collapse (`Capture FPS < 25`).
   - Verify the live HUD shows **Capture FPS ≥ 28**, **Processed FPS ≥ 28**, and zero amber Auto-Exposure warnings before arming control.
4. **Seating & Ergonomics:** Seat participant `55–70 cm` from the `1920×1080` monitor with the webcam centered above the screen, elbow resting comfortably on a desk/armrest to minimize shoulder strain.

---

## 4. Two-Minute Guided Calibration Sequence

At the start of **Session 1** (and re-verified at the start of **Session 2** if seating or camera angle shifted), run the 9-point reachability calibrator for participant `PXX`:

```powershell
.venv\Scripts\python.exe scripts/calibrate_reachability.py `
  --live --preset m4_calibrated --camera 0 `
  --output configs/reachability_calibration_P01.json
```

1. **Neutral Rest Pose (~15 s):** Rest elbow on desk, raise open hand in neutral center position, confirm steady 21-landmark detection.
2. **9-Point Perimeter & Corner Dwell Confirmation (~75 s):** Move cursor smoothly to each of the 9 targets (Center, 4 Edges, 4 Corners) and hold/pinch to confirm.
3. **Validation Gate (~15 s):** Confirm terminal output reports `FULL NINE-POINT REACHABILITY ACHIEVED (9/9 points)` and `Is Valid: True`. If `< 9/9` points are reachable, adjust seating distance `5–10 cm` and repeat before starting Block 1.

---

## 5. Exact Trial Order, Pacing & Mandatory Fatigue Breaks

Each scheduled cell (`PXX_S{1,2}_B{1,2,3}`) runs **two counterbalanced live arms** (`--task-mode ALL`, `39` trials per arm) in the exact order specified by `arm_order`:

1. **`HOLD_STILL` (3 trials × 10 s = 30 s):** Hold cursor motionless at center target without pinching.
2. **`SLOW_TRACE` (1 trial):** Trace smooth continuous target trajectory without pinching.
3. **`PINCH_ON_TARGET` (10 trials):** Aim at stationary targets and execute clean deliberate thumb-index pinch clicks.
4. **`DISTRACTORS` (1 trial × 30 s):** Perform natural non-click hand motions (hovering, waving, open-hand transit, postural shifts) without intentional clicking.
5. **`TARGET_ACQUISITION` (24 trials):** Seeded ISO 9241-411 / Shannon Fitts' Law multi-directional target acquisition across widths `W ∈ {32, 64, 96} px` and distances `D ∈ {220, 360, 500} px`, using the deterministic per-cell `--task-seed`.

### Mandatory Anti-Fatigue Schedule

| Transition | Mandatory Break | Purpose |
| :--- | :---: | :--- |
| **Between Arm 1 and Arm 2 (within a block)** | **`90 seconds`** (arm fully lowered on desk) | Prevent within-cell motor fatigue carryover between `rule` and `learned_canary` |
| **Between Block 1 → Block 2 → Block 3** | **`3 minutes`** (while adjusting lighting & exposure) | Prevent cumulative "gorilla arm" shoulder fatigue across lighting blocks |
| **Between Session 1 and Session 2** | **`≥ 24 hours`** | Separate-day reproducibility and motor learning washout |

---

## 6. Data Hygiene, Exclusion Rules & Statistical Plan

All exclusion criteria are **pre-registered and automated** in [`cohort_m8.py`](file:///d:/Ms%20Data%20Science%20files/projects/aircontrol-ai/aircontrol/evaluation/cohort_m8.py):

1. **Immutable SHA-256 Provenance:** Every completed cell log is hashed on ingestion (`sha256`). If the manifest records an expected `sha256` and the file digest mismatches, the cell is flagged **`CORRUPT / SHA_MISMATCH`** and excluded from primary aggregation.
2. **Hardware / Frame-Drop Compliance Flags:**
   - **Capture FPS Warning (`< 25.0 FPS`):** Flags probable Windows DirectShow auto-exposure throttling (reported in Data Quality table; excluded from latency-sensitive claims unless explicitly retained under documented environmental waiver).
   - **Gate 7 Frame-Drop Threshold (`> 5.0%` `frame_id` gaps):** Flags CPU thermal throttling or USB bus stalls.
   - **Tracking Coverage Floor (`< 50%` tracked frames or `< 10` active frames):** Marks cell incomplete / hardware-invalid.
3. **OS Safety Invariant:** Every cell and configuration must achieve **`0` stuck OS buttons** and **`0` unauthorized `mouse_down` events** (hard safety audit invariant).
4. **Anti-Pseudo-Replication Statistical Plan:**
   - **Primary Statistical Unit:** **Participant-level mean (`N = 6` paired participants)** across `C1`–`C6` to guarantee statistical independence of observations.
   - **Secondary Sensitivity Check:** **Unit/trial-level paired analysis** across all paired trial units (`N = 36 × 39` in a full 6-participant cohort) to measure within-session precision.
   - **Stratified Breakdowns:** Separate summaries by **Lighting (`3` levels)** and **Movement Speed (`2` levels)**.
   - **Inferential Tests (`seed = 42`):** Two-sided paired Wilcoxon signed-rank test, Holm-Bonferroni step-down family-wise correction across adjacent ladder (`C1→C2`..`C5→C6`) and anchor comparisons (`C1→C4`, `C1→C6`, `C4→C6`), deterministic `10,000`-resample bootstrap 95% CIs, rank-biserial correlation `r`, and Cliff's delta `δ`.

---

## 7. Turnkey CLI Execution Workflow

### Step A — Generate a Counterbalanced Study Manifest
```powershell
.venv\Scripts\python.exe scripts/run_m8_cohort.py `
  --init-manifest reports/m8_study/study_manifest_6p.json `
  --participants 6 --seed 42
```

### Step B — Record Scheduled Cells Using Pre-Built Commands
Read each cell's `cli_commands` in `study_manifest_6p.json`, execute `arm_1_*` and `arm_2_*` with the mandatory breaks, and record the resulting `.jsonl` path, SHA-256, and `"status": "completed"` in the manifest.

### Step C — Aggregate Cohort & Export 5 Publication Formats
```powershell
.venv\Scripts\python.exe scripts/run_m8_cohort.py `
  --manifest reports/m8_study/study_manifest_6p.json `
  --seed 42 --resamples 10000 --tag study_6p `
  --output-dir reports/m8_cohort_study
```
Outputs: `m8_cohort_<tag>.json`, `_participants.csv`, `_stratified.csv`, `_ablation_summary.csv`, `_stats.csv`, `.md`, `.tex` (IEEE `booktabs`), and self-contained offline `.html` (`@media print`).
