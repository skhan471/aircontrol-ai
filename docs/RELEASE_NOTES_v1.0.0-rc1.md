# AirControl AI — Release Notes (`v1.0.0-rc1`)

**Release Tag:** `v1.0.0-rc1` (PEP 440 Package Version: `1.0.0rc1`)  
**Release Date:** 2026-11-30  
**Target Platform:** Windows 10 / 11 (x64)  
**Machine-Readable Checksum Manifest:** [`reports/release_v1.0.0-rc1_manifest.json`](../reports/release_v1.0.0-rc1_manifest.json)

---

## 1. Highlights

`v1.0.0-rc1` is the first release candidate completing the full 9-week AirControl AI engineering, safety, UX, and statistical evaluation roadmap (Milestones 1–9):

- **Fail-Safe Touchless Desktop Control:** Boots strictly in `ControlState.DISABLED` safe preview regardless of saved preferences; includes system-wide Win32 Global Emergency Stop (**`Ctrl+Alt+Shift+Q`**), local `Esc` E-Stop, and automatic `150 ms` tracking-loss suspension (`release_all()`) with `300 ms` open-hand reacquisition.
- **Adaptive Stabilization & Calibration (`m4_calibrated`):** Combines Index MCP cursor anchoring, adaptive One Euro filtering, `0.20 s` pinch-onset target latching, fine-movement precision gain, and 9-point full-screen reachability calibration. Across 4 verified physical sessions (`22,522` frames, `155` paired units, offline open-loop ablation), `C1 -> C6` reduces pinch-onset click offset by **`-90.6%`** (`105.18 px -> 9.85 px`, `p_Holm < 0.0001`, `r_rb = -0.986`) and jitter energy by **`-59.7%`** (`p_Holm < 0.0001`).
- **Opt-In Gated Learned Intent Canary (`--intent-mode learned_canary`):** Strictly opt-in (frozen safe defaults remain `enabled=False`, `mode="rule"`, `shadow_mode=False`). Powered by frozen NumPy-only Candidate 3 (`0.0056 ms` mean inference), paired 39-trial live A/B testing (`seed=42`) demonstrated **`+11.76%`** target completion (`82.35% -> 94.12%`), **`+0.2897 bits/s`** Fitts' throughput, **`0`** missed clicks (`3 -> 0`), **`-66.7%`** non-click false activations (`9 -> 3`), **`26`** live dwell clicks (`0` spurious aborts), and **`0`** stuck OS buttons (`38 == 38`).
- **Production PySide6 Desktop UX & Offline Reporting:** Settings persistence (`%APPDATA%\AirControlAI\settings.json`), Settings Modal (`Ctrl+,`) with manual DirectShow exposure locking (`-13..0 EV`), Capture vs. Processed FPS HUD with Auto-Exposure warning badge, `--require-ac-perf` Windows WMI preflight, and one-click Single-Session / Paired A/B report exporter (`Ctrl+E` -> Markdown & self-contained offline `@media print` HTML).
- **Standalone Windows Bundle & CI Quality Gates:** Packaged via PyInstaller `6.22.3` (`dist/AirControlAI-v1.0.0-rc1-win64.zip`, `3/3` isolated `.exe` smoke tests PASS) with automated `ruff` (`0` errors), `mypy` (`0` errors across `50` files), and GitHub Actions CI ([`.github/workflows/ci.yml`](../.github/workflows/ci.yml)).

---

## 2. Release Artifact Checksums (SHA-256)

Full manifest saved at [`reports/release_v1.0.0-rc1_manifest.json`](../reports/release_v1.0.0-rc1_manifest.json). Binary release outputs (`dist/`, `build/`) are git-ignored and attached out-of-band to GitHub Releases.

| Artifact | Path | Bytes | SHA-256 Digest |
| :--- | :--- | :---: | :--- |
| **Distributable Win64 Zip** | `dist/AirControlAI-v1.0.0-rc1-win64.zip` *(git-ignored)* | `151,638,739` | `d9d91f12ecf2d79483275efc21c07437f35ec11cfbcb679460ae644241bd349c` |
| **Standalone Windows `.exe`** | `dist/AirControlAI/AirControlAI.exe` *(git-ignored)* | `8,167,623` | `8fed438a9df28c5720c9c9cfdc0d20e71cee67b94f5da679fd474e7e30fb0558` |
| **Bundled Candidate 3 Weights** | `dist/AirControlAI/_internal/models/learned_intent_candidate3.json` | `2,193` | `90eff236320be5f5ae0caebdcb5bbec8e7b9d963c33a77db744e16f3ea4f7a60` |
| **Bundled Hand Landmarker** | `dist/AirControlAI/_internal/models/hand_landmarker.task` | `7,819,105` | `fbc2a30080c3c557093b5ddfc334698132eb341044ccee322ccf8bcf3607cde1` |
| **Tracked Candidate 3 Weights** | [`models/learned_intent_candidate3.json`](../models/learned_intent_candidate3.json) | `2,193` | `90eff236320be5f5ae0caebdcb5bbec8e7b9d963c33a77db744e16f3ea4f7a60` |
| **Reference 9/9 Calibration** | [`configs/reachability_calibration_run3.json`](../configs/reachability_calibration_run3.json) | `5,494` | `0256e1e0ff2ebecc92be37658897f704950ba08b3eb5c69af13fc1a74997b8ed` |
| **M6 Phase 2 Acceptance Report** | [`docs/MILESTONE_6_PHASE_2_ACCEPTANCE.md`](MILESTONE_6_PHASE_2_ACCEPTANCE.md) | `28,170` | `bd3a1ae8f5334b18a96f6b958eca9e4a1f5b064767c6c4e26221b116d3354f7c` |
| **M7 Acceptance Report** | [`docs/MILESTONE_7_ACCEPTANCE.md`](MILESTONE_7_ACCEPTANCE.md) | `10,059` | `ba8a4d12b435f95f2f41376b15ea03028cf8784cc49c55b2649c2fc3c3482040` |
| **M8 Acceptance Report** | [`docs/MILESTONE_8_ACCEPTANCE.md`](MILESTONE_8_ACCEPTANCE.md) | `13,695` | `52773d2f083fd48aa116f31c88079dc64eb7615cb23fe261a6b64571431fe2` |

### Verifying the Downloaded Zip on Windows PowerShell

```powershell
Get-FileHash .\AirControlAI-v1.0.0-rc1-win64.zip -Algorithm SHA256
# Expected: D9D91F12ECF2D79483275EFC21C07437F35EC11CFBCB679460AE644241BD349C
Expand-Archive .\AirControlAI-v1.0.0-rc1-win64.zip -DestinationPath .\AirControlAI-rc1
.\AirControlAI-rc1\AirControlAI\AirControlAI.exe
```

---

## 3. Known Environmental Notes & `v1.1` Preview

- **Indoor DirectShow Auto-Exposure:** Default auto-exposure (`exposure=None`) can step indoor webcams from `30 FPS` down to `~15.6 FPS`. Lock Manual DirectShow Exposure (`-6` to `-3 EV`) via Settings (`Ctrl+,`) or `--exposure -5` to maintain `>= 25–30 FPS` (see [`USER_GUIDE.md`](USER_GUIDE.md)).
- **Unsigned Executable Notice:** `v1.0.0-rc1` is an unsigned academic/engineering release candidate; Windows SmartScreen may display an unknown-publisher prompt on first launch. Authenticode signing and an Inno Setup / MSIX installer are scheduled for `v1.1`.
- **Planned for `v1.1`:** Opt-in Presentation Mode (slide swipe gestures + virtual spotlight overlay), external multi-participant human study execution (`5–8` participants via [`MILESTONE_8_STUDY_PROTOCOL.md`](MILESTONE_8_STUDY_PROTOCOL.md)), and cross-platform `ActionBackend` adapters — see [`ROADMAP_V1_1.md`](ROADMAP_V1_1.md).

---

## 4. Related Documentation

- Full Changelog: [`CHANGELOG.md`](../CHANGELOG.md)
- User Setup & Operations Guide: [`USER_GUIDE.md`](USER_GUIDE.md)
- Video Demonstration Storyboard: [`DEMO_SCRIPT.md`](DEMO_SCRIPT.md)
- v1.1 Roadmap: [`ROADMAP_V1_1.md`](ROADMAP_V1_1.md)
