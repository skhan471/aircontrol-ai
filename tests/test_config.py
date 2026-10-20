"""Unit tests for configuration validation and JSON persistence."""

import json
from pathlib import Path
import pytest
from pydantic import ValidationError
from aircontrol.core.config import (
    AppConfig,
    CameraConfig,
    FilterConfig,
    IntentConfig,
    SafetyConfig,
    TrackingConfig,
)


def test_default_config():
    config = AppConfig()
    assert config.camera.device_index == 0
    assert config.camera.width == 640
    assert config.camera.height == 480
    assert config.camera.target_fps == 30
    assert config.tracking.max_num_hands == 1
    assert config.tracking.min_detection_confidence == 0.5
    assert config.filters.fc_min == 1.0
    assert config.intent.press_threshold == 0.08
    assert config.safety.safe_startup is True


def test_config_validation_bounds():
    # Negative resolution or fps should fail
    with pytest.raises(ValidationError):
        CameraConfig(width=-100)

    with pytest.raises(ValidationError):
        CameraConfig(target_fps=0)

    with pytest.raises(ValidationError):
        TrackingConfig(min_detection_confidence=1.5)


def test_json_roundtrip(tmp_path: Path):
    config_file = tmp_path / "test_config.json"
    cfg = AppConfig()
    cfg.camera.device_index = 2
    cfg.camera.width = 1280
    cfg.camera.height = 720
    cfg.filters.beta = 0.01

    cfg.save_json(config_file)
    assert config_file.exists()

    loaded_cfg = AppConfig.load_json(config_file)
    assert loaded_cfg.camera.device_index == 2
    assert loaded_cfg.camera.width == 1280
    assert loaded_cfg.camera.height == 720
    assert loaded_cfg.filters.beta == 0.01


def test_load_nonexistent_returns_default(tmp_path: Path):
    non_existent = tmp_path / "does_not_exist.json"
    cfg = AppConfig.load_json(non_existent)
    assert cfg.camera.device_index == 0
