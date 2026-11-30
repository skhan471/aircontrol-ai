# AirControl AI — Milestone 9: Release Engineering, CI Quality Gates & `v1.0.0-rc1` Acceptance Report

**Project:** AirControl AI — Touchless Air-Mouse for Windows  
**Milestone:** 9 (Static Analysis, GitHub Actions CI, Operational Documentation, Demo Storyboard, `v1.1` Roadmap & `v1.0.0-rc1` Release Candidate Packaging)  
**Date:** 2026-11-30  
**Release Tag / PEP 440 Version:** `v1.0.0-rc1` / `1.0.0rc1`  
**Author:** Antigravity Autonomous Pair Programmer  
**Formal Closure Verdict:** **`ACCEPTED — v1.0.0-rc1 RELEASE CANDIDATE READY`** *(All 9 Milestones M1–M9 CLOSED; 3/3 Milestone 9 Steps Complete: Step 9.1 `ruff` `416->0` & `mypy` `79->0` + GitHub Actions CI; Step 9.2 `USER_GUIDE.md`, `DEMO_SCRIPT.md` & `README.md` [`0` broken links, `0` unknown CLI flags]; Step 9.3 `1.0.0rc1` Windows PyInstaller `6.22.3` bundle + reproducible `.zip` + SHA-256 manifest + `3/3` isolated `.exe` smoke checks PASS; `419/419` headless `pytest` green; `2/2` Frozen M3 Baselines `100.0%` `--strict` PASS; Zero Safety or Default Regressions)*

> [!IMPORTANT]
> **Formal Milestone 9 & Nine-Week Roadmap Closure:**  
> Milestone 9 and the complete 9-week AirControl AI roadmap (Milestones 1–9) are formally **CLOSED**:
> - **Frozen Safety & Default Invariants Preserved:** `AppConfig().intent.enabled == False`, `config.intent.mode == "rule"`, `config.intent.shadow_mode == False`, `control_state` always boots `ControlState.DISABLED`, and system-wide Win32 Global Emergency Stop remains `Ctrl+Alt+Shift+Q` (local `Esc`).
> - **Frozen Candidate 3 Weights Bit-Identical:** [`models/learned_intent_candidate3.json`](../models/learned_intent_candidate3.json) (`2,193` bytes, SHA-256 `90eff236320be5f5ae0caebdcb5bbec8e7b9d963c33a77db744e16f3ea4f7a60`) matches identically in both repository tracking and the standalone PyInstaller `v1.0.0-rc1` bundle.
> - **Release Binary Hygiene Verified:** `build/`, `dist/`, `dist/AirControlAI/AirControlAI.exe`, and `dist/AirControlAI-v1.0.0-rc1-win64.zip` are verified git-ignored in [`.gitignore`](../.gitignore).

---

## 1. Milestone 9 Deliverables Summary

### Step 9.1 — Static Analysis (`ruff` + `mypy`) Cleanup & GitHub Actions CI
- **Tooling & Configuration ([`pyproject.toml`](../pyproject.toml), [`.gitignore`](../.gitignore)):** Pinned `ruff==0.17.6` and `mypy==2.4.1` in dev dependencies; configured `[tool.ruff]`, `[tool.ruff.lint]`, and strict `[tool.mypy]` (with `ignore_missing_imports = true` restricted exclusively to untyped third-party libraries `cv2.*`, `mediapipe.*`, `pynput.*`, `sklearn.*`, `PyInstaller.*`).
- **Surgical Cleanup:** Reduced `ruff check aircontrol tests scripts` from **`416 -> 0`** errors and `mypy aircontrol` from **`79 -> 0`** errors across all `50` source files without altering any numerical constants, filter equations, or state-machine behavior.
- **GitHub Actions CI ([`.github/workflows/ci.yml`](../.github/workflows/ci.yml)) & Clean-Checkout Guards:** Automated `windows-latest` CI workflow executing `ruff`, `mypy`, frozen Candidate 3 + safe-default verification, and headless `pytest -q` (`QT_QPA_PLATFORM=offscreen`, `AIRCONTROL_MOCK_BACKEND=1`). Guarded `8` test files referencing git-ignored local `.jsonl` / `.task` artifacts with `pytest.mark.skipif(...)` so local runs still execute `100%` (`419/419`) while clean CI runners pass reliably.

### Step 9.2 — User Guide, Demo Storyboard & Quick-Start Polish
- **[`docs/USER_GUIDE.md`](USER_GUIDE.md):** Complete Windows 10/11 setup, 60-second safety quick-start (`DISABLED` boot, `Ctrl+Alt+Shift+Q` Global E-Stop, `Esc`, `150 ms` / `300 ms` tracking-loss suspension), DirectShow indoor auto-exposure (`~15 FPS`) troubleshooting & manual EV locking (`Ctrl+,` / `--exposure`), `--require-ac-perf` WMI preflight & Dell `804 MHz` guidance, 9-point calibration, opt-in `learned_canary`, settings precedence, `Ctrl+E` report exporter, M8 CLI reference, and troubleshooting table.
- **[`docs/DEMO_SCRIPT.md`](DEMO_SCRIPT.md):** Ready-to-record 5-scene (`90–120 s`) video showcase storyboard with verified commands and M6.2/M8 metric overlays.
- **[`README.md`](../README.md):** Polished GitHub landing page with CI badge, 3-command Quick Start, verified live vs. offline benchmark table, architecture summary, and complete documentation index (`38/38` links and `76/76` CLI flags verified against actual `--help` outputs).

### Step 9.3 — `v1.0.0-rc1` Release Packaging, Checksum Manifest & `v1.1` Roadmap
- **Versioning & Changelog:** Bumped PEP 440 version to `1.0.0rc1` in [`pyproject.toml`](../pyproject.toml) and [`aircontrol/__init__.py`](../aircontrol/__init__.py); authored Keep-a-Changelog [`CHANGELOG.md`](../CHANGELOG.md) covering M1–M9.
- **`v1.1` Roadmap ([`docs/ROADMAP_V1_1.md`](ROADMAP_V1_1.md)):** Defined opt-in Presentation Mode (swipe gestures with refractory cooldown + virtual spotlight overlay isolated from frozen pipelines), external 5–8 participant cohort execution (`scripts/run_m8_cohort.py`), Phase 3 learned-intent promotion criteria, and signed installer / cross-platform `ActionBackend` evolution.
- **Standalone Windows `v1.0.0-rc1` Build & Manifest:** Rebuilt `dist/AirControlAI/AirControlAI.exe` via PyInstaller `6.22.3` (`181.80 s`, `356.69 MB` across `256` files, `3/3` isolated `.exe` smoke checks PASS), created reproducible archive `dist/AirControlAI-v1.0.0-rc1-win64.zip` (`151,638,739 B`), and published [`docs/RELEASE_NOTES_v1.0.0-rc1.md`](RELEASE_NOTES_v1.0.0-rc1.md) + [`reports/release_v1.0.0-rc1_manifest.json`](../reports/release_v1.0.0-rc1_manifest.json).

---

## 2. Final `v1.0.0-rc1` Release Verification Scorecard

| Verification Gate | Observed Result | Verdict |
| :--- | :--- | :---: |
| **Package Version Parity** | `aircontrol.__version__ == "1.0.0rc1"` & `importlib.metadata.version("aircontrol") == "1.0.0rc1"` | **PASS** |
| **Lint (`ruff check aircontrol tests scripts`)** | `0` errors (`All checks passed!`, down from `416`) | **PASS** |
| **Static Type Check (`mypy aircontrol`)** | `0` errors (`Success: no issues found in 50 source files`, down from `79`) | **PASS** |
| **Headless Test Suite (`pytest -q`)** | **`419 passed, 6 deselected, 0 failed`** (`418` unit/integration + `1` full `logs/` M4 evaluation) | **PASS** |
| **Frozen M3 Baseline A (`--strict` replay)** | `3,612 / 3,612 (100.0%)` Gesture & Cursor match (`rc = 0`) | **PASS** |
| **Frozen M3 Baseline B (`--strict` replay)** | `4,324 / 4,324 (100.0%)` Gesture & Cursor match (`rc = 0`) | **PASS** |
| **Frozen Guardrails** | `AppConfig().intent == (False, "rule", False)`; Candidate 3 `2,193 B` SHA-256 `90eff236...a60` | **PASS** |
| **Windows PyInstaller `6.22.3` Build & Smoke (`3/3`)** | `AirControlAI.exe` (`8,167,623 B`), `AirControlAI-v1.0.0-rc1-win64.zip` (`151,638,739 B`, SHA-256 `d9d91f12...bd349c`), `--help` + Safe Boot + Opt-In Canary `_MEIPASS` smoke all PASS | **PASS** |
| **Release Docs Relative Link Audit (`6` docs)** | **`88`** relative links checked, **`0`** broken links | **PASS** |
| **`.gitignore` Release Binary Check** | `build/`, `dist/AirControlAI/AirControlAI.exe`, and `dist/AirControlAI-v1.0.0-rc1-win64.zip` matched `.gitignore:13-14` | **PASS** |

---

## 3. Complete Nine-Week Roadmap Status (`M1`–`M9`)

All nine milestones of the AirControl AI development plan are now **CLOSED**:
- **M1–M4:** Vision substrate, Win32 safety backend, deterministic replay harness (`m3_pinch_aware` frozen), adaptive One Euro + pinch-lock + 9-point reachability calibration (`m4_calibrated`) — **CLOSED**.
- **M5:** Offline learned intent training & frozen NumPy-only Candidate 3 (`models/learned_intent_candidate3.json`) — **CLOSED (FROZEN)**.
- **M6 Phase 1 & Phase 2:** `50,868`-frame shadow validation (`8/8` PASS) + opt-in `learned_canary` paired 39-trial A/B (`+11.76%` completion, `+0.2897 bits/s` throughput, `0` missed clicks, `26` live dwell clicks, `0` OS stuck buttons) — **CLOSED**.
- **M7:** Production PySide6 Settings/HUD UX, one-click offline report exporter, and standalone Windows PyInstaller packaging — **CLOSED**.
- **M8:** Deterministic 6-configuration ablation ladder (`-90.6%` click offset `C1 -> C6`, `p_Holm < 0.0001`), pure-NumPy Wilcoxon/Holm/bootstrap statistics, and counterbalanced zero-PII multi-participant cohort engine — **CLOSED**.
- **M9:** `ruff` + `mypy` + GitHub Actions CI, operational docs & demo storyboard, `v1.1` roadmap, and `v1.0.0-rc1` release candidate package — **CLOSED (`ACCEPTED — v1.0.0-rc1 RELEASE CANDIDATE READY`)**.
