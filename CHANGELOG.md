# Changelog

All notable changes to **AirControl AI** are documented in this file.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and release tags follow Semantic Versioning with PEP 440 package identifiers (`1.0.0rc1` <-> `v1.0.0-rc1`).

---

## [1.0.0-rc2] - 2026-12-16

### Reliability Hardening, Win32 Input Diagnostics & Windows RC2 Packaging
- **Fail-Closed Hand Detector Guard (`aircontrol/vision/detector.py`, `aircontrol/ui/main_window.py`, `aircontrol/ui/dashboard.py`):** Suppressed synthetic landmark emission on physical cameras when MediaPipe or `models/hand_landmarker.task` is unavailable, blocked `ARM DESKTOP CONTROL` fail-closed, and surfaced a red HUD detector warning banner.
- **Win32 `SendInput` Hardening & UIPI Warning (`aircontrol/control/windows.py`, `aircontrol/ui/dashboard.py`):** Added 64-bit safe `ctypes` signatures, `SendInput` return-code / `ctypes.get_last_error()` checks, `SetCursorPos` cursor-move fallback, and rate-limited UIPI (`ERROR_ACCESS_DENIED`) diagnostic warnings.
- **Interactive `m4_calibrated` Default & Deep-Contact Pinch Fix (`aircontrol/gestures/pinch.py`, `aircontrol/main.py`, `aircontrol/core/settings_store.py`, `aircontrol/ui/settings_dialog.py`):** Promoted `m4_calibrated` as the interactive CLI/`UserSettings` default while preserving frozen `AppConfig().intent == (False, "rule", False)` and `m3_pinch_aware`, and added single-frame deep-contact 3D Z-clamp support for 15 FPS taps while rejecting soft 2D noise.
- **Packaging, Licensing & CI:** Added MIT [`LICENSE`](LICENSE), README hero showcase, clean-checkout CI fixes, and rebuilt `dist/AirControlAI-v1.0.0-rc2-win64.zip` (`151,652,856` B, [`reports/release_v1.0.0-rc2_manifest.json`](reports/release_v1.0.0-rc2_manifest.json), `3/3` isolated `.exe` smoke checks PASS).

---

## [1.0.0-rc1] - 2026-11-30

First release candidate closing the complete 9-week AirControl AI engineering and research roadmap (Milestones 1–9).

### Milestone 9 — Release Engineering, CI Quality Gates & Documentation
- **Static Analysis & CI Automation:** Configured `[tool.ruff]` (`ruff 0.17.6`) and `[tool.mypy]` (`mypy 2.4.1`) in [`pyproject.toml`](pyproject.toml), driving `ruff check aircontrol tests scripts` from `416 -> 0` errors and `mypy aircontrol` from `79 -> 0` errors across all `50` source files. Added [`.github/workflows/ci.yml`](.github/workflows/ci.yml) targeting `windows-latest` with clean-checkout test guards for git-ignored local recordings.
- **Operational Documentation & Showcase:** Published [`docs/USER_GUIDE.md`](docs/USER_GUIDE.md), [`docs/DEMO_SCRIPT.md`](docs/DEMO_SCRIPT.md), [`docs/ROADMAP_V1_1.md`](docs/ROADMAP_V1_1.md), [`docs/RELEASE_NOTES_v1.0.0-rc1.md`](docs/RELEASE_NOTES_v1.0.0-rc1.md), and refreshed root [`README.md`](README.md) with verified links and CLI flags.
- **Release Packaging:** Rebuilt standalone Windows PyInstaller `--onedir` package (`dist/AirControlAI/AirControlAI.exe`), created distributable archive `dist/AirControlAI-v1.0.0-rc1-win64.zip`, and generated immutable SHA-256 release manifest [`reports/release_v1.0.0-rc1_manifest.json`](reports/release_v1.0.0-rc1_manifest.json).

### Milestone 8 — 6-Configuration Ablation & Multi-Participant Statistical Evaluation
- **Deterministic Ablation & Non-Parametric Statistics:** Implemented pure-NumPy statistical engine ([`aircontrol/evaluation/statistics_m8.py`](aircontrol/evaluation/statistics_m8.py)) with paired Wilcoxon signed-rank tests (exact DP for untied `n <= 20`, tie-corrected normal approx otherwise), Holm-Bonferroni correction, seeded `10,000`-resample bootstrap 95% CIs, rank-biserial `r`, and Cliff's delta `δ`.
- **6-Configuration Ladder (`C1`–`C6`) & 5-Format Exporters:** Built [`aircontrol/evaluation/ablation_m8.py`](aircontrol/evaluation/ablation_m8.py) and [`scripts/run_m8_ablation.py`](scripts/run_m8_ablation.py) exporting JSON, tidy CSVs, Markdown, IEEE `booktabs` LaTeX, and offline HTML (`@media print`). Verified `-90.6%` pinch-onset click offset reduction (`105.18 px -> 9.85 px`, `p_Holm < 0.0001`, `r_rb = -0.986`) across `4` physical benchmark sessions (`22,522` frames, `155` paired units).
- **Counterbalanced Zero-PII Study Protocol & Cohort Engine:** Built [`aircontrol/evaluation/study_protocol_m8.py`](aircontrol/evaluation/study_protocol_m8.py), [`aircontrol/evaluation/cohort_m8.py`](aircontrol/evaluation/cohort_m8.py), [`scripts/run_m8_cohort.py`](scripts/run_m8_cohort.py), and [`docs/MILESTONE_8_STUDY_PROTOCOL.md`](docs/MILESTONE_8_STUDY_PROTOCOL.md) with exact `N=6` Graeco-Latin counterbalancing, zero-PII Pydantic enforcement, participant-level primary statistics, and Lighting/Speed stratification. See [`docs/MILESTONE_8_ACCEPTANCE.md`](docs/MILESTONE_8_ACCEPTANCE.md).

### Milestone 7 — Production PySide6 Desktop Application & Standalone Windows Packaging
- **Settings Persistence & Safe Precedence:** Added Pydantic-validated `%APPDATA%\AirControlAI\settings.json` store ([`aircontrol/core/settings_store.py`](aircontrol/core/settings_store.py)), Settings Modal (`Ctrl+,`, [`aircontrol/ui/settings_dialog.py`](aircontrol/ui/settings_dialog.py)) with manual DirectShow exposure override (`-13..0 EV`), and `--ignore-user-settings` isolation.
- **Telemetry & Canary HUD:** Upgraded [`aircontrol/ui/dashboard.py`](aircontrol/ui/dashboard.py) with separate Capture FPS / Processed FPS / Infer Capacity cards, DirectShow Auto-Exposure Warning Badge (`Capture FPS < 25`), Calibration Health badge, Canary Arbiter panel, and Pause/Resume controls.
- **One-Click Report Exporter & Frozen Packaging:** Built [`aircontrol/evaluation/report_export.py`](aircontrol/evaluation/report_export.py) + `Ctrl+E` UI dialog ([`aircontrol/ui/report_export_dialog.py`](aircontrol/ui/report_export_dialog.py)), frozen-aware [`aircontrol/core/resources.py`](aircontrol/core/resources.py), [`packaging/aircontrol.spec`](packaging/aircontrol.spec), and [`scripts/build_windows_package.py`](scripts/build_windows_package.py). See [`docs/MILESTONE_7_ACCEPTANCE.md`](docs/MILESTONE_7_ACCEPTANCE.md).

### Milestone 6 — Live Shadow Mode (Phase 1) & Opt-In Gated Canary Arbitration (Phase 2)
- **Phase 1 Shadow Validation:** Verified `50,868` AC-unlocked physical frames (`8/8` gates PASS, `0%` dispatch authority, `0` crashes/errors). See [`docs/MILESTONE_6_PHASE_1_ACCEPTANCE.md`](docs/MILESTONE_6_PHASE_1_ACCEPTANCE.md).
- **Phase 2 Opt-In Gated Canary (`--intent-mode learned_canary`):** Implemented [`aircontrol/intent/arbiter.py`](aircontrol/intent/arbiter.py) (Safety-Veto + Active-Closing + `PRESERVE_DRAG` + open-hand stationary saturation guard + fail-closed fallback) and opt-in Windows WMI AC/CPU preflight (`--require-ac-perf`, [`aircontrol/core/power_guard.py`](aircontrol/core/power_guard.py)).
- **Paired 39-Trial Live A/B Results (`seed=42`):** `+11.76%` target completion (`82.35% -> 94.12%`), `+0.2897 bits/s` Fitts' throughput, `0` missed clicks (`3 -> 0`), `-66.7%` non-click false activations (`9 -> 3`), `0.0056 ms` mean classifier inference, `26` live dwell clicks with `0` spurious aborts, and `0` OS stuck buttons (`38 == 38`). See [`docs/MILESTONE_6_PHASE_2_ACCEPTANCE.md`](docs/MILESTONE_6_PHASE_2_ACCEPTANCE.md).

### Milestone 5 — Offline Learned Intent Engine (Frozen Candidate 3)
- Trained, audited, and froze NumPy-only kinematic logistic intent classifier [`models/learned_intent_candidate3.json`](models/learned_intent_candidate3.json) (`2,193` bytes, SHA-256 `90eff236320be5f5ae0caebdcb5bbec8e7b9d963c33a77db744e16f3ea4f7a60`) with strict session-isolated splits and zero runtime `scikit-learn` dependency. See [`docs/MILESTONE_5_OFFLINE_ACCEPTANCE_REPORT.md`](docs/MILESTONE_5_OFFLINE_ACCEPTANCE_REPORT.md).

### Milestones 1–4 — Vision Substrate, OS Safety Backend, Replay Harness & Adaptive Stabilization
- **M1–M2:** Threaded DirectShow capture (`VideoCaptureThread`), `DropOldestQueue`, MediaPipe 21-landmark detector, Win32 `ActionBackend` & `MockActionBackend`, Safe Startup (`DISABLED`), system-wide Global Emergency Stop (`Ctrl+Alt+Shift+Q`), and auto-suspension (`150 ms` grace / `300 ms` open-hand reacquisition).
- **M3 (Frozen Baseline):** Schema 3.0 landmark-only `.jsonl` recorder, deterministic `--strict` replay harness (`100.0%` parity on frozen M3 Baselines `A` [`3,612/3,612`] and `B` [`4,324/4,324`]), Fitts' Law `InteractionTaskRunner`, and `m3_pinch_aware` baseline.
- **M4:** Adaptive One Euro filter, Index MCP cursor anchor, `0.20 s` pinch-onset target latch, fine-movement precision gain, dwell/scroll FSM, and interactive 9-point full-screen reachability calibration (`m4_calibrated`). See [`docs/MILESTONE_4_4_ACCEPTANCE_REPORT.md`](docs/MILESTONE_4_4_ACCEPTANCE_REPORT.md).
