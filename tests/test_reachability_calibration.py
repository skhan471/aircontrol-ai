"""Unit and regression tests for 9-point reachability calibration tool (Milestone 4.4.2)."""

import json
from pathlib import Path
import pytest

from aircontrol.evaluation.calibration import (
    CalibrationResult,
    NINE_POINT_GRID,
    ReachabilityCalibrator,
)
from scripts.calibrate_reachability import (
    run_session_trace_calibration,
    run_synthetic_calibration,
)


def test_reachability_calibrator_grid_structure():
    """Verify standard 9-point grid geometry and initial states."""
    calibrator = ReachabilityCalibrator(screen_size=(1920, 1080))
    assert len(calibrator.points) == 9
    assert len(NINE_POINT_GRID) == 9

    names = [p.name for p in calibrator.points]
    assert "CENTER" in names
    assert "TOP_LEFT" in names
    assert "BOTTOM_RIGHT" in names
    assert "MID_LEFT" in names

    assert calibrator.current_idx == 0
    assert not calibrator.is_finished
    assert calibrator.current_point.name == "CENTER"


def test_reachability_calibrator_dwell_and_pinch_confirmation():
    """Verify that both dwell and pinch confirm reachability and advance targets."""
    calibrator = ReachabilityCalibrator(
        screen_size=(1920, 1080),
        dwell_confirm_s=0.20,
    )

    t = 100.0
    # 1. First point (CENTER) confirmed via dwell
    pt0 = calibrator.current_point
    tx0, ty0 = pt0.screen_pos

    for _ in range(6):
        t += 0.05
        info = calibrator.step(
            timestamp_s=t,
            cursor_pos=(tx0, ty0),
            has_hand=True,
            camera_anchor_norm=(0.5, 0.5),
        )

    assert pt0.status == "REACHABLE"
    assert pt0.confirmation_method == "DWELL"
    assert calibrator.current_idx == 1

    # 2. Second point confirmed via pinch
    pt1 = calibrator.current_point
    tx1, ty1 = pt1.screen_pos
    t += 0.05
    calibrator.step(
        timestamp_s=t,
        cursor_pos=(tx1, ty1),
        has_hand=True,
        camera_anchor_norm=(0.5, 0.1),
        is_pinch_confirmed=True,
    )
    assert pt1.status == "REACHABLE"
    assert pt1.confirmation_method == "PINCH"
    assert calibrator.current_idx == 2


def test_reachability_calibrator_skip_and_timeout():
    """Verify that skip and timeout correctly mark unreached targets without crashing."""
    calibrator = ReachabilityCalibrator(
        screen_size=(1920, 1080),
        timeout_per_point_s=0.20,
    )

    # Skip first point
    pt0 = calibrator.current_point
    calibrator.skip_current_point(reason="OPERATOR_OUT_OF_BOUNDS")
    assert pt0.status == "SKIPPED"
    assert pt0.confirmation_method == "OPERATOR_OUT_OF_BOUNDS"
    assert calibrator.current_idx == 1

    # Timeout second point
    pt1 = calibrator.current_point
    t = 10.0
    calibrator.step(t, (0, 0), True, (0.0, 0.0))
    t += 0.25
    calibrator.step(t, (0, 0), True, (0.0, 0.0))
    assert pt1.status == "UNREACHABLE"
    assert calibrator.current_idx == 2


def test_synthetic_calibration_cli_execution(tmp_path: Path):
    """Verify deterministic synthetic calibration end-to-end execution and JSON output."""
    out_json = tmp_path / "reachability_test.json"
    result = run_synthetic_calibration(screen_size=(1920, 1080), output_path=out_json)

    assert result.points_reachable == 9
    assert result.reachability_ratio == 1.0
    assert result.points_unreachable == 0
    assert out_json.is_file()

    data = json.loads(out_json.read_text(encoding="utf-8"))
    assert data["points_reachable"] == 9
    assert data["preset"] == "m4_pinch_lock"
    assert len(data["point_results"]) == 9


def test_physical_session_reachability_audit():
    """Verify reachability evaluation against the preserved run2 physical session."""
    session_path = Path("logs/session_physical_m4_pinch_lock_A_run2.jsonl")
    if not session_path.is_file():
        pytest.skip("Physical pilot run2 recording not found.")

    res = run_session_trace_calibration(session_path=session_path, screen_size=(1920, 1080))
    # Assert physical reachability asymmetry identified in Milestone 4.4.2
    assert res.cursor_envelope_x[0] >= 500, f"Expected min X >= 500, got {res.cursor_envelope_x[0]}"
    assert res.cursor_envelope_x[1] >= 1900
    # Left targets must be unreachable due to physical boundary envelope
    unreachable_names = [p["name"] for p in res.point_results if p["status"] == "UNREACHABLE"]
    assert "MID_LEFT" in unreachable_names or "TOP_LEFT" in unreachable_names
    # Recommended horizontal calibration scale must be > 1.0
    assert res.recommended_scale_x > 1.0
