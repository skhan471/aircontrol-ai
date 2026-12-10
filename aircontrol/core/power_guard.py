"""Opt-in Windows AC power & CPU clock preflight guard for AirControl AI.

Invoked strictly when the operator passes ``--require-ac-perf`` to ``aircontrol.main``
so high-framerate validation recordings fail fast before opening the camera or creating
session logs whenever the host laptop is on DC battery (``PowerOnline=False``) or
throttled to ``<= 1000 MHz``.

Default startup behavior (without ``--require-ac-perf``) is completely unaffected.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import json
import platform
import subprocess
from typing import Any, Callable, List, Optional, Tuple

DEFAULT_MIN_CPU_CLOCK_MHZ: int = 1000

_WINDOWS_POWER_PERF_PS_CMD = (
    "$b = Get-CimInstance -Namespace root\\wmi -ClassName BatteryStatus "
    "-ErrorAction SilentlyContinue | Select-Object -First 1; "
    "$c = Get-CimInstance -ClassName Win32_Processor "
    "-ErrorAction SilentlyContinue | Select-Object -First 1; "
    "[PSCustomObject]@{ "
    "PowerOnline = if ($null -ne $b) { [bool]$b.PowerOnline } else { $null }; "
    "CurrentClockSpeed = if ($null -ne $c) { [int]$c.CurrentClockSpeed } else { $null }; "
    "MaxClockSpeed = if ($null -ne $c) { [int]$c.MaxClockSpeed } else { $null } "
    "} | ConvertTo-Json -Compress"
)


@dataclass(frozen=True)
class HostPowerPerfStatus:
    """Snapshot of host AC power and CPU clock state queried via Windows WMI/CIM."""

    platform_name: str
    power_online: Optional[bool]
    cpu_current_clock_mhz: Optional[int]
    cpu_max_clock_mhz: Optional[int]
    is_ok: bool
    failure_reasons: Tuple[str, ...] = field(default_factory=tuple)
    query_error: Optional[str] = None


def _coerce_optional_bool(val: Any) -> Optional[bool]:
    if val is None:
        return None
    if isinstance(val, bool):
        return val
    if isinstance(val, str):
        low = val.strip().lower()
        if low == "true":
            return True
        if low == "false":
            return False
    return None


def _coerce_optional_int(val: Any) -> Optional[int]:
    if val is None or isinstance(val, bool):
        return None
    try:
        return int(val)
    except (TypeError, ValueError):
        return None


def query_windows_power_perf(
    min_cpu_mhz: int = DEFAULT_MIN_CPU_CLOCK_MHZ,
    timeout_s: float = 4.0,
    platform_name: Optional[str] = None,
    runner: Optional[Callable[..., Any]] = None,
) -> HostPowerPerfStatus:
    """Query Windows WMI/CIM for BatteryStatus.PowerOnline and Win32_Processor clocks."""
    plat = platform_name if platform_name is not None else platform.system()
    if plat != "Windows":
        return HostPowerPerfStatus(
            platform_name=plat,
            power_online=None,
            cpu_current_clock_mhz=None,
            cpu_max_clock_mhz=None,
            is_ok=True,
            failure_reasons=(),
            query_error=None,
        )

    run_fn = runner if runner is not None else subprocess.run
    try:
        proc = run_fn(
            ["powershell", "-NoProfile", "-Command", _WINDOWS_POWER_PERF_PS_CMD],
            capture_output=True,
            text=True,
            timeout=timeout_s,
        )
    except Exception as exc:
        err = f"Windows WMI/CIM preflight query failed: {exc}"
        return HostPowerPerfStatus(
            platform_name=plat,
            power_online=None,
            cpu_current_clock_mhz=None,
            cpu_max_clock_mhz=None,
            is_ok=False,
            failure_reasons=(err,),
            query_error=err,
        )

    returncode = getattr(proc, "returncode", 0)
    stdout = (getattr(proc, "stdout", "") or "").strip()
    stderr = (getattr(proc, "stderr", "") or "").strip()
    if returncode != 0 or not stdout:
        err = (
            f"Windows WMI/CIM preflight query exited with code {returncode}"
            + (f": {stderr}" if stderr else " (empty stdout)")
        )
        return HostPowerPerfStatus(
            platform_name=plat,
            power_online=None,
            cpu_current_clock_mhz=None,
            cpu_max_clock_mhz=None,
            is_ok=False,
            failure_reasons=(err,),
            query_error=err,
        )

    try:
        data = json.loads(stdout)
        if not isinstance(data, dict):
            raise ValueError(f"Expected JSON object, got {type(data).__name__}")
    except Exception as exc:
        err = f"Failed to parse Windows WMI/CIM JSON output ({stdout!r}): {exc}"
        return HostPowerPerfStatus(
            platform_name=plat,
            power_online=None,
            cpu_current_clock_mhz=None,
            cpu_max_clock_mhz=None,
            is_ok=False,
            failure_reasons=(err,),
            query_error=err,
        )

    power_online = _coerce_optional_bool(data.get("PowerOnline"))
    cur_mhz = _coerce_optional_int(data.get("CurrentClockSpeed"))
    max_mhz = _coerce_optional_int(data.get("MaxClockSpeed"))

    reasons: List[str] = []
    if power_online is False:
        reasons.append(
            "Host is running on DC battery power (WMI BatteryStatus.PowerOnline=False)."
        )
    if cur_mhz is None:
        reasons.append(
            "Unable to read CPU clock speed from WMI Win32_Processor.CurrentClockSpeed."
        )
    elif cur_mhz <= min_cpu_mhz:
        max_str = f" / max {max_mhz} MHz" if max_mhz is not None else ""
        reasons.append(
            f"CPU clock is throttled at {cur_mhz} MHz{max_str} "
            f"(requires > {min_cpu_mhz} MHz to avoid MediaPipe latency spikes and Gate 7 drops)."
        )

    return HostPowerPerfStatus(
        platform_name=plat,
        power_online=power_online,
        cpu_current_clock_mhz=cur_mhz,
        cpu_max_clock_mhz=max_mhz,
        is_ok=(len(reasons) == 0),
        failure_reasons=tuple(reasons),
        query_error=None,
    )


def format_preflight_message(
    status: HostPowerPerfStatus,
    min_cpu_mhz: int = DEFAULT_MIN_CPU_CLOCK_MHZ,
) -> str:
    """Format an operator-facing summary or fail-fast remediation message."""
    if status.platform_name != "Windows":
        return (
            f"[AC-PERF PREFLIGHT] Skipped Windows WMI power/CPU check on non-Windows platform "
            f"({status.platform_name})."
        )

    if status.is_ok:
        pwr_str = (
            "True (AC)"
            if status.power_online is True
            else "N/A (no battery sensor)"
        )
        max_str = f" / max {status.cpu_max_clock_mhz} MHz" if status.cpu_max_clock_mhz else ""
        return (
            f"[AC-PERF PREFLIGHT PASS] PowerOnline={pwr_str}, "
            f"CurrentClockSpeed={status.cpu_current_clock_mhz} MHz{max_str} (> {min_cpu_mhz} MHz)."
        )

    lines = [
        "=" * 74,
        "[AC-PERF PREFLIGHT BLOCKED] --require-ac-perf hardware guard failed.",
        "Camera capture and session recording were NOT started.",
        "-" * 74,
        f"  Observed PowerOnline       : {status.power_online}",
        f"  Observed CurrentClockSpeed : {status.cpu_current_clock_mhz} MHz"
        + (f" (MaxClockSpeed: {status.cpu_max_clock_mhz} MHz)" if status.cpu_max_clock_mhz else ""),
        "  Failed Checks:",
    ]
    for reason in status.failure_reasons:
        lines.append(f"    - {reason}")
    lines.extend(
        [
            "-" * 74,
            "  Remediation Steps:",
            "    1. Connect the AC power adapter firmly (confirm PowerOnline=True).",
            "    2. Set Windows Power Mode to 'Best Performance' (Settings -> System -> Power & battery)",
            "       or run: powercfg /setactive SCHEME_MIN",
            "    3. Re-verify hardware state in PowerShell before relaunching:",
            '       powershell -Command "(Get-CimInstance -Namespace root\\wmi -ClassName BatteryStatus).PowerOnline; (Get-CimInstance Win32_Processor).CurrentClockSpeed"',
            f"       (Confirm True and > {min_cpu_mhz} MHz; wait ~5s after plugging in AC for clock unlock.)",
            "    4. Omit --require-ac-perf only for casual non-benchmark runs.",
            "=" * 74,
        ]
    )
    return "\n".join(lines)


def enforce_ac_perf_preflight(
    min_cpu_mhz: int = DEFAULT_MIN_CPU_CLOCK_MHZ,
    timeout_s: float = 4.0,
    platform_name: Optional[str] = None,
    runner: Optional[Callable[..., Any]] = None,
) -> Tuple[bool, HostPowerPerfStatus, str]:
    """Run opt-in AC power & CPU clock preflight guard and return ``(ok, status, message)``."""
    status = query_windows_power_perf(
        min_cpu_mhz=min_cpu_mhz,
        timeout_s=timeout_s,
        platform_name=platform_name,
        runner=runner,
    )
    msg = format_preflight_message(status, min_cpu_mhz=min_cpu_mhz)
    return status.is_ok, status, msg
