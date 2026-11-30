"""Unit tests for Milestone 7 Step 7.3: Frozen-Aware Resource Resolution & Packaging Contract."""

from __future__ import annotations

import shutil
import sys

from aircontrol.core.config import AppConfig, IntentConfig
from aircontrol.core.resources import (
    get_repo_root,
    get_resource_base_dir,
    is_frozen,
    resolve_resource_path,
)
from aircontrol.core.settings_store import get_default_settings_path
from aircontrol.intent.arbiter import LearnedIntentArbiter
from aircontrol.intent.shadow import (
    ACCEPTED_CANDIDATE3_SHA256,
    DEFAULT_SHADOW_MODEL_PATH,
    ShadowIntentEngine,
    compute_file_sha256,
)

REPO_ROOT = get_repo_root()


def test_resolve_resource_path_dev_mode_from_outside_cwd(monkeypatch, tmp_path):
    assert is_frozen() is False
    assert get_resource_base_dir() == REPO_ROOT

    # Change working directory to an empty tmp_path -> dev resolver still finds repo assets!
    monkeypatch.chdir(tmp_path)
    resolved_c3 = resolve_resource_path(DEFAULT_SHADOW_MODEL_PATH)
    assert resolved_c3.is_file()
    assert compute_file_sha256(resolved_c3) == ACCEPTED_CANDIDATE3_SHA256

    resolved_hand = resolve_resource_path("models/hand_landmarker.task")
    assert resolved_hand == REPO_ROOT / "models" / "hand_landmarker.task"
    if resolved_hand.exists():
        assert resolved_hand.is_file()


def test_resolve_resource_path_preserves_explicit_absolute_paths(monkeypatch, tmp_path):
    custom_abs = tmp_path / "custom_model.json"
    custom_abs.write_text("{}", encoding="utf-8")

    # Dev mode
    assert resolve_resource_path(custom_abs) == custom_abs

    # Mocked frozen mode: explicit absolute path must NEVER be redirected to _MEIPASS
    fake_meipass = tmp_path / "meipass"
    fake_meipass.mkdir()
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "_MEIPASS", str(fake_meipass), raising=False)
    assert resolve_resource_path(custom_abs) == custom_abs


def test_resolve_resource_path_mocked_frozen_meipass_and_exe_fallback(monkeypatch, tmp_path):
    fake_meipass = tmp_path / "dist_app" / "_internal"
    fake_exe_dir = tmp_path / "dist_app"
    fake_cwd = tmp_path / "isolated_cwd"
    (fake_meipass / "models").mkdir(parents=True)
    (fake_exe_dir / "configs").mkdir(parents=True)
    fake_cwd.mkdir()

    # Stage bundled Candidate 3 inside mocked _MEIPASS and a user config next to .exe
    src_c3 = REPO_ROOT / DEFAULT_SHADOW_MODEL_PATH
    dst_c3 = fake_meipass / "models" / "learned_intent_candidate3.json"
    shutil.copy2(src_c3, dst_c3)

    exe_cal = fake_exe_dir / "configs" / "custom_cal.json"
    exe_cal.write_text('{"scale_x": 1.0}', encoding="utf-8")

    monkeypatch.chdir(fake_cwd)
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "_MEIPASS", str(fake_meipass), raising=False)
    monkeypatch.setattr(sys, "executable", str(fake_exe_dir / "AirControlAI.exe"))

    assert is_frozen() is True
    assert get_resource_base_dir() == fake_meipass

    # 1. Bundled asset resolves directly inside _MEIPASS
    resolved_model = resolve_resource_path("models/learned_intent_candidate3.json")
    assert resolved_model == dst_c3
    assert compute_file_sha256(resolved_model) == ACCEPTED_CANDIDATE3_SHA256

    # 2. Sibling config placed beside executable resolves cleanly when not inside _MEIPASS
    resolved_cal = resolve_resource_path("configs/custom_cal.json")
    assert resolved_cal == exe_cal

    # 3. LearnedIntentArbiter & ShadowIntentEngine load verified Candidate 3 from _MEIPASS
    arbiter = LearnedIntentArbiter(config=IntentConfig(mode="learned_canary"))
    assert arbiter.is_active is True
    assert arbiter.model_path == dst_c3
    assert arbiter.observed_sha256 == ACCEPTED_CANDIDATE3_SHA256

    shadow = ShadowIntentEngine()
    assert shadow.is_active is True
    assert shadow.model_path == dst_c3
    assert shadow.observed_sha256 == ACCEPTED_CANDIDATE3_SHA256

    # 4. User-writable settings path MUST remain strictly outside _MEIPASS
    settings_path = get_default_settings_path()
    assert not str(settings_path.resolve()).startswith(str(fake_meipass.resolve()))


def test_packaging_spec_gitignore_and_frozen_guardrails():
    spec_path = REPO_ROOT / "packaging" / "aircontrol.spec"
    assert spec_path.is_file(), "packaging/aircontrol.spec must exist"
    spec_text = spec_path.read_text(encoding="utf-8")
    assert "hand_landmarker.task" in spec_text
    assert "learned_intent_candidate3.json" in spec_text
    assert "AirControlAI" in spec_text

    gitignore_text = (REPO_ROOT / ".gitignore").read_text(encoding="utf-8")
    assert "build/" in gitignore_text
    assert "dist/" in gitignore_text

    # Frozen defaults & Candidate 3 SHA-256 unchanged
    cfg = AppConfig()
    assert cfg.intent.enabled is False
    assert cfg.intent.mode == "rule"
    assert cfg.intent.shadow_mode is False

    c3_path = REPO_ROOT / DEFAULT_SHADOW_MODEL_PATH
    assert c3_path.stat().st_size == 2193
    assert compute_file_sha256(c3_path) == ACCEPTED_CANDIDATE3_SHA256
