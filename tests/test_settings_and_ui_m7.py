"""Headless unit and offscreen Qt tests for Milestone 7 Step 7.1:
Settings Persistence, Precedence, SettingsDialog, Upgraded Telemetry/Canary Dashboard,
and Safe Disarm / Pause-Resume lifecycle in MainWindow.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import time
import numpy as np
import pytest

os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["AIRCONTROL_MOCK_BACKEND"] = "1"

from PySide6.QtWidgets import QApplication, QDialog

from aircontrol.control.backend import MouseButton
from aircontrol.control.dispatcher import ActionEvent
from aircontrol.control.mock import MockActionBackend
from aircontrol.core.config import AppConfig
from aircontrol.core.settings_store import (
    UserSettings,
    UserSettingsStore,
    get_default_settings_path,
    validate_calibration_file,
    verify_model_integrity,
)
from aircontrol.core.types import ControlState, LandmarkPacket, LatencyMetrics
from aircontrol.gestures.pinch import PinchEvent
from aircontrol.intent.shadow import ACCEPTED_CANDIDATE3_SHA256, DEFAULT_SHADOW_MODEL_PATH
from aircontrol.main import parse_args, resolve_runtime_config
from aircontrol.ui.dashboard import MetricsDashboard
from aircontrol.ui.main_window import MainWindow
from aircontrol.ui.settings_dialog import SettingsDialog


@pytest.fixture(scope="session")
def qapp():
    """Ensure a single persistent offscreen QApplication instance exists."""
    app = QApplication.instance()
    if app is None:
        app = QApplication(sys.argv)
    return app


def _make_landmark_packet(capture_ms: float = 33.0, infer_ms: float = 12.0) -> LandmarkPacket:
    t0 = 1_000_000_000
    t_cap_end = t0 + int(capture_ms * 1_000_000)
    t_inf_start = t_cap_end + 100_000  # 0.1 ms queue wait
    t_inf_end = t_inf_start + int(infer_ms * 1_000_000)
    return LandmarkPacket(
        frame_id=1,
        image=np.zeros((64, 64, 3), dtype=np.uint8),
        width=64,
        height=64,
        hands=[],
        t_capture_start_ns=t0,
        t_capture_end_ns=t_cap_end,
        t_infer_start_ns=t_inf_start,
        t_infer_end_ns=t_inf_end,
    )


def _make_action_event(
    control_state: ControlState = ControlState.ACTIVE_CONTROL,
    intent_arbiter: dict | None = None,
) -> ActionEvent:
    return ActionEvent(
        frame_id=1,
        timestamp_ns=1_050_000_000,
        cursor_pos=(500, 400),
        raw_screen_pos=(500, 400),
        pinch_event=PinchEvent.NONE,
        pinch_distance=0.55,
        coordinate_representation="INDEX_MCP",
        scroll_dy=0,
        control_state=control_state,
        action_dispatched=False,
        gesture_name="HOVER",
        filter_cutoff_hz=1.2,
        filter_speed=15.0,
        intent_state="STATIONARY",
        intent_arbiter=intent_arbiter,
    )


# ---------------------------------------------------------------------------
# 1. Validated User Settings Store Tests
# ---------------------------------------------------------------------------


def test_default_settings_path_uses_appdata(monkeypatch, tmp_path):
    monkeypatch.setenv("APPDATA", str(tmp_path))
    if sys.platform == "win32":
        assert get_default_settings_path() == tmp_path / "AirControlAI" / "settings.json"
    else:
        assert get_default_settings_path().name == "settings.json"


def test_settings_json_round_trip_persistence(tmp_path):
    settings_path = tmp_path / "AirControlAI" / "settings.json"
    store = UserSettingsStore(path=settings_path)

    custom = UserSettings(
        camera_index=1,
        camera_width=1280,
        camera_height=720,
        camera_fps=60,
        exposure_mode="manual",
        manual_exposure=-5,
        preset="m4_calibrated",
        calibration_file="configs/reachability_calibration_run3.json",
        intent_mode="learned_canary",
        intent_model_path=DEFAULT_SHADOW_MODEL_PATH,
        require_ac_perf=True,
    )
    saved_path = store.save(custom)
    assert saved_path == settings_path
    assert settings_path.is_file()

    reloaded = store.load()
    assert store.loaded_from_disk is True
    assert store.last_load_warning is None
    assert reloaded == custom
    assert reloaded.effective_exposure == -5.0


def test_settings_missing_file_returns_safe_defaults(tmp_path):
    store = UserSettingsStore(path=tmp_path / "missing_settings.json")
    loaded = store.load()
    assert store.loaded_from_disk is False
    assert store.last_load_warning is None
    assert loaded == UserSettings()
    assert loaded.intent_mode == "rule"
    assert loaded.exposure_mode == "auto"
    assert loaded.effective_exposure is None
    assert loaded.require_ac_perf is False


def test_settings_corrupt_json_fails_closed(tmp_path):
    bad_file = tmp_path / "settings.json"
    bad_file.write_text("{not valid json!!!", encoding="utf-8")

    store = UserSettingsStore(path=bad_file)
    loaded = store.load()
    assert store.loaded_from_disk is False
    assert store.last_load_warning is not None
    assert "Malformed JSON" in store.last_load_warning
    assert loaded == UserSettings()


def test_settings_invalid_schema_and_non_dict_fail_closed(tmp_path):
    # Non-dict JSON root
    arr_file = tmp_path / "arr.json"
    arr_file.write_text("[1, 2, 3]", encoding="utf-8")
    store_arr = UserSettingsStore(path=arr_file)
    assert store_arr.load() == UserSettings()
    assert store_arr.last_load_warning is not None

    # Invalid enum and out-of-range values
    bad_schema = tmp_path / "bad_schema.json"
    bad_schema.write_text(
        json.dumps({"intent_mode": "unsafe_mode", "manual_exposure": 42, "camera_fps": -5}),
        encoding="utf-8",
    )
    store_bad = UserSettingsStore(path=bad_schema)
    assert store_bad.load() == UserSettings()
    assert store_bad.last_load_warning is not None
    assert "Schema validation failed" in store_bad.last_load_warning


def test_settings_unreadable_directory_fails_closed(tmp_path):
    store = UserSettingsStore(path=tmp_path)  # directory, not a regular file
    loaded = store.load()
    assert loaded == UserSettings()
    assert store.last_load_warning is not None


def test_settings_reset_restores_safe_defaults(tmp_path):
    store = UserSettingsStore(path=tmp_path / "settings.json")
    store.save(UserSettings(preset="m4_full", intent_mode="learned_canary", exposure_mode="manual", manual_exposure=-4))
    reset_val = store.reset()
    assert reset_val == UserSettings()
    assert store.load() == UserSettings()


def test_frozen_app_defaults_and_candidate3_sha_intact():
    cfg = AppConfig()
    assert cfg.intent.enabled is False
    assert cfg.intent.mode == "rule"
    assert cfg.intent.shadow_mode is False

    ok, msg, actual_sha = verify_model_integrity(DEFAULT_SHADOW_MODEL_PATH)
    assert ok is True
    assert actual_sha == ACCEPTED_CANDIDATE3_SHA256
    assert "Verified SHA-256" in msg

    missing_ok, missing_msg, missing_sha = verify_model_integrity("models/does_not_exist.json")
    assert missing_ok is False
    assert missing_sha is None
    assert "missing" in missing_msg.lower()


# ---------------------------------------------------------------------------
# 2. Configuration Precedence: Defaults < settings.json < Explicit CLI
# ---------------------------------------------------------------------------


def test_precedence_defaults_lt_settings_json_lt_cli(tmp_path):
    settings_file = tmp_path / "settings.json"
    store = UserSettingsStore(path=settings_file)

    # Layer 1: No settings.json + no explicit CLI -> safe defaults (m4_calibrated interactive default, rule intent mode)
    args_empty = parse_args([])
    cfg_def, eff_def, cal_def, ac_def, _ = resolve_runtime_config(args_empty, settings_store=store)
    assert cfg_def.preset == "m4_calibrated"
    assert cfg_def.camera.device_index == 0
    assert cfg_def.camera.width == 640
    assert cfg_def.camera.height == 480
    assert cfg_def.camera.target_fps == 30
    assert cfg_def.camera.exposure is None
    assert cfg_def.intent.mode == "rule"
    assert cfg_def.intent.shadow_mode is False
    assert cal_def is None
    assert ac_def is False
    assert eff_def.preset == "m4_calibrated"

    # Layer 2: settings.json overrides hardcoded safe defaults
    store.save(
        UserSettings(
            camera_index=2,
            camera_width=1280,
            camera_height=720,
            camera_fps=60,
            exposure_mode="manual",
            manual_exposure=-4,
            preset="m4_full",
            calibration_file="configs/reachability_calibration_run3.json",
            intent_mode="learned_canary",
            require_ac_perf=True,
        )
    )
    cfg_saved, eff_saved, cal_saved, ac_saved, _ = resolve_runtime_config(parse_args([]), settings_store=store)
    assert cfg_saved.preset == "m4_full"
    assert cfg_saved.camera.device_index == 2
    assert cfg_saved.camera.width == 1280
    assert cfg_saved.camera.height == 720
    assert cfg_saved.camera.target_fps == 60
    assert cfg_saved.camera.exposure == -4.0
    assert cfg_saved.intent.mode == "learned_canary"
    assert cal_saved == Path("configs/reachability_calibration_run3.json")
    assert ac_saved is True
    assert eff_saved.intent_mode == "learned_canary"

    # Layer 3: Explicit CLI arguments override settings.json
    args_cli = parse_args(
        [
            "--preset", "m3_pinch_aware",
            "--camera", "0",
            "--width", "640",
            "--height", "480",
            "--fps", "30",
            "--exposure", "-6",
            "--intent-mode", "rule",
        ]
    )
    cfg_cli, eff_cli, cal_cli, ac_cli, _ = resolve_runtime_config(args_cli, settings_store=store)
    assert cfg_cli.preset == "m3_pinch_aware"
    assert cfg_cli.camera.device_index == 0
    assert cfg_cli.camera.width == 640
    assert cfg_cli.camera.height == 480
    assert cfg_cli.camera.target_fps == 30
    assert cfg_cli.camera.exposure == -6.0
    assert cfg_cli.intent.mode == "rule"
    assert cfg_cli.intent.shadow_mode is False
    # Unspecified CLI options continue to inherit from settings.json
    assert cal_cli == Path("configs/reachability_calibration_run3.json")
    assert ac_cli is True
    assert eff_cli.manual_exposure == -6


def test_ignore_user_settings_flag_isolates_scripted_runs(tmp_path):
    settings_file = tmp_path / "settings.json"
    store = UserSettingsStore(path=settings_file)
    store.save(
        UserSettings(
            camera_index=3,
            camera_width=1920,
            camera_height=1080,
            camera_fps=60,
            exposure_mode="manual",
            manual_exposure=-3,
            preset="m4_full",
            calibration_file="configs/reachability_calibration_run3.json",
            intent_mode="learned_canary",
            require_ac_perf=True,
        )
    )

    # --ignore-user-settings ignores everything in settings.json
    args_ign = parse_args(["--ignore-user-settings"])
    cfg_ign, _, cal_ign, ac_ign, _ = resolve_runtime_config(args_ign, settings_store=store)
    assert cfg_ign.preset == "m4_calibrated"
    assert cfg_ign.camera.device_index == 0
    assert cfg_ign.camera.width == 640
    assert cfg_ign.camera.height == 480
    assert cfg_ign.camera.target_fps == 30
    assert cfg_ign.camera.exposure is None
    assert cfg_ign.intent.mode == "rule"
    assert cfg_ign.intent.shadow_mode is False
    assert cal_ign is None
    assert ac_ign is False

    # --ignore-user-settings + explicit CLI still honors CLI flags cleanly
    args_ign_cli = parse_args(
        ["--ignore-user-settings", "--preset", "m4_calibrated", "--intent-mode", "learned_canary", "--synthetic"]
    )
    cfg_ign_cli, _, _, ac_ign_cli, _ = resolve_runtime_config(args_ign_cli, settings_store=store)
    assert cfg_ign_cli.preset == "m4_calibrated"
    assert cfg_ign_cli.intent.mode == "learned_canary"
    assert cfg_ign_cli.camera.device_index == -1
    assert cfg_ign_cli.camera.exposure is None
    assert ac_ign_cli is False


# ---------------------------------------------------------------------------
# 3. PySide6 SettingsDialog Tests (Offscreen Qt)
# ---------------------------------------------------------------------------


def test_settings_dialog_load_edit_reset_and_save(qapp, tmp_path):
    calib_file = tmp_path / "valid_cal.json"
    calib_file.write_text(
        json.dumps({"x_min": 0.1, "x_max": 0.9, "y_min": 0.1, "y_max": 0.9, "valid": True}),
        encoding="utf-8",
    )

    dialog = SettingsDialog(
        initial_settings=UserSettings(),
        available_cameras=[0, 1],
    )

    # Initial safe default state
    assert dialog.exposure_mode_combo.currentData() == "auto"
    assert dialog.exposure_slider.isEnabled() is False
    assert dialog.exposure_spin.isEnabled() is False
    assert dialog.intent_mode_combo.currentData() == "rule"
    assert "Verified SHA-256" in dialog.model_sha_label.text()
    assert "Default mapping" in dialog.calib_status_label.text()

    # Switch to Manual DirectShow exposure and verify slider/spin sync
    manual_idx = dialog.exposure_mode_combo.findData("manual")
    dialog.exposure_mode_combo.setCurrentIndex(manual_idx)
    assert dialog.exposure_slider.isEnabled() is True
    assert dialog.exposure_spin.isEnabled() is True
    dialog.exposure_slider.setValue(-4)
    assert dialog.exposure_spin.value() == -4

    # Switch preset to m4_calibrated & set calibration file
    dialog.preset_combo.setCurrentIndex(dialog.preset_combo.findData("m4_calibrated"))
    dialog.calib_path_edit.setText(str(tmp_path / "missing_cal.json"))
    assert "Missing file" in dialog.calib_status_label.text()
    dialog.calib_path_edit.setText(str(calib_file))
    assert "Valid calibration" in dialog.calib_status_label.text()

    # Select opt-in learned_canary and verify warning badge
    dialog.intent_mode_combo.setCurrentIndex(dialog.intent_mode_combo.findData("learned_canary"))
    assert "WARNING" in dialog.canary_warning_badge.text()
    assert "CANARY" in dialog.canary_warning_badge.text()

    # Toggle AC preflight
    dialog.require_ac_perf_checkbox.setChecked(True)

    # Click Save & Apply
    dialog.btn_save_apply.click()
    assert dialog.result() == QDialog.DialogCode.Accepted
    saved = dialog.result_settings
    assert saved is not None
    assert saved.exposure_mode == "manual"
    assert saved.manual_exposure == -4
    assert saved.effective_exposure == -4.0
    assert saved.preset == "m4_calibrated"
    assert saved.calibration_file == str(calib_file)
    assert saved.intent_mode == "learned_canary"
    assert saved.require_ac_perf is True

    # Reset to safe defaults restores every field
    dialog.btn_reset_defaults.click()
    reset_settings = dialog.get_settings()
    assert reset_settings == UserSettings()
    assert dialog.exposure_slider.isEnabled() is False
    assert "SAFE DEFAULT" in dialog.canary_warning_badge.text()

    dialog.close()
    dialog.deleteLater()
    qapp.processEvents()


# ---------------------------------------------------------------------------
# 4. Upgraded MetricsDashboard Tests (Offscreen Qt)
# ---------------------------------------------------------------------------


def test_dashboard_capture_vs_processed_fps_and_auto_exposure_warning(qapp):
    dash = MetricsDashboard()

    # Scenario A: Healthy 30 FPS capture + fast 13 ms inference -> NO exposure warning
    pkt_ok = _make_landmark_packet(capture_ms=33.3, infer_ms=13.0)
    m_ok = LatencyMetrics(fps=29.9, capture_fps=30.0, capture_median_ms=33.3, inference_median_ms=13.0)
    dash.update_metrics(pkt_ok, m_ok, ControlState.DISABLED, intent_mode="rule")
    assert dash.card_capture_fps.value_label.text().strip() == "30.0"
    assert dash.card_fps.value_label.text().strip() == "29.9"
    assert dash.exposure_warning_active is False
    assert dash.exposure_warning_badge.isHidden() is True

    # Scenario B: DirectShow auto-exposure slowdown (15.5 FPS capture while infer_ms=13.5 < 25 ms) -> WARNING!
    pkt_exp = _make_landmark_packet(capture_ms=64.5, infer_ms=13.5)
    m_exp = LatencyMetrics(fps=15.5, capture_fps=15.5, capture_median_ms=64.5, inference_median_ms=13.5)
    dash.update_metrics(pkt_exp, m_exp, ControlState.ACTIVE_CONTROL, intent_mode="learned_canary")
    assert dash.card_capture_fps.value_label.text().strip() == "15.5"
    assert dash.exposure_warning_active is True
    assert dash.exposure_warning_badge.isHidden() is False
    assert "AUTO-EXPOSURE SLOWDOWN" in dash.exposure_warning_badge.text()
    assert "Manual Exposure" in dash.exposure_warning_badge.text()

    # Scenario C: CPU bottleneck (15.5 FPS capture AND slow infer_ms=42.0 >= 25 ms) -> NOT auto-exposure warning
    pkt_cpu = _make_landmark_packet(capture_ms=64.5, infer_ms=42.0)
    m_cpu = LatencyMetrics(fps=15.5, capture_fps=15.5, capture_median_ms=64.5, inference_median_ms=42.0)
    dash.update_metrics(pkt_cpu, m_cpu, ControlState.ACTIVE_CONTROL, intent_mode="learned_canary")
    assert dash.exposure_warning_active is False
    assert dash.exposure_warning_badge.isHidden() is True

    dash.close()
    dash.deleteLater()
    qapp.processEvents()


def test_dashboard_canary_arbiter_status_and_calibration_badges(qapp):
    dash = MetricsDashboard()
    pkt = _make_landmark_packet()
    metrics = LatencyMetrics(fps=30.0, capture_fps=30.0, inference_median_ms=12.0)

    # Calibration badge transitions
    assert "DEFAULT" in dash.calibration_badge.text()
    dash.set_calibration_status(True, "configs/reachability_calibration_run3.json")
    assert "LOADED (reachability_calibration_run3.json)" in dash.calibration_badge.text()
    dash.set_calibration_status(False, "configs/bad.json", "screen_mismatch")
    assert "INVALID" in dash.calibration_badge.text()

    # Canary VETO_CLICK + static_hover_remapped + ACTIVE
    ev_veto = _make_action_event(
        ControlState.ACTIVE_CONTROL,
        intent_arbiter={
            "arbitration_decision": "VETO_CLICK",
            "is_fallback": False,
            "fallback_reason": None,
            "active_closing": {"static_hover_remapped": False},
        },
    )
    dash.update_metrics(pkt, metrics, ControlState.ACTIVE_CONTROL, ev_veto, intent_mode="learned_canary")
    assert "LEARNED CANARY" in dash.intent_mode_badge.text()
    assert dash.veto_click_count == 1
    assert "VETO_CLICK Count: 1" in dash.veto_count_label.text()
    assert "ACTIVE (VETO_CLICK)" in dash.fallback_status_label.text()

    ev_remap = _make_action_event(
        ControlState.ACTIVE_CONTROL,
        intent_arbiter={
            "arbitration_decision": "OBSERVE_HOVER",
            "is_fallback": False,
            "fallback_reason": None,
            "active_closing": {"static_hover_remapped": True},
        },
    )
    dash.update_metrics(pkt, metrics, ControlState.ACTIVE_CONTROL, ev_remap, intent_mode="learned_canary")
    assert dash.static_hover_remapped_count == 1
    assert "Static Hover Remapped: 1" in dash.remap_count_label.text()

    # Safety lockout indicator
    ev_lockout = _make_action_event(
        ControlState.DISABLED,
        intent_arbiter={
            "arbitration_decision": "SAFETY_LOCKOUT",
            "is_fallback": True,
            "fallback_reason": "control_state_disabled",
            "active_closing": {"static_hover_remapped": False},
        },
    )
    dash.update_metrics(pkt, metrics, ControlState.DISABLED, ev_lockout, intent_mode="learned_canary")
    assert "LOCKOUT" in dash.fallback_status_label.text()

    # Tracking-loss fallback indicator
    ev_fb = _make_action_event(
        ControlState.ACTIVE_CONTROL,
        intent_arbiter={
            "arbitration_decision": "FALLBACK_ZERO_AUTHORITY",
            "is_fallback": True,
            "fallback_reason": "tracking_lost",
            "active_closing": {"static_hover_remapped": False},
        },
    )
    dash.update_metrics(pkt, metrics, ControlState.ACTIVE_CONTROL, ev_fb, intent_mode="learned_canary")
    assert "FALLBACK (tracking_lost)" in dash.fallback_status_label.text()

    # Shadow mode badge
    dash.update_metrics(pkt, metrics, ControlState.DISABLED, None, intent_mode="shadow")
    assert "SHADOW" in dash.intent_mode_badge.text()
    assert "0% Authority" in dash.fallback_status_label.text()

    # Reset canary counters
    dash.reset_canary_counters()
    assert dash.veto_click_count == 0
    assert dash.static_hover_remapped_count == 0

    dash.close()
    dash.deleteLater()
    qapp.processEvents()


# ---------------------------------------------------------------------------
# 5. MainWindow Integration: Safe Disarm on Settings Apply & Pause/Resume
# ---------------------------------------------------------------------------


def test_main_window_apply_settings_disarms_and_releases_buttons(qapp, tmp_path):
    store = UserSettingsStore(path=tmp_path / "settings.json")
    backend = MockActionBackend()

    # Start with m3_pinch_aware synthetic stream
    config = AppConfig.from_preset("m3_pinch_aware")
    config.camera.device_index = -1

    window = MainWindow(
        config=config,
        action_backend=backend,
        settings_store=store,
    )
    try:
        # Boot invariant: ALWAYS DISABLED
        assert window.coordinator.state == ControlState.DISABLED
        assert window.btn_settings is not None
        assert window.btn_pause is not None
        assert window.action_settings is not None

        # Arm desktop control and hold a mouse button down
        window.btn_arm.click()
        assert window.coordinator.state == ControlState.ACTIVE_CONTROL
        backend.mouse_down(MouseButton.LEFT)
        assert MouseButton.LEFT in backend.held_buttons

        # Apply new UserSettings (m4_calibrated + learned_canary + manual -5 EV + real calibration JSON)
        cal_path = Path("configs/reachability_calibration_run3.json")
        new_settings = UserSettings(
            camera_index=-1,
            camera_width=640,
            camera_height=480,
            camera_fps=30,
            exposure_mode="manual",
            manual_exposure=-5,
            preset="m4_calibrated",
            calibration_file=str(cal_path) if cal_path.is_file() else None,
            intent_mode="learned_canary",
            intent_model_path=DEFAULT_SHADOW_MODEL_PATH,
            require_ac_perf=True,
        )
        ok = window.apply_user_settings(new_settings, persist=True)
        assert ok is True

        # Safety invariant: control MUST be disarmed and all held buttons released
        assert window.coordinator.state == ControlState.DISABLED
        assert len(backend.held_buttons) == 0
        assert window.btn_arm.text() == "ARM DESKTOP CONTROL"

        # Runtime pipeline and camera config updated cleanly
        assert window.config.preset == "m4_calibrated"
        assert window.config.intent.mode == "learned_canary"
        assert window.learned_arbiter is not None
        assert window.config.camera.exposure == -5.0
        assert window.require_ac_perf is True
        assert "LEARNED CANARY" in window.dashboard.intent_mode_badge.text()

        if cal_path.is_file():
            assert window.config.mapping.calibration_valid is True
            assert "LOADED" in window.dashboard.calibration_badge.text()

        # Persisted to temp store cleanly
        reloaded = store.load()
        assert reloaded.preset == "m4_calibrated"
        assert reloaded.intent_mode == "learned_canary"
        assert reloaded.exposure_mode == "manual"
        assert reloaded.manual_exposure == -5
        assert reloaded.require_ac_perf is True
    finally:
        window.close()
        window.deleteLater()
        qapp.processEvents()


def test_main_window_pause_resume_disarms_safely(qapp, tmp_path):
    store = UserSettingsStore(path=tmp_path / "settings.json")
    backend = MockActionBackend()
    config = AppConfig.from_preset("m3_pinch_aware")
    config.camera.device_index = -1

    window = MainWindow(config=config, action_backend=backend, settings_store=store)
    try:
        # Arm and hold left button
        window.btn_arm.click()
        assert window.coordinator.state == ControlState.ACTIVE_CONTROL
        backend.mouse_down(MouseButton.LEFT)
        assert MouseButton.LEFT in backend.held_buttons

        # Pause -> immediately disarms & releases buttons
        window.btn_pause.click()
        assert window.coordinator.state == ControlState.DISABLED
        assert len(backend.held_buttons) == 0
        assert window.worker.is_paused is True
        assert window.btn_pause.text() == "Resume"
        assert "PAUSED" in window.dashboard.state_banner.text()

        # Arming while paused must be rejected
        window.btn_arm.click()
        assert window.coordinator.state == ControlState.DISABLED

        # Resume -> worker resumes while staying safely DISABLED
        window.btn_pause.click()
        assert window.worker.is_paused is False
        assert window.btn_pause.text() == "Pause"
        assert window.coordinator.state == ControlState.DISABLED

        # Let worker emit at least one frame post-resume cleanly
        deadline = time.monotonic() + 2.0
        while window.worker.frames_processed < 1 and time.monotonic() < deadline:
            qapp.processEvents()
            time.sleep(0.025)
        qapp.processEvents()
        assert window.worker.frames_processed >= 1
    finally:
        window.close()
        window.deleteLater()
        qapp.processEvents()


def test_validate_calibration_file_helper(tmp_path):
    ok_empty, msg_empty = validate_calibration_file(None)
    assert ok_empty is True and "Default" in msg_empty

    ok_miss, msg_miss = validate_calibration_file(str(tmp_path / "none.json"))
    assert ok_miss is False and "Missing" in msg_miss

    bad = tmp_path / "bad.json"
    bad.write_text("{broken", encoding="utf-8")
    ok_bad, msg_bad = validate_calibration_file(str(bad))
    assert ok_bad is False and "Malformed" in msg_bad

    good = tmp_path / "good.json"
    good.write_text(json.dumps({"scale_x": 1.1, "scale_y": 1.1}), encoding="utf-8")
    ok_good, msg_good = validate_calibration_file(str(good))
    assert ok_good is True and "Valid calibration" in msg_good
