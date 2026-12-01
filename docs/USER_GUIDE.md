# AirControl AI — User Setup & Operations Guide

**Target Platform:** Windows 10 / 11 (x64) with consumer USB or integrated webcam  
**Python Requirement:** Python `>= 3.10` (verified on Python `3.14.3` in `.venv`)  
**Default Safe Policy:** `control_state` always boots `DISABLED`; `config.intent.enabled == False` (`mode = "rule"`, `shadow_mode = False`)

---

## 1. Prerequisites & Installation

### Option A — Developer / Python Virtual Environment Setup (Recommended)

1. **Clone and create a virtual environment:**
   ```powershell
   git clone https://github.com/skhan471/aircontrol-ai.git
   cd aircontrol-ai
   python -m venv .venv
   .\.venv\Scripts\Activate.ps1
   ```
2. **Install AirControl AI and dependencies from [`pyproject.toml`](../pyproject.toml):**
   ```powershell
   python -m pip install --upgrade pip
   pip install -e ".[dev]"
   ```
3. **Verify MediaPipe Hand Landmarker asset:**
   - Ensure `models/hand_landmarker.task` is present locally (this `7,819,105`-byte binary asset is intentionally git-ignored; download the official MediaPipe `hand_landmarker.task` float16 model if absent and verify its SHA-256 equals `FBC2A30080C3C557093B5DDFC334698132EB341044CCEE322CCF8BCF3607CDE1`):
     ```powershell
     Invoke-WebRequest -Uri "https://storage.googleapis.com/mediapipe-models/hand_landmarker/hand_landmarker/float16/1/hand_landmarker.task" -OutFile "models\hand_landmarker.task"
     (Get-FileHash .\models\hand_landmarker.task -Algorithm SHA256).Hash
     ```
   - Verify the frozen learned intent weights [`models/learned_intent_candidate3.json`](../models/learned_intent_candidate3.json) (`2,193` bytes, SHA-256 `90eff236320be5f5ae0caebdcb5bbec8e7b9d963c33a77db744e16f3ea4f7a60`) are tracked and intact.
4. **Run a headless smoke check (no camera required):**
   ```powershell
   .\.venv\Scripts\python.exe scripts/smoke_check.py
   ```

### Option B — Standalone Windows Executable Bundle

AirControl AI can be built and launched as a self-contained Windows `--onedir` package via PyInstaller (see [`packaging/aircontrol.spec`](../packaging/aircontrol.spec) and [`MILESTONE_7_ACCEPTANCE.md`](MILESTONE_7_ACCEPTANCE.md)):

```powershell
# Build and run 3 automated isolated headless smoke checks
.\.venv\Scripts\python.exe scripts/build_windows_package.py

# Launch the packaged desktop app (bundles models/hand_landmarker.task & Candidate 3)
.\dist\AirControlAI\AirControlAI.exe
```

User settings (`%APPDATA%\AirControlAI\settings.json`), session logs (`logs/`), and exported reports are always stored outside the temporary bundle directory so upgrades never overwrite user data.

---

## 2. 60-Second Quick-Start & Safety Controls

### Launching the Desktop Application

```powershell
# Standard safe launch (default preset: m3_pinch_aware, rule intent, DISABLED preview)
.\.venv\Scripts\python.exe -m aircontrol.main

# Launch with explicit camera parameters
.\.venv\Scripts\python.exe -m aircontrol.main --camera 0 --width 640 --height 480 --fps 30
```

### Mandatory Safety Architecture

AirControl AI is engineered around fail-closed OS input safety:

| Safety Control | Shortcut / Trigger | Behavior |
| :--- | :--- | :--- |
| **Safe Startup (`DISABLED`)** | Automatic on launch | OS mouse injection is strictly disabled on boot regardless of saved settings. Preview landmarks and telemetry first. |
| **Arm / Disarm Toggle** | **`ARM DESKTOP CONTROL`** button | Explicitly enables or disables live Windows cursor and click injection. Cannot arm while paused. |
| **Pause / Resume Pipeline** | **`Pause`** / **`Resume`** button | Immediately disarms control (`DISABLED`), calls `release_all()`, and pauses frame processing without closing the app. |
| **Global Emergency Stop** | **`Ctrl+Alt+Shift+Q`** *(system-wide Win32 hotkey)* | Registered via Win32 `RegisterHotKey` in [`hotkey.py`](../aircontrol/control/hotkey.py). Works even when another window or fullscreen app has focus. Instantly halts injection, releases all held mouse buttons, and latches `EMERGENCY_STOP`. |
| **Local Emergency Stop** | **`Esc`** or red **`EMERGENCY STOP`** button | Immediate halt when the AirControl AI window has focus. Click **Arm** (after resetting E-Stop) to resume. |
| **Auto-Suspension on Tracking Loss** | Automatic (`150 ms` grace / `300 ms` open-hand reacquisition) | If hand tracking drops for `>= 150 ms`, control transitions to `SUSPENDED` and immediately releases any held mouse button. Resuming requires an open hand held steadily for `300 ms` continuously. |
| **Settings & Export Safety** | **`Ctrl+,`** (Settings) / **`Ctrl+E`** (Export) | Opening the Settings or Report Export modal automatically disarms live control (`DISABLED`) and releases held buttons first. |

### Core Hand Gestures

- **Cursor Movement:** Tracked from the stable **Index MCP** joint (Landmark `5`) rather than the fingertip, eliminating finger-closure cursor kick.
- **Left Click:** Brief thumb-tip (Landmark `4`) to index-tip (Landmark `8`) pinch. Pinch-onset target latching locks the cursor coordinate during closure.
- **Click & Drag:** Pinch and hold while translating the hand; release fingers to drop (`mouse_up`). Tracking loss during a drag cleanly releases the held button.
- **Vertical Scroll:** Two-finger/vertical scroll gesture when active in presets with scroll enabled.
- **Dwell Click (in `m4_dwell` / `m4_full`):** Hold cursor steadily on target until the dwell progress indicator reaches `100%`.

---

## 3. Camera, Lighting & Performance Tuning

### Why Indoor Webcams Drop to ~15 FPS (DirectShow Auto-Exposure)

By default (`exposure = None`), Windows DirectShow UVC drivers enable **auto-exposure**. Under typical indoor desk lighting, the camera firmware doubles sensor integration time from `~32 ms` (`30 FPS`) to `~64 ms` (`~15.6 FPS`) to brighten the image—even when CPU inference is fast (`13–16 ms`).

The live dashboard monitors **Capture FPS**, **Processed FPS**, and **Infer Capacity** separately and displays an amber **Auto-Exposure Warning Badge** whenever `Capture FPS < 25.0` while `infer_ms < 25.0 ms`.

### Locking Manual DirectShow Exposure (`>= 25–30 FPS`)

- **Via Settings Modal (`Ctrl+,`):** Switch **Exposure Mode** from `Auto` to `Manual` and adjust the **Manual Exposure (EV)** slider between **`-6` and `-3`** (supported range `-13..0`). Recommended starting values:
  - Bright daylight / well-lit desk: **`-6`**
  - Backlit / high-contrast room: **`-5`**
  - Dim indoor room: **`-4`** (or **`-3`** if too dark)
- **Via CLI:**
  ```powershell
  .\.venv\Scripts\python.exe -m aircontrol.main --camera 0 --width 640 --height 480 --fps 30 --fourcc MJPG --exposure -5 --queue-size 3
  ```

### AC Power & CPU Throttling Guard (`--require-ac-perf`)

For high-framerate validation or benchmark recordings, pass **`--require-ac-perf`** (or enable it in Settings `Ctrl+,`):

```powershell
.\.venv\Scripts\python.exe -m aircontrol.main --require-ac-perf --preset m4_calibrated --calibration-file configs/reachability_calibration_run3.json --exposure -5 --queue-size 3
```

Before opening the camera or creating any `.jsonl` file, [`power_guard.py`](../aircontrol/core/power_guard.py) queries Windows WMI/CIM (`BatteryStatus.PowerOnline` and `Win32_Processor.CurrentClockSpeed`) and exits fail-fast if the host is on DC battery (`PowerOnline=False`) or throttled to `<= 1000 MHz`.

> [!TIP]
> **Dell Laptop `~804 MHz` Throttle Troubleshooting:** Some Dell laptops throttle CPU clocks to `~804 MHz` even when plugged into a low-wattage USB-C adapter or after waking from sleep on battery. Plug in the official AC barrel/USB-C charger, set **Windows Settings -> System -> Power & battery -> Power mode** to **Best performance**, and verify `CurrentClockSpeed > 1000 MHz` in PowerShell before recording:
> ```powershell
> Get-CimInstance Win32_Processor | Select-Object Name, CurrentClockSpeed, MaxClockSpeed
> ```

---

## 4. Calibration, Presets & Opt-In Intent Modes

### 2-Minute Nine-Point Reachability Calibration

To eliminate "gorilla arm" shoulder fatigue and map your comfortable hand envelope to all 4 corners of a `1920x1080` monitor, run the interactive 9-point calibrator:

```powershell
.\.venv\Scripts\python.exe scripts/calibrate_reachability.py --live --preset m4_calibrated --camera 0 --output configs/reachability_calibration_user.json
```

Confirm the summary prints `FULL NINE-POINT REACHABILITY ACHIEVED (9/9 points)` and `Is Valid: True`. A verified reference calibration profile is included at [`configs/reachability_calibration_run3.json`](../configs/reachability_calibration_run3.json).

### Control Presets

| Preset | UI Primary | Filter & Stabilization Stack | Recommended Use |
| :--- | :---: | :--- | :--- |
| `m3_pinch_aware` | Yes *(Default)* | Index MCP + Adaptive One Euro + Pinch Stabilization + Target Latch | Safe frozen baseline; zero calibration required |
| `m4_calibrated` | Yes | One Euro + Precision Gain + Pinch-Lock (`0.20 s` lookback) + 9-Point Calibration | Everyday full-screen desktop precision & benchmarks |
| `m4_full` | Yes | `m4_calibrated` + Rule Intent + Dwell Click (`1.0 s`) + Scroll | Hands-free dwell clicking + pinch support |
| `m2_default` | Yes | Raw direct mapping + hysteresis + target latch | Legacy baseline comparison |
| `baseline_raw`, `m3_fixed`, `m3_one_euro`, `m4_rule_intent`, `m4_dwell`, `m4_precision`, `m4_pinch_lock` | CLI / Ablation | Component ablation presets | Research & ablation studies (`C1`–`C6`) |

### Opt-In Learned Intent Modes (`rule` / `shadow` / `learned_canary`)

Default runtime behavior is permanently frozen at `config.intent.enabled == False`, `mode == "rule"`, `shadow_mode == False`. Learned intent arbitration using frozen Candidate 3 ([`models/learned_intent_candidate3.json`](../models/learned_intent_candidate3.json)) is strictly **opt-in**:

- **`--intent-mode rule`** *(Default)*: Deterministic rule/pinch baseline (`0%` learned authority).
- **`--intent-mode shadow`** *(or `--shadow-intent`)*: Runs Candidate 3 observation-only (`0%` dispatch authority) and logs telemetry.
- **`--intent-mode learned_canary`**: Activates the Phase 2 Safety-Veto + Active-Closing arbiter (`VETO_CLICK` suppresses fast ballistic transit pinches while `PRESERVE_DRAG` protects held drags and fail-closed lockout/fallback guarantees `0` stuck OS buttons).

```powershell
# Opt-in calibrated canary launch
.\.venv\Scripts\python.exe -m aircontrol.main `
  --preset m4_calibrated `
  --calibration-file configs/reachability_calibration_run3.json `
  --intent-mode learned_canary `
  --exposure -5 --queue-size 3
```

### Configuration Precedence & `--ignore-user-settings`

Settings resolve in strict deterministic order:

```text
Hardcoded Safe Defaults  <  %APPDATA%\AirControlAI\settings.json  <  Explicit CLI Arguments
```

For reproducible research recordings or scripted benchmarks, pass **`--ignore-user-settings`** so local GUI preferences saved in `%APPDATA%\AirControlAI\settings.json` are bypassed completely. You can also target a custom settings path with `--settings-file <path>`.

---

## 5. Session Recording, Report Export & Research CLI Reference

### 5.1 Recording Sessions (`.jsonl`)

Session recording writes landmark-only JSONL telemetry (zero raw webcam video or PII) into `logs/`:

```powershell
.\.venv\Scripts\python.exe -m aircontrol.main `
  --ignore-user-settings --require-ac-perf `
  --preset m4_calibrated --intent-mode learned_canary `
  --calibration-file configs/reachability_calibration_run3.json `
  --task-mode ALL --task-seed 42 --exposure -5 --queue-size 3 `
  --record --session-tag my_eval_run --output logs/session_my_eval_run.jsonl
```

### 5.2 One-Click & CLI Benchmark Report Exporter

- **Desktop GUI:** Press **`Ctrl+E`** (`File -> Export Session Report...`), select one `.jsonl` log for a Single-Session report or two logs (`Arm A` + `Arm B`) for a Paired A/B report, choose `Markdown`, `Offline HTML`, or `Both`, and click **Export Report**.
- **CLI:**
  ```powershell
  # Single-session report
  .\.venv\Scripts\python.exe -m aircontrol.evaluation.report_export `
    --session logs/session_my_eval_run.jsonl --format both --output-dir logs/reports

  # Paired A/B comparison (Arm B minus Arm A deltas)
  .\.venv\Scripts\python.exe -m aircontrol.evaluation.report_export `
    --session logs/arm_a_rule.jsonl --compare logs/arm_b_canary.jsonl `
    --format both --output-dir logs/reports
  ```
  Exported `.html` reports are 100% self-contained offline files with embedded CSS and `@media print` styling for clean browser **Print -> Save as PDF**.

### 5.3 Strict Deterministic Replay

Verify `100.0%` bit-identical gesture and cursor determinism on any recorded session:

```powershell
.\.venv\Scripts\python.exe scripts/replay_session.py logs/session_my_eval_run.jsonl --strict
```

### 5.4 Milestone 8 6-Configuration Ablation & Multi-Participant Cohort CLI

- **Run `C1`–`C6` Offline Open-Loop Ablation Ladder (`JSON`, `CSV`, `Markdown`, IEEE `booktabs` `LaTeX`, `HTML`):**
  ```powershell
  .\.venv\Scripts\python.exe scripts/run_m8_ablation.py `
    --sessions logs/session_1.jsonl logs/session_2.jsonl `
    --calibration-file configs/reachability_calibration_run3.json `
    --seed 42 --resamples 10000 --tag baseline --output-dir reports/m8_ablation_baseline
  ```
- **Initialize a Counterbalanced Zero-PII Study Manifest (`5–8` Participants):**
  ```powershell
  .\.venv\Scripts\python.exe scripts/run_m8_cohort.py `
    --init-manifest reports/m8_study/study_manifest_6p.json --participants 6 --seed 42
  ```
- **Aggregate Completed Study Cohort (Participant-Level Stats + Lighting & Speed Strata):**
  ```powershell
  .\.venv\Scripts\python.exe scripts/run_m8_cohort.py `
    --manifest reports/m8_study/study_manifest_6p.json `
    --calibration-file configs/reachability_calibration_run3.json `
    --seed 42 --resamples 10000 --tag study_6p --output-dir reports/m8_cohort_study
  ```
  See [`MILESTONE_8_STUDY_PROTOCOL.md`](MILESTONE_8_STUDY_PROTOCOL.md) for the complete human-subjects experimental procedure.

---

## 6. Troubleshooting Reference

| Symptom | Root Cause | Resolution |
| :--- | :--- | :--- |
| **Camera fails to open / busy warning** | Another app (Teams, Zoom, OBS, browser tab) holds exclusive DirectShow access, or wrong `--camera` index | Close other camera apps, click **Reconnect** in the toolbar, or switch camera device in Settings (`Ctrl+,`) / `--camera 1`. Use `--synthetic` for camera-free testing. |
| **Capture FPS stuck around `15 FPS` indoors (amber HUD warning)** | Windows DirectShow auto-exposure doubled shutter integration time (`~64 ms`) under indoor lighting | Open Settings (`Ctrl+,`), set Exposure Mode to **Manual**, and set EV to **`-5`** (or `-6` to `-3`), or launch with `--exposure -5 --fourcc MJPG`. |
| **High `infer_ms` (`> 40 ms`), high drops, or `--require-ac-perf` exits non-zero** | Laptop running on DC battery or throttled to `~804 MHz` under Balanced/Battery Saver mode | Connect official AC charger, switch Windows Power Mode to **Best performance**, verify `Win32_Processor.CurrentClockSpeed > 1000 MHz`, and re-launch. |
| **Corrupt or invalid `settings.json`** | Manual edit broke JSON syntax or Pydantic schema bounds | AirControl AI fails closed automatically to safe defaults (`DISABLED`, `m3_pinch_aware`, `mode="rule"`). Open Settings (`Ctrl+,`) and click **Reset to Safe Defaults** + **Save & Apply**, or delete `%APPDATA%\AirControlAI\settings.json`. |
| **Cursor stops moving & status shows `SUSPENDED`** | Hand left camera FOV or MediaPipe confidence dropped for `>= 150 ms` | Hold an **open hand** (unpinched) steadily inside the camera frame for `300 ms`; control resumes automatically with zero stuck clicks. |
| **Canary mode shows fallback/lockout or SHA mismatch** | Model path missing or edited away from frozen Candidate 3 weights | Restore [`models/learned_intent_candidate3.json`](../models/learned_intent_candidate3.json) (expected SHA-256 `90eff236320be5f5ae0caebdcb5bbec8e7b9d963c33a77db744e16f3ea4f7a60`), or revert immediately to `--intent-mode rule`. |
