"""Validated user settings persistence for AirControl AI (Milestone 7 Step 7.1).

Persists desktop user preferences to ``%APPDATA%\\AirControlAI\\settings.json`` on Windows
(with a clean path override for automated tests) while enforcing strict safety invariants:

1. ``control_state`` is NEVER persisted and ALWAYS boots ``ControlState.DISABLED``.
2. Hardcoded Safe Defaults < ``settings.json`` < Explicit CLI Arguments.
3. Missing, unreadable, or malformed JSON fails closed to safe defaults without crashing.
4. Frozen Candidate 3 model weights and SHA-256 verification remain untouched.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import tempfile
from typing import Any, Literal, Optional, Tuple
from pydantic import BaseModel, Field, ValidationError, field_validator

from aircontrol.core.config import AppConfig, PresetName
from aircontrol.core.logger import get_logger
from aircontrol.core.resources import resolve_resource_path
from aircontrol.intent.shadow import (
    ACCEPTED_CANDIDATE3_SHA256,
    DEFAULT_SHADOW_MODEL_PATH,
    compute_file_sha256,
)

logger = get_logger("core.settings_store")

SETTINGS_SCHEMA_VERSION = "1.0"
ExposureMode = Literal["auto", "manual"]
IntentModeType = Literal["rule", "shadow", "learned_canary"]
PRIMARY_UI_PRESETS: Tuple[PresetName, ...] = (
    "m2_default",
    "m3_pinch_aware",
    "m4_calibrated",
    "m4_full",
)


def get_default_settings_path() -> Path:
    """Return canonical per-user settings path (%APPDATA%\\AirControlAI\\settings.json on Windows)."""
    if sys.platform == "win32":
        appdata = os.environ.get("APPDATA")
        if appdata:
            return Path(appdata) / "AirControlAI" / "settings.json"
        return Path.home() / "AppData" / "Roaming" / "AirControlAI" / "settings.json"
    xdg_config = os.environ.get("XDG_CONFIG_HOME")
    if xdg_config:
        return Path(xdg_config) / "AirControlAI" / "settings.json"
    return Path.home() / ".config" / "AirControlAI" / "settings.json"


def verify_model_integrity(
    model_path: str,
    expected_sha256: str = ACCEPTED_CANDIDATE3_SHA256,
) -> Tuple[bool, str, Optional[str]]:
    """Verify learned intent model existence and SHA-256 digest without mutating files.

    Returns:
        (is_valid, human_status, actual_sha256)
    """
    cleaned = (model_path or "").strip()
    if not cleaned:
        return False, "No model path specified (canary fails closed to rule)", None

    path = resolve_resource_path(cleaned)
    if not path.is_file():
        return False, f"Model missing: {path.name} (canary fails closed to rule)", None

    try:
        actual_sha = compute_file_sha256(path)
    except Exception as exc:
        return False, f"Model unreadable: {exc}", None

    if expected_sha256 and actual_sha.lower() != expected_sha256.lower():
        return (
            False,
            f"SHA-256 mismatch ({actual_sha[:8]}... != {expected_sha256[:8]}...) — canary fails closed",
            actual_sha,
        )

    return True, f"Verified SHA-256 ({actual_sha[:8]}...{actual_sha[-6:]})", actual_sha


def validate_calibration_file(calibration_file: Optional[str]) -> Tuple[bool, str]:
    """Check whether a configured reachability calibration JSON path is valid."""
    cleaned = (calibration_file or "").strip()
    if not cleaned:
        return True, "Default mapping (no calibration file)"

    path = resolve_resource_path(cleaned)
    if not path.is_file():
        return False, f"Missing file: {path.name}"

    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        return False, f"Malformed calibration JSON ({exc})"

    if not isinstance(data, dict):
        return False, "Invalid calibration JSON (expected object)"

    # Recognize standard M4 reachability calibration keys
    has_bounds = (
        ("x_min" in data and "x_max" in data and "y_min" in data and "y_max" in data)
        or ("active_region" in data)
        or ("calibration_scale_x" in data)
        or ("scale_x" in data)
        or ("points" in data)
    )
    if not has_bounds:
        return False, f"Unrecognized calibration schema ({path.name})"

    if data.get("valid") is False or data.get("calibration_valid") is False:
        reason = data.get("invalidation_reason") or data.get("calibration_invalidation_reason") or "marked invalid"
        return False, f"Calibration marked invalid: {reason}"

    return True, f"Valid calibration: {path.name}"


class UserSettings(BaseModel):
    """Pydantic-validated desktop user preferences persisted across runs."""

    schema_version: str = Field(default=SETTINGS_SCHEMA_VERSION)
    camera_index: int = Field(default=0, ge=-1, description="Webcam index (-1 for synthetic)")
    camera_width: int = Field(default=640, gt=0, le=3840, description="Camera capture width")
    camera_height: int = Field(default=480, gt=0, le=2160, description="Camera capture height")
    camera_fps: int = Field(default=30, gt=0, le=120, description="Target camera FPS")
    exposure_mode: Literal["auto", "manual"] = Field(
        default="auto",
        description="DirectShow exposure mode ('auto' leaves exposure=None; 'manual' applies manual_exposure)",
    )
    manual_exposure: int = Field(
        default=-5,
        ge=-13,
        le=0,
        description="Manual DirectShow exposure integer (typically -6 to -3 for 30 FPS indoors)",
    )
    preset: PresetName = Field(
        default="m3_pinch_aware",
        description="Active control/filter preset",
    )
    calibration_file: Optional[str] = Field(
        default=None,
        description="Optional path to 9-point reachability calibration JSON",
    )
    intent_mode: Literal["rule", "shadow", "learned_canary"] = Field(
        default="rule",
        description="Opt-in intent arbitration mode (default: 'rule')",
    )
    intent_model_path: str = Field(
        default=DEFAULT_SHADOW_MODEL_PATH,
        description="Path to frozen learned intent model JSON",
    )
    require_ac_perf: bool = Field(
        default=False,
        description="Fail-fast Windows AC power & CPU clock preflight guard (--require-ac-perf)",
    )

    @field_validator("calibration_file", mode="before")
    @classmethod
    def _normalize_calibration_file(cls, value: Any) -> Optional[str]:
        if value is None:
            return None
        text = str(value).strip()
        return text if text else None

    @field_validator("intent_model_path", mode="before")
    @classmethod
    def _normalize_model_path(cls, value: Any) -> str:
        text = str(value).strip() if value is not None else ""
        return text if text else DEFAULT_SHADOW_MODEL_PATH

    @property
    def effective_exposure(self) -> Optional[float]:
        """Return camera.exposure value corresponding to exposure_mode + manual_exposure."""
        if self.exposure_mode == "manual":
            return float(self.manual_exposure)
        return None

    def to_app_config(self, base_config: Optional[AppConfig] = None) -> AppConfig:
        """Build a validated AppConfig applying this UserSettings snapshot safely."""
        cfg = (base_config.model_copy(deep=True) if base_config is not None else AppConfig())
        cfg = cfg.apply_preset(self.preset)

        cfg.camera.device_index = self.camera_index
        cfg.camera.width = self.camera_width
        cfg.camera.height = self.camera_height
        cfg.camera.target_fps = self.camera_fps
        cfg.camera.exposure = self.effective_exposure

        cfg.mapping.calibration_file = self.calibration_file
        if not self.calibration_file:
            cfg.mapping.calibration_valid = False
            cfg.mapping.calibration_invalidation_reason = None

        cfg.intent.mode = self.intent_mode
        cfg.intent.shadow_mode = (self.intent_mode == "shadow")
        cfg.intent.shadow_model_path = self.intent_model_path

        # Always enforce safe startup invariant
        cfg.safety.safe_startup = True
        return cfg

    @classmethod
    def from_app_config(
        cls,
        config: AppConfig,
        require_ac_perf: bool = False,
        calibration_file: Optional[Path] = None,
    ) -> UserSettings:
        """Extract a UserSettings view from an active AppConfig."""
        exp = config.camera.exposure
        if exp is None:
            exp_mode: Literal["auto", "manual"] = "auto"
            manual_exp = -5
        else:
            exp_mode = "manual"
            manual_exp = max(-13, min(0, int(round(float(exp)))))

        cal_str: Optional[str] = None
        if calibration_file is not None:
            cal_str = str(calibration_file)
        elif config.mapping.calibration_file:
            cal_str = str(config.mapping.calibration_file)

        mode: IntentModeType = config.intent.mode
        if mode == "rule" and getattr(config.intent, "shadow_mode", False):
            mode = "shadow"

        return cls(
            camera_index=config.camera.device_index,
            camera_width=config.camera.width,
            camera_height=config.camera.height,
            camera_fps=config.camera.target_fps,
            exposure_mode=exp_mode,
            manual_exposure=manual_exp,
            preset=config.preset,
            calibration_file=cal_str,
            intent_mode=mode,
            intent_model_path=config.intent.shadow_model_path or DEFAULT_SHADOW_MODEL_PATH,
            require_ac_perf=bool(require_ac_perf),
        )


class UserSettingsStore:
    """Fail-closed JSON persistence store for UserSettings."""

    def __init__(self, path: Optional[Path] = None) -> None:
        self.path: Path = Path(path) if path is not None else get_default_settings_path()
        self.last_load_warning: Optional[str] = None
        self.loaded_from_disk: bool = False

    def load(self) -> UserSettings:
        """Load and validate user settings from disk; fail closed to safe defaults on any error."""
        self.last_load_warning = None
        self.loaded_from_disk = False

        if not self.path.exists():
            return UserSettings()

        if not self.path.is_file():
            self.last_load_warning = f"Settings path is not a regular file: {self.path}; using safe defaults."
            logger.warning(self.last_load_warning)
            return UserSettings()

        try:
            raw_text = self.path.read_text(encoding="utf-8")
        except OSError as exc:
            self.last_load_warning = f"Could not read user settings ({self.path}): {exc}; using safe defaults."
            logger.warning(self.last_load_warning)
            return UserSettings()

        try:
            parsed = json.loads(raw_text)
        except json.JSONDecodeError as exc:
            self.last_load_warning = (
                f"Malformed JSON in user settings ({self.path}): {exc}; failing closed to safe defaults."
            )
            logger.warning(self.last_load_warning)
            return UserSettings()

        if not isinstance(parsed, dict):
            self.last_load_warning = (
                f"Invalid user settings root type ({type(parsed).__name__}) in {self.path}; "
                "failing closed to safe defaults."
            )
            logger.warning(self.last_load_warning)
            return UserSettings()

        try:
            settings = UserSettings.model_validate(parsed)
        except ValidationError as exc:
            self.last_load_warning = (
                f"Schema validation failed for user settings ({self.path}): {exc}; "
                "failing closed to safe defaults."
            )
            logger.warning(self.last_load_warning)
            return UserSettings()

        self.loaded_from_disk = True
        return settings

    def save(self, settings: UserSettings) -> Path:
        """Atomically persist validated UserSettings to disk."""
        validated = UserSettings.model_validate(settings.model_dump())
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = validated.model_dump_json(indent=2) + "\n"

        # Atomic write via temporary sibling + os.replace to prevent partial writes
        fd, tmp_name = tempfile.mkstemp(
            dir=str(self.path.parent),
            prefix=".settings_",
            suffix=".tmp",
        )
        tmp_path = Path(tmp_name)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(payload)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp_path, self.path)
        except Exception:
            try:
                if tmp_path.exists():
                    tmp_path.unlink()
            except OSError:
                pass
            raise

        logger.info("Saved user settings to %s", self.path)
        return self.path

    def reset(self) -> UserSettings:
        """Reset settings file to safe defaults and return the default UserSettings."""
        defaults = UserSettings()
        self.save(defaults)
        return defaults
