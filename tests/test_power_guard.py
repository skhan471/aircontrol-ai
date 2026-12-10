"""Unit tests for the opt-in --require-ac-perf Windows WMI AC/CPU preflight guard."""

from __future__ import annotations

import json
import subprocess
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from aircontrol.core.config import AppConfig
from aircontrol.core.power_guard import (
    DEFAULT_MIN_CPU_CLOCK_MHZ,
    enforce_ac_perf_preflight,
    query_windows_power_perf,
)
import aircontrol.main as main_mod


def _fake_runner(stdout: str, returncode: int = 0, stderr: str = ""):
    def _run(*args, **kwargs):
        return SimpleNamespace(returncode=returncode, stdout=stdout, stderr=stderr)

    return _run


def test_preflight_passes_on_ac_and_unlocked_cpu():
    payload = json.dumps({"PowerOnline": True, "CurrentClockSpeed": 2112, "MaxClockSpeed": 2112})
    ok, status, msg = enforce_ac_perf_preflight(
        platform_name="Windows",
        runner=_fake_runner(payload),
    )
    assert ok is True
    assert status.is_ok is True
    assert status.power_online is True
    assert status.cpu_current_clock_mhz == 2112
    assert status.cpu_max_clock_mhz == 2112
    assert status.failure_reasons == ()
    assert "AC-PERF PREFLIGHT PASS" in msg


def test_preflight_passes_on_desktop_without_battery_sensor():
    payload = json.dumps({"PowerOnline": None, "CurrentClockSpeed": 3400, "MaxClockSpeed": 3600})
    ok, status, msg = enforce_ac_perf_preflight(
        platform_name="Windows",
        runner=_fake_runner(payload),
    )
    assert ok is True
    assert status.power_online is None
    assert status.cpu_current_clock_mhz == 3400
    assert "N/A (no battery sensor)" in msg


def test_preflight_fails_fast_on_dc_battery_even_if_cpu_fast():
    payload = json.dumps({"PowerOnline": False, "CurrentClockSpeed": 2112, "MaxClockSpeed": 2112})
    ok, status, msg = enforce_ac_perf_preflight(
        platform_name="Windows",
        runner=_fake_runner(payload),
    )
    assert ok is False
    assert status.power_online is False
    assert len(status.failure_reasons) == 1
    assert "PowerOnline=False" in status.failure_reasons[0]
    assert "AC-PERF PREFLIGHT BLOCKED" in msg
    assert "Best Performance" in msg


def test_preflight_fails_fast_on_throttled_cpu_at_or_below_1000mhz():
    for clock_mhz in (804, DEFAULT_MIN_CPU_CLOCK_MHZ):
        payload = json.dumps({"PowerOnline": True, "CurrentClockSpeed": clock_mhz, "MaxClockSpeed": 2112})
        ok, status, msg = enforce_ac_perf_preflight(
            platform_name="Windows",
            runner=_fake_runner(payload),
        )
        assert ok is False
        assert status.cpu_current_clock_mhz == clock_mhz
        assert any("throttled" in r for r in status.failure_reasons)
        assert "AC-PERF PREFLIGHT BLOCKED" in msg


def test_preflight_reports_both_battery_and_cpu_throttle():
    payload = json.dumps({"PowerOnline": False, "CurrentClockSpeed": 804, "MaxClockSpeed": 2112})
    ok, status, msg = enforce_ac_perf_preflight(
        platform_name="Windows",
        runner=_fake_runner(payload),
    )
    assert ok is False
    assert len(status.failure_reasons) == 2
    assert "PowerOnline=False" in msg
    assert "804 MHz" in msg


def test_preflight_fails_closed_on_wmi_timeout_or_error():
    def _timeout_runner(*args, **kwargs):
        raise subprocess.TimeoutExpired(cmd="powershell", timeout=4.0)

    ok, status, msg = enforce_ac_perf_preflight(
        platform_name="Windows",
        runner=_timeout_runner,
    )
    assert ok is False
    assert status.query_error is not None
    assert "AC-PERF PREFLIGHT BLOCKED" in msg

    status_bad = query_windows_power_perf(
        platform_name="Windows",
        runner=_fake_runner("not-json", returncode=0),
    )
    assert status_bad.is_ok is False
    assert status_bad.query_error is not None


def test_preflight_skips_cleanly_on_non_windows():
    runner = MagicMock()
    ok, status, msg = enforce_ac_perf_preflight(platform_name="Linux", runner=runner)
    assert ok is True
    assert status.platform_name == "Linux"
    assert "Skipped Windows WMI" in msg
    runner.assert_not_called()


def test_cli_require_ac_perf_flag_default_false_and_blocks_before_camera(capsys):
    args_default = main_mod.parse_args([])
    assert args_default.require_ac_perf is False

    # Verify frozen defaults remain strictly unchanged
    cfg = AppConfig()
    assert cfg.intent.enabled is False
    assert cfg.intent.mode == "rule"
    assert cfg.intent.shadow_mode is False

    throttled_payload = json.dumps({"PowerOnline": False, "CurrentClockSpeed": 804, "MaxClockSpeed": 2112})
    with (
        patch("aircontrol.core.power_guard.platform.system", return_value="Windows"),
        patch("aircontrol.core.power_guard.subprocess.run", side_effect=_fake_runner(throttled_payload)),
        patch.object(main_mod, "QApplication") as mock_qapp,
        patch.object(main_mod, "MainWindow") as mock_window,
    ):
        rc = main_mod.main(["--ignore-user-settings", "--require-ac-perf", "--preset", "m4_calibrated", "--record"])

    assert rc == 2
    mock_qapp.assert_not_called()
    mock_window.assert_not_called()
    err_out = capsys.readouterr().err
    assert "AC-PERF PREFLIGHT BLOCKED" in err_out
    assert "804 MHz" in err_out


def test_cli_require_ac_perf_passes_on_fast_vm_without_battery_sensor():
    vm_payload = json.dumps({"PowerOnline": None, "CurrentClockSpeed": 2445, "MaxClockSpeed": 2445})
    with (
        patch("aircontrol.core.power_guard.platform.system", return_value="Windows"),
        patch("aircontrol.core.power_guard.subprocess.run", side_effect=_fake_runner(vm_payload)) as mock_run,
        patch.object(main_mod, "QApplication") as mock_qapp,
        patch.object(main_mod, "MainWindow") as mock_window,
        patch("PySide6.QtCore.QTimer") as mock_qtimer,
    ):
        mock_qapp.return_value.exec.return_value = 0
        mock_qtimer.return_value = MagicMock()
        rc = main_mod.main(["--ignore-user-settings", "--require-ac-perf", "--synthetic", "--mock-backend"])

    assert rc == 0
    mock_run.assert_called_once()
    mock_window.assert_called_once()


def test_cli_without_require_ac_perf_never_invokes_failfast_guard():
    with (
        patch.object(main_mod, "enforce_ac_perf_preflight") as mock_guard,
        patch.object(main_mod, "QApplication") as mock_qapp,
        patch.object(main_mod, "MainWindow") as mock_window,
        patch("PySide6.QtCore.QTimer") as mock_qtimer,
    ):
        mock_qapp.return_value.exec.return_value = 0
        mock_qtimer.return_value = MagicMock()
        rc = main_mod.main(["--ignore-user-settings", "--preset", "m3_pinch_aware", "--synthetic", "--mock-backend"])

    assert rc == 0
    mock_guard.assert_not_called()
    mock_window.assert_called_once()
