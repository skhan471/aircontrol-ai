# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller specification for AirControl AI standalone Windows distribution (Milestone 7 Step 7.3).

Produces a reproducible --onedir Windows bundle at:
    dist/AirControlAI/AirControlAI.exe

Bundles read-only runtime assets inside _internal/ (sys._MEIPASS):
  - models/hand_landmarker.task
  - models/learned_intent_candidate3.json (frozen SHA-256 verified at runtime)
  - MediaPipe Tasks native binaries/data, OpenCV (cv2), and PySide6 Qt plugins.

User-writable runtime state (%APPDATA%\\AirControlAI\\settings.json, logs/, reports/)
always stays strictly outside _internal/ (_MEIPASS).
"""

from pathlib import Path
from PyInstaller.utils.hooks import (
    collect_data_files,
    collect_dynamic_libs,
    collect_submodules,
)

REPO_ROOT = Path(SPECPATH).resolve().parent
ENTRY_SCRIPT = str(REPO_ROOT / "aircontrol" / "main.py")

# Explicit read-only bundled model assets
datas = [
    (str(REPO_ROOT / "models" / "hand_landmarker.task"), "models"),
    (str(REPO_ROOT / "models" / "learned_intent_candidate3.json"), "models"),
]

# Collect MediaPipe Tasks data & native dynamic libraries (hand_landmarker C++ bindings)
datas += collect_data_files("mediapipe")
binaries = []
binaries += collect_dynamic_libs("mediapipe")
binaries += collect_dynamic_libs("cv2")

hiddenimports = (
    collect_submodules("aircontrol")
    + [
        "mediapipe",
        "mediapipe.tasks",
        "mediapipe.tasks.python",
        "mediapipe.tasks.python.core",
        "mediapipe.tasks.python.vision",
        "cv2",
        "numpy",
        "pydantic",
        "PySide6.QtCore",
        "PySide6.QtGui",
        "PySide6.QtWidgets",
    ]
)

excludes = [
    "pytest",
    "_pytest",
    "mypy",
    "ruff",
    "IPython",
    "jupyter",
    "tkinter",
    "matplotlib",
]

a = Analysis(
    [ENTRY_SCRIPT],
    pathex=[str(REPO_ROOT)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excludes,
    noarchive=False,
    optimize=0,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="AirControlAI",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=True,  # Console enabled so CLI flags (--help, --preset, --intent-mode, logs) work cleanly
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="AirControlAI",
)
