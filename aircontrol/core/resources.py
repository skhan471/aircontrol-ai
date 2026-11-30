"""Frozen-aware read-only resource path resolver for AirControl AI (Milestone 7 Step 7.3).

Resolves read-only bundled assets (`models/hand_landmarker.task`,
`models/learned_intent_candidate3.json`, `configs/...`) identically in:
1. Development mode (repository root), and
2. PyInstaller frozen mode (`sys._MEIPASS` / executable directory).

Strict invariants:
- Explicit user-provided absolute paths are ALWAYS returned untouched.
- User-writable runtime outputs (`%APPDATA%\\AirControlAI\\settings.json`, `logs/`,
  exported reports) must NEVER be resolved into `sys._MEIPASS`.
"""

from __future__ import annotations

from pathlib import Path
import sys
from typing import Union

PathLike = Union[str, Path]


def is_frozen() -> bool:
    """Return True when executing inside a PyInstaller frozen bundle."""
    return bool(getattr(sys, "frozen", False))


def get_repo_root() -> Path:
    """Return repository root in development mode (parent of `aircontrol/`)."""
    return Path(__file__).resolve().parent.parent.parent


def get_resource_base_dir() -> Path:
    """Return primary read-only asset base directory (`sys._MEIPASS` when frozen, repo root in dev)."""
    if is_frozen():
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            return Path(meipass)
        return Path(sys.executable).resolve().parent
    return get_repo_root()


def resolve_resource_path(relative_path: PathLike) -> Path:
    """Resolve a read-only asset path across dev mode and PyInstaller frozen bundles.

    Resolution order:
    1. Absolute paths are returned immediately without modification.
    2. Frozen mode (`sys.frozen == True`):
       a) `sys._MEIPASS / relative_path` (if present)
       b) `<executable_dir> / relative_path` (if present, e.g. user-placed config alongside `.exe`)
       c) `Path.cwd() / relative_path` (if present)
       d) Fallback to `get_resource_base_dir() / relative_path`
    3. Development mode (`sys.frozen == False`):
       a) `Path(relative_path)` relative to current working directory (if present)
       b) `get_repo_root() / relative_path` (if present)
       c) Fallback to `get_repo_root() / relative_path`
    """
    raw = Path(relative_path)
    if raw.is_absolute():
        return raw

    if is_frozen():
        candidates = []
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            candidates.append(Path(meipass) / raw)
        exe_dir = Path(sys.executable).resolve().parent
        candidates.append(exe_dir / raw)
        candidates.append(Path.cwd() / raw)
        for cand in candidates:
            if cand.exists():
                return cand
        return get_resource_base_dir() / raw

    # Development mode: preserve CWD-relative files first, then fall back to repo root
    if raw.exists():
        return raw
    repo_candidate = get_repo_root() / raw
    if repo_candidate.exists():
        return repo_candidate
    return repo_candidate
