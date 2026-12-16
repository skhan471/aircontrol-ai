# AirControl AI — Release Notes (`v1.0.0-rc2`)

**Release Tag:** `v1.0.0-rc2` (PEP 440 Package Version: `1.0.0rc2`)  
**Release Date:** 2026-12-16  
**Target Platform:** Windows 10 / 11 (x64)  
**Machine-Readable Checksum Manifest:** [`reports/release_v1.0.0-rc2_manifest.json`](../reports/release_v1.0.0-rc2_manifest.json)

---

## 1. What Changed Since `v1.0.0-rc1`

`v1.0.0-rc2` incorporates the post-RC1 reliability, Win32 OS input safety, and pinch-click responsiveness fixes from [`e17f209`](https://github.com/skhan471/aircontrol-ai/commit/e17f2098d52cd77b810d65e59e461b5e19072e3e) alongside clean-checkout CI hardening, MIT licensing, and documentation updates:

- **Fail-Closed Hand Detector Guard ([`detector.py`](../aircontrol/vision/detector.py), [`main_window.py`](../aircontrol/ui/main_window.py), [`dashboard.py`](../aircontrol/ui/dashboard.py)):** When running on a physical camera without MediaPipe or `models/hand_landmarker.task`, `HandLandmarkDetector` sets `allow_synthetic_output=False`, emits `0` hands instead of synthetic orbiting landmarks, refuses to arm live OS control (`ARM DESKTOP CONTROL` blocked fail-closed), and surfaces a prominent red HUD alert.
- **Win32 `SendInput` Hardening & UIPI Diagnostics ([`windows.py`](../aircontrol/control/windows.py), [`dashboard.py`](../aircontrol/ui/dashboard.py)):** Attaches 64-bit safe `ctypes` signatures (`argtypes`/`restype`), checks `SendInput` return values and `ctypes.get_last_error()`, falls back to `SetCursorPos` for cursor movement when `SendInput` fails, and surfaces actionable UIPI (`ERROR_ACCESS_DENIED` / elevated foreground window) warning banners in the dashboard and status bar.
- **`m4_calibrated` Interactive Default & Deep-Contact Pinch-Click Fix ([`pinch.py`](../aircontrol/gestures/pinch.py), [`main.py`](../aircontrol/main.py), [`settings_store.py`](../aircontrol/core/settings_store.py), [`settings_dialog.py`](../aircontrol/ui/settings_dialog.py)):** Sets `m4_calibrated` as the default interactive CLI/`UserSettings` preset (while keeping `AppConfig().intent == (False, "rule", False)` and frozen `m3_pinch_aware` strictly unchanged) and adds single-frame deep-contact Z-depth clamping (`d2d <= 0.65 * press_threshold` and `dxy_3d <= 0.12`) so fast 15 FPS fingertip taps register cleanly while rejecting soft 2D noise spikes.
- **Standalone Windows Bundle & Packaging Smoke (`3/3` PASS):** Rebuilt via PyInstaller `6.22.3` ([`scripts/build_windows_package.py`](../scripts/build_windows_package.py)), bundling `models/hand_landmarker.task` (`7,819,105` B) and verified frozen Candidate 3 (`models/learned_intent_candidate3.json`, `2,193` B) with `3/3` isolated headless `.exe` smoke tests passing.

---

## 2. Release Artifact Checksums (SHA-256)

Full manifest saved at [`reports/release_v1.0.0-rc2_manifest.json`](../reports/release_v1.0.0-rc2_manifest.json). Binary release outputs (`dist/`, `build/`) are git-ignored and attached directly to this GitHub Release.

| Artifact | Path | Bytes | SHA-256 Digest |
| :--- | :--- | :---: | :--- |
| **Distributable Win64 Zip** | `dist/AirControlAI-v1.0.0-rc2-win64.zip` *(git-ignored)* | `151,652,856` | `44e578092e3289c3ac526165065044b620c7a6212746d3105c4526a6feb50dd7` |
| **Standalone Windows `.exe`** | `dist/AirControlAI/AirControlAI.exe` *(git-ignored)* | `8,174,286` | `42f52e992bed98014a6c66b60c2e61cb8a76cc04445d9a0d60724ea2780efcca` |
| **Bundled Candidate 3 Weights** | `dist/AirControlAI/_internal/models/learned_intent_candidate3.json` | `2,193` | `90eff236320be5f5ae0caebdcb5bbec8e7b9d963c33a77db744e16f3ea4f7a60` |
| **Bundled Hand Landmarker** | `dist/AirControlAI/_internal/models/hand_landmarker.task` | `7,819,105` | `fbc2a30080c3c557093b5ddfc334698132eb341044ccee322ccf8bcf3607cde1` |
| **Tracked Candidate 3 Weights** | [`models/learned_intent_candidate3.json`](../models/learned_intent_candidate3.json) | `2,193` | `90eff236320be5f5ae0caebdcb5bbec8e7b9d963c33a77db744e16f3ea4f7a60` |
| **Reference 9/9 Calibration** | [`configs/reachability_calibration_run3.json`](../configs/reachability_calibration_run3.json) | `5,494` | `0256e1e0ff2ebecc92be37658897f704950ba08b3eb5c69af13fc1a74997b8ed` |

### Verifying the Downloaded Zip on Windows PowerShell

```powershell
Get-FileHash .\AirControlAI-v1.0.0-rc2-win64.zip -Algorithm SHA256
# Expected: 44E578092E3289C3AC526165065044B620C7A6212746D3105C4526A6FEB50DD7
Expand-Archive .\AirControlAI-v1.0.0-rc2-win64.zip -DestinationPath .\AirControlAI-rc2
.\AirControlAI-rc2\AirControlAI\AirControlAI.exe
```

---

## 3. Related Documentation

- Previous Release Notes (`v1.0.0-rc1`): [`RELEASE_NOTES_v1.0.0-rc1.md`](RELEASE_NOTES_v1.0.0-rc1.md)
- Full Changelog: [`CHANGELOG.md`](../CHANGELOG.md)
- User Setup & Operations Guide: [`USER_GUIDE.md`](USER_GUIDE.md)
- Video Demonstration Storyboard: [`DEMO_SCRIPT.md`](DEMO_SCRIPT.md)
