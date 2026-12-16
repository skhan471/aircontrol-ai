# AirControl AI

> **Adaptive Gesture Stabilization and Intent Recognition Engine for Webcam-Based Desktop Control**

[![AirControl AI CI](https://github.com/skhan471/aircontrol-ai/actions/workflows/ci.yml/badge.svg)](https://github.com/skhan471/aircontrol-ai/actions/workflows/ci.yml)
[![Python](https://img.shields.io/badge/python-3.10%2B%20(3.14%20verified)-informational)](pyproject.toml)
[![Platform](https://img.shields.io/badge/platform-Windows%2010%2F11-blue)](docs/USER_GUIDE.md)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Release](https://img.shields.io/badge/release-v1.0.0--rc2-orange)](https://github.com/skhan471/aircontrol-ai/releases/tag/v1.0.0-rc2)

AirControl AI is a low-latency, fail-safe touchless desktop air-mouse for Windows built on standard consumer webcams, OpenCV (DirectShow), MediaPipe HandLandmarker, PySide6, NumPy, and Pydantic. It replaces noisy fingertip cursor mapping with an adaptive **Index MCP anchor + One Euro filter + pinch-onset target latching + 9-point reachability calibration** stack, paired with an optional, rigorously audited **Safety-Veto + Active-Closing learned intent arbiter** (`--intent-mode learned_canary`).

## Visual Showcase

![AirControl AI — Milestone 4 Preset Comparison](docs/figures/m4_comparison.png)

*Four-panel benchmark comparison across control presets (`m3_pinch`, `m4_rule`, `m4_dwell`, `m4_full`, `m4_prec`, `m4_lock`): Fitts' Law target acquisition time, Shannon throughput, non-click distractor false activations, and `HOLD_STILL` stationary RMS jitter.*

> **Live Demo GIF (`docs/figures/demo.gif`):** No recorded webcam demo GIF is committed yet. Once captured using [`docs/DEMO_SCRIPT.md`](docs/DEMO_SCRIPT.md), drop the compressed clip (`< 5 MB`) at `docs/figures/demo.gif` and embed it here.

---

## 3-Command Quick Start (Windows PowerShell)

```powershell
# 1. Create virtual environment and install package + dev tools
python -m venv .venv; .\.venv\Scripts\Activate.ps1; pip install -e ".[dev]"

# 2. Verify headless pipeline & automated test suite (419 tests, ruff, mypy)
$env:QT_QPA_PLATFORM="offscreen"; $env:AIRCONTROL_MOCK_BACKEND="1"; .\.venv\Scripts\python.exe -m pytest -q

# 3. Launch AirControl AI desktop app (boots safely in DISABLED preview mode)
.\.venv\Scripts\python.exe -m aircontrol.main --camera 0 --width 640 --height 480 --fps 30
```

> **Fresh Clone Requirement for Live Webcam Tracking:** `models/hand_landmarker.task` (`7,819,105` B) is intentionally git-ignored. Headless tests run without it; before launching live webcam control (`python -m aircontrol.main`), download the official MediaPipe float16 model (verified SHA-256 `fbc2a30080c3c557093b5ddfc334698132eb341044ccee322ccf8bcf3607cde1`; see [`docs/USER_GUIDE.md`](docs/USER_GUIDE.md#1-prerequisites--installation)):
> ```powershell
> Invoke-WebRequest -Uri "https://storage.googleapis.com/mediapipe-models/hand_landmarker/hand_landmarker/float16/1/hand_landmarker.task" -OutFile "models\hand_landmarker.task"
> (Get-FileHash .\models\hand_landmarker.task -Algorithm SHA256).Hash
> ```

> **Default Safety Policy:** `control_state` **always** boots `DISABLED` regardless of saved preferences, and default intent settings remain permanently frozen at `AppConfig().intent.enabled == False`, `mode == "rule"`, `shadow_mode == False`. Press **`Ctrl+Alt+Shift+Q`** (system-wide Win32 Global Emergency Stop) or **`Esc`** (window-local) at any time to halt OS input and release held mouse buttons immediately.

---

## Verified Benchmark Highlights

AirControl AI strictly separates **live closed-loop human-in-the-loop A/B evaluations** from **offline open-loop deterministic replay ablations**.

| Evaluation Suite | Evidence Type | Headline Observed Result | Source Report |
| :--- | :---: | :--- | :--- |
| **M6 Phase 2 Paired A/B (`39` matched trials, `seed=42`)** | Live Closed-Loop | **`+11.76%`** target completion (`82.35% -> 94.12%`), **`+0.2897 bits/s`** Fitts' throughput (paired 95% CI `[+0.0282, +0.5574]`), **`0`** missed clicks (`3 -> 0`), **`-66.7%`** non-click false clicks (`9 -> 3`; **`-75%`** on `DISTRACTORS`), **`0.0056 ms`** classifier latency, **`0`** stuck OS buttons (`38 == 38`) | [M6 Phase 2 Acceptance](docs/MILESTONE_6_PHASE_2_ACCEPTANCE.md) |
| **M6 Phase 2 Live Dwell (`m4_full` + `learned_canary`)** | Live Closed-Loop | **`26`** `DWELL_CLICK`s, **`0`** spurious open-hand saturation dwell aborts, **`2`** live transit `VETO_CLICK`s, **`0`** frame drops | [M6 Phase 2 Acceptance](docs/MILESTONE_6_PHASE_2_ACCEPTANCE.md) |
| **M8 6-Config Ablation (`C1 -> C6`, `22,522` fr / `155` units)** | Offline Open-Loop Replay | **`-90.6%`** pinch-onset click offset (`105.18 px -> 9.85 px`, Mean Δ `-93.09 px`, `p_Holm < 0.0001`, `r_rb = -0.986`, Cliff's `δ = -0.898`), **`-59.7%`** jitter energy (`29.08 -> 11.71 px/fr²`, `p_Holm < 0.0001`), **`+0.178`** path efficiency (`0.365 -> 0.548`, `p_Holm < 0.0001`), **`0`** OS stuck buttons across all `C1`–`C6` | [M8 Acceptance](docs/MILESTONE_8_ACCEPTANCE.md) |
| **M7 Standalone Windows Bundle (PyInstaller `6.22.3`)** | Headless `.exe` Smoke | `dist/AirControlAI/AirControlAI.exe` (`356.61 MB`), **`3/3`** isolated smoke runs PASS, bundled Candidate 3 SHA-256 verified | [M7 Acceptance](docs/MILESTONE_7_ACCEPTANCE.md) |
| **M9.1 Static Analysis, CI & Frozen Determinism** | Automated CI Gate | `ruff` **`0`** errors, `mypy` **`0`** errors (`50` files), **`419/419`** headless `pytest` PASS, frozen M3 Baselines `A` (`3,612/3,612`) & `B` (`4,324/4,324`) **`100.0%`** `--strict` replay PASS | [CI Workflow](.github/workflows/ci.yml) |

---

## Architecture & Key Capabilities

- **Decoupled Asynchronous Pipeline ([`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md)):** Dedicated camera capture (`VideoCaptureThread`), bounded `DropOldestQueue` (`--queue-size 3`), MediaPipe HandLandmarker inference, stabilization/arbitration worker (`PipelineWorker`), and 20 Hz throttled PySide6 UI HUD.
- **Adaptive Stabilization Stack:** Stable Index MCP cursor anchor (Landmark `5`), speed-adaptive One Euro filter with pinch-onset damping, `0.20 s` pinch-lock lookback, fine-movement precision gain, and 9-point full-screen reachability calibration (`scripts/calibrate_reachability.py`).
- **Opt-In Learned Intent Canary (`--intent-mode learned_canary`):** Sub-millisecond NumPy-only logistic classifier ([`models/learned_intent_candidate3.json`](models/learned_intent_candidate3.json), SHA-256 `90eff236320be5f5ae0caebdcb5bbec8e7b9d963c33a77db744e16f3ea4f7a60`) with Safety-Veto ballistic pinch blocking, Active-Closing hover remapping, `PRESERVE_DRAG` continuity, and fail-closed fallback.
- **Production PySide6 Desktop UX:** Validated `%APPDATA%\AirControlAI\settings.json` persistence (`Ctrl+,` Settings Modal, manual DirectShow exposure override `-13..0 EV`, live Capture vs. Processed FPS & Auto-Exposure warning badge, `--require-ac-perf` Windows WMI preflight), and one-click Single-Session / Paired A/B report export (`Ctrl+E` -> Markdown & offline `@media print` HTML).
- **Research & Reproducibility Harness:** Deterministic `--strict` JSONL replay (`scripts/replay_session.py`), 6-configuration Wilcoxon/Holm-Bonferroni/bootstrap ablation CLI (`scripts/run_m8_ablation.py`), and zero-PII counterbalanced multi-participant study manifest & cohort aggregator (`scripts/run_m8_cohort.py`).

---

## Project Milestone Status

| Milestone | Scope | Status | Reference |
| :--- | :--- | :---: | :--- |
| **Milestones 1–4** | Vision substrate, Win32 `ActionBackend`, deterministic replay harness, One Euro filter, dwell/scroll & 9-point reachability calibration | **CLOSED** | [M4 Acceptance](docs/MILESTONE_4_4_ACCEPTANCE_REPORT.md) |
| **Milestone 5** | Offline Learned Intent Engine — Frozen Candidate 3 (`models/learned_intent_candidate3.json`) | **CLOSED (FROZEN)** | [M5 Acceptance](docs/MILESTONE_5_OFFLINE_ACCEPTANCE_REPORT.md) |
| **Milestone 6 Phase 1** | Shadow-Mode Live Validation (`50,868` AC-unlocked physical frames, `8/8` gates PASS) | **CLOSED (`ACCEPTED`)** | [M6 Phase 1 Acceptance](docs/MILESTONE_6_PHASE_1_ACCEPTANCE.md) |
| **Milestone 6 Phase 2** | Opt-In Gated Canary Arbitration (`--intent-mode learned_canary`), Paired 39-Trial A/B & Live Dwell Closure | **CLOSED (`ACCEPTED WITH WAIVER`)** | [M6 Phase 2 Acceptance](docs/MILESTONE_6_PHASE_2_ACCEPTANCE.md) |
| **Milestone 7** | Production PySide6 Desktop App, Settings/Canary UX, Report Export & Standalone Windows Packaging | **CLOSED (`ACCEPTED`)** | [M7 Acceptance](docs/MILESTONE_7_ACCEPTANCE.md) |
| **Milestone 8** | 6-Configuration Ablation Ladder, Non-Parametric Stats & Counterbalanced Multi-Participant Protocol Pack | **CLOSED (`ACCEPTED`)** | [M8 Acceptance](docs/MILESTONE_8_ACCEPTANCE.md) |
| **Milestone 9** | CI Pipeline (`ruff`/`mypy`), User Setup Guide, Demo Script, `v1.1` Roadmap & `v1.0.0-rc1` Windows Release Packaging | **CLOSED (`ACCEPTED — v1.0.0-rc1`)** | [M9 Acceptance](docs/MILESTONE_9_ACCEPTANCE.md) |

---

## Documentation Index

- **Release Notes (`v1.0.0-rc2`) & Changelog:** [`docs/RELEASE_NOTES_v1.0.0-rc2.md`](docs/RELEASE_NOTES_v1.0.0-rc2.md) · [`docs/RELEASE_NOTES_v1.0.0-rc1.md`](docs/RELEASE_NOTES_v1.0.0-rc1.md) · [`CHANGELOG.md`](CHANGELOG.md)
- **Setup, Controls, Exposure Tuning & Troubleshooting:** [`docs/USER_GUIDE.md`](docs/USER_GUIDE.md)
- **90–120 s Video Demonstration Storyboard:** [`docs/DEMO_SCRIPT.md`](docs/DEMO_SCRIPT.md)
- **v1.1 Stretch Roadmap (Presentation Mode & Study Execution):** [`docs/ROADMAP_V1_1.md`](docs/ROADMAP_V1_1.md)
- **System Architecture & Threading Model:** [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md)
- **Nine-Week Development Roadmap (`M1`–`M9` CLOSED):** [`docs/DEVELOPMENT_PLAN.md`](docs/DEVELOPMENT_PLAN.md)
- **Multi-Participant Study Protocol (`P01`–`P08`, Zero PII):** [`docs/MILESTONE_8_STUDY_PROTOCOL.md`](docs/MILESTONE_8_STUDY_PROTOCOL.md)
- **Formal Acceptance Reports:** [M6 Phase 1](docs/MILESTONE_6_PHASE_1_ACCEPTANCE.md) · [M6 Phase 2](docs/MILESTONE_6_PHASE_2_ACCEPTANCE.md) · [M7](docs/MILESTONE_7_ACCEPTANCE.md) · [M8](docs/MILESTONE_8_ACCEPTANCE.md) · [M9](docs/MILESTONE_9_ACCEPTANCE.md)
- **Archived Intermediate Milestone Diagnostics:** [`docs/archive/`](docs/archive/)
