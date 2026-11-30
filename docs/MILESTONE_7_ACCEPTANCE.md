# AirControl AI — Milestone 7: Production PySide6 Desktop Application & Packaging Acceptance Report

**Project:** AirControl AI — Touchless Air-Mouse for Windows  
**Milestone:** 7 (Production PySide6 Desktop Application, Settings/Canary UX, Report Export & Standalone Windows Packaging)  
**Date:** 2026-11-28  
**Author:** Antigravity Autonomous Pair Programmer  
**Formal Closure Verdict:** **`ACCEPTED`** *(3/3 Milestone 7 Steps Complete: Step 7.1 Settings/HUD, Step 7.2 Session & Paired A/B Report Exporter, Step 7.3 Standalone Windows PyInstaller `6.22.3` Build + 3/3 Isolated Headless `.exe` Smoke Checks; `406/406` `pytest` green; `2/2` Frozen M3 Baselines `100.0%` `--strict` PASS; Zero Safety or Default Regressions)*

> [!IMPORTANT]
> **Formal Milestone 7 Closure & Frozen Safety Invariants:**  
> All Milestone 7 deliverables are implemented, headlessly tested, and verified on Windows 11 with zero regressions to frozen Milestone 3–6 baselines:
> - **Safe Startup & Default Policy Intact:** `AppConfig().intent.enabled == False`, `config.intent.mode == "rule"`, `config.intent.shadow_mode == False`, and `control_state` always boots `ControlState.DISABLED` regardless of saved user preferences.
> - **Frozen Candidate 3 Weights Unchanged:** [`models/learned_intent_candidate3.json`](file:///d:/Ms%20Data%20Science%20files/projects/aircontrol-ai/models/learned_intent_candidate3.json) retains exact byte size (`2,193` bytes) and SHA-256 `90eff236320be5f5ae0caebdcb5bbec8e7b9d963c33a77db744e16f3ea4f7a60` in both the repository and the standalone PyInstaller bundle.
> - **Binary Build Hygiene:** `build/` and `dist/` are verified git-ignored in [`.gitignore`](file:///d:/Ms%20Data%20Science%20files/projects/aircontrol-ai/.gitignore).

---

## 1. Deliverables & Architecture Summary

### Step 7.1 — Validated Settings Persistence, PySide6 Settings Modal & Live Telemetry/Canary HUD
- **Settings Store ([`aircontrol/core/settings_store.py`](file:///d:/Ms%20Data%20Science%20files/projects/aircontrol-ai/aircontrol/core/settings_store.py)):**
  - Pydantic-validated `UserSettings` persisted atomically to `%APPDATA%\AirControlAI\settings.json` (with test path override), failing closed to safe defaults on missing, unreadable, malformed, or schema-invalid JSON.
  - Strict configuration precedence in [`aircontrol/main.py`](file:///d:/Ms%20Data%20Science%20files/projects/aircontrol-ai/aircontrol/main.py) (`resolve_runtime_config`): **`Hardcoded Safe Defaults < settings.json < Explicit CLI Arguments`**, plus `--ignore-user-settings` to guarantee 100% isolation for scripted Milestone 8 benchmark runs.
- **Settings Modal ([`aircontrol/ui/settings_dialog.py`](file:///d:/Ms%20Data%20Science%20files/projects/aircontrol-ai/aircontrol/ui/settings_dialog.py)) & Safe Reconfiguration ([`aircontrol/ui/main_window.py`](file:///d:/Ms%20Data%20Science%20files/projects/aircontrol-ai/aircontrol/ui/main_window.py)):**
  - Modal dialog (`Settings` button / `File -> Settings...`, `Ctrl+,`) covering Camera & Manual DirectShow Exposure override (`Auto` vs. `-13..0 EV`), Control Preset & Calibration JSON validation, Opt-In Intent Mode (`rule` / `shadow` / `learned_canary` with explicit amber warning badge & live Candidate 3 SHA-256 check), and `--require-ac-perf` toggle.
  - Applying settings immediately disarms control (`DISABLED`) and invokes `action_backend.release_all()` before atomically reconfiguring pipeline components and `VideoCaptureThread`.
- **Upgraded Live Dashboard ([`aircontrol/ui/dashboard.py`](file:///d:/Ms%20Data%20Science%20files/projects/aircontrol-ai/aircontrol/ui/dashboard.py)):**
  - Separate **Capture FPS**, **Processed FPS**, and **Infer Capacity** cards with a live **DirectShow Auto-Exposure Warning Badge** whenever Capture FPS `< 25.0` while `infer_ms < 25.0 ms`.
  - **Canary Arbiter Status** panel (`RULE` / `SHADOW` / `LEARNED CANARY`, live cumulative `VETO_CLICK` and `static_hover_remapped`, active/lockout/fallback indicators), **Calibration Health** badge (`DEFAULT` / `LOADED` / `INVALID`), top-bar **Pause / Resume** (safely disarming on pause), and 20 Hz UI-thread HUD throttling decoupled from `PipelineWorker`.

### Step 7.2 — One-Click Single-Session & Paired A/B Benchmark Report Exporter
- **Deterministic Report Engine & CLI ([`aircontrol/evaluation/report_export.py`](file:///d:/Ms%20Data%20Science%20files/projects/aircontrol-ai/aircontrol/evaluation/report_export.py)):**
  - Supports **Single-Session** and **Paired A/B (`Arm B - Arm A`)** analysis of `.jsonl` recordings with resilient malformed-line handling and graceful degradation for rule-only / non-task logs.
  - Exports GitHub-flavored **Markdown (`.md`)** and **self-contained offline HTML (`.html`)** with embedded CSS, zero external `http://`/`https://` dependencies, strict HTML escaping, `PASS`/`WARN`/`INFO` badges, and `@media print` styling for browser Print-to-PDF.
  - Warning-free CLI: `python -m aircontrol.evaluation.report_export --session ... [--compare ...] --format md|html|both --output-dir ...`.
  - Verified on the real Nov 28 Phase 2 paired A/B logs: exported `7,877`-byte `.md` and `17,145`-byte offline `.html` with exact `+11.77%` completion delta, `+0.2897 bits/s` Fitts' throughput delta, `-3` `DISTRACTORS` delta, `0.0056 ms` classifier mean, and `38 == 38` OS button balance.
- **PySide6 Export Modal ([`aircontrol/ui/report_export_dialog.py`](file:///d:/Ms%20Data%20Science%20files/projects/aircontrol-ai/aircontrol/ui/report_export_dialog.py)):**
  - Wired via `File -> Export Session Report...` (`Ctrl+E`), safely disarming active control before opening, running generation off-thread via `ReportExportWorker(QThread)` with progress feedback and an **Open Output Folder** action.

### Step 7.3 — Frozen-Aware Resource Resolver & Standalone Windows PyInstaller Smoke Build
- **Resource Resolver ([`aircontrol/core/resources.py`](file:///d:/Ms%20Data%20Science%20files/projects/aircontrol-ai/aircontrol/core/resources.py)):**
  - `resolve_resource_path()` seamlessly resolves read-only bundled assets (`models/hand_landmarker.task`, `models/learned_intent_candidate3.json`, `configs/...`) across dev mode (repo root) and PyInstaller frozen mode (`sys._MEIPASS` / executable directory), while leaving explicit absolute paths untouched and keeping user-writable files (`%APPDATA%\AirControlAI\settings.json`, `logs/`, exported reports) strictly outside `_MEIPASS`.
  - Wired across [`detector.py`](file:///d:/Ms%20Data%20Science%20files/projects/aircontrol-ai/aircontrol/vision/detector.py), [`shadow.py`](file:///d:/Ms%20Data%20Science%20files/projects/aircontrol-ai/aircontrol/intent/shadow.py), [`arbiter.py`](file:///d:/Ms%20Data%20Science%20files/projects/aircontrol-ai/aircontrol/intent/arbiter.py), [`settings_store.py`](file:///d:/Ms%20Data%20Science%20files/projects/aircontrol-ai/aircontrol/core/settings_store.py), and [`main_window.py`](file:///d:/Ms%20Data%20Science%20files/projects/aircontrol-ai/aircontrol/ui/main_window.py), with `multiprocessing.freeze_support()` in [`main.py`](file:///d:/Ms%20Data%20Science%20files/projects/aircontrol-ai/aircontrol/main.py).
- **Reproducible Spec & Build/Smoke Verifier:**
  - [`packaging/aircontrol.spec`](file:///d:/Ms%20Data%20Science%20files/projects/aircontrol-ai/packaging/aircontrol.spec) and [`scripts/build_windows_package.py`](file:///d:/Ms%20Data%20Science%20files/projects/aircontrol-ai/scripts/build_windows_package.py) built with **PyInstaller `6.22.3`** in `.venv`.

---

## 2. Standalone Windows `.exe` Build & Automated Smoke Verification

Machine-readable build/smoke report saved to [`logs/m7_windows_package_smoke.json`](file:///d:/Ms%20Data%20Science%20files/projects/aircontrol-ai/logs/m7_windows_package_smoke.json):

| Verification Check | Observed Result | Verdict |
| :--- | :--- | :---: |
| **PyInstaller Build (`packaging/aircontrol.spec`)** | PyInstaller `6.22.3`, `--onedir` build completed in `214.47 s` (`rc=0`) | **PASS** |
| **Executable & Bundle Footprint** | `dist/AirControlAI/AirControlAI.exe` (`8,080,333` B); total bundle **`356.61 MB`** (`373,927,968` B across `256` files) | **PASS** |
| **Bundled `hand_landmarker.task`** | `_internal/models/hand_landmarker.task` present (`7,819,105` B) | **PASS** |
| **Bundled `learned_intent_candidate3.json`** | `_internal/models/learned_intent_candidate3.json` (`2,193` B), exact SHA-256 **`90eff236320be5f5ae0caebdcb5bbec8e7b9d963c33a77db744e16f3ea4f7a60`** MATCH | **PASS** |
| **Smoke 1: `.exe --help` (isolated CWD)** | Exited `0` in `6.92 s`, CLI help rendered | **PASS** |
| **Smoke 2: Default Safe Startup (isolated CWD)** | `--synthetic --mock-backend --ignore-user-settings --target-frames 8 --auto-stop` exited `0` in `7.48 s`; `8` frames recorded, `preset=m3_pinch_aware`, `mode=rule`, `enabled=False`, `8/8` `DISABLED` | **PASS** |
| **Smoke 3: Opt-In `learned_canary` (isolated CWD)** | `--preset m4_calibrated --intent-mode learned_canary --target-frames 8 --auto-stop` exited `0` in `6.53 s`; `8/8` `intent_arbiter` frames resolved bundled Candidate 3 from `_MEIPASS` with verified SHA-256 & `error=None`, `8/8` `DISABLED` | **PASS** |

---

## 3. Automated Test & Frozen Baseline Regression Verification

| Suite / Check | Observed Result | Verdict |
| :--- | :--- | :---: |
| **M7 Step 7.1 Tests (`tests/test_settings_and_ui_m7.py`)** | `16 passed` (`0` failed) | **PASS** |
| **M7 Step 7.2 Tests (`tests/test_report_export_m7.py`)** | `7 passed` (`0` failed) | **PASS** |
| **M7 Step 7.3 Tests (`tests/test_packaging_m7.py`)** | `4 passed` (`0` failed) | **PASS** |
| **Full Regression Suite (`pytest -q`)** | **`406 passed, 6 deselected, 0 failed`** (`577.32 s`, exit `0`) | **PASS** |
| **Frozen M3 Baseline A (`--strict` replay)** | `3,612 / 3,612 (100.0%)` Gesture & Cursor match (`rc=0`) | **PASS** |
| **Frozen M3 Baseline B (`--strict` replay)** | `4,324 / 4,324 (100.0%)` Gesture & Cursor match (`rc=0`) | **PASS** |
| **`.gitignore` Hygiene Check** | `git check-ignore -v build/ dist/` matched `.gitignore:13-14` (`rc=0`) | **PASS** |
