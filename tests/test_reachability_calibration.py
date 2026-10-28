"""Unit and regression tests for 9-point reachability calibration tool (Milestone 4.4.2)."""

import json
from pathlib import Path
import time
import pytest

from aircontrol.core.config import AppConfig
from aircontrol.core.types import FramePacket, HandLandmarks, LandmarkPacket, LandmarkPoint
from aircontrol.control.mapping import CoordinateMapper
from aircontrol.evaluation.calibration import (
    CALIBRATION_SCHEMA_VERSION,
    CalibrationResult,
    NINE_POINT_GRID,
    ReachabilityCalibrator,
)
from aircontrol.gestures.pinch import PinchDetector, PinchEvent
from scripts.calibrate_reachability import (
    process_calibration_frame,
    run_live_calibration,
    run_session_trace_calibration,
    run_synthetic_calibration,
)
from scripts.evaluate_ablation import make_synthetic_packet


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


class MockCaptureDevice:
    """Mock OpenCV VideoCapture for headless end-to-end calibration tests."""

    def __init__(self, width: int = 640, height: int = 480, max_frames: int = 200):
        self.width = width
        self.height = height
        self.max_frames = max_frames
        self.frame_count = 0
        self.release_called = False
        self._opened = True

    def isOpened(self) -> bool:
        return self._opened and not self.release_called

    def get(self, prop_id: int) -> float:
        import cv2
        if prop_id == cv2.CAP_PROP_FRAME_WIDTH:
            return float(self.width)
        elif prop_id == cv2.CAP_PROP_FRAME_HEIGHT:
            return float(self.height)
        return 0.0

    def set(self, prop_id: int, val: float) -> bool:
        return True

    def read(self):
        if self.frame_count >= self.max_frames or self.release_called:
            return False, None
        self.frame_count += 1
        time.sleep(0.005)
        import numpy as np
        frame = np.zeros((self.height, self.width, 3), dtype=np.uint8)
        return True, frame

    def release(self) -> None:
        self.release_called = True
        self._opened = False


def test_process_calibration_frame_with_valid_21_landmarks():
    """Verify that process_calibration_frame correctly maps 21-landmark hand through production interfaces."""
    app_config = AppConfig().apply_preset("m4_calibrated")
    mapper = CoordinateMapper.from_config(app_config.mapping, screen_size=(1920, 1080))
    pinch_detector = PinchDetector(
        press_threshold=app_config.gesture.press_threshold,
        release_threshold=app_config.gesture.release_threshold,
    )
    calibrator = ReachabilityCalibrator(
        screen_size=(1920, 1080),
        preset_name="m4_calibrated",
        target_width_px=64.0,
        dwell_confirm_s=0.2,
    )

    # First target is CENTER at screen (960, 540)
    pt0 = calibrator.current_point
    assert pt0 is not None
    assert pt0.name == "CENTER"

    # Invert (960, 540) to camera landmark space
    cam_x, cam_y = mapper.screen_to_anchor_norm(960, 540)

    # make_synthetic_packet offsets INDEX_MCP by -0.02 relative to anchor_x
    pkt = make_synthetic_packet(
        frame_id=1,
        anchor_x=cam_x + 0.02,
        anchor_y=cam_y,
        pinch_dist=0.50,
        has_hand=True,
        timestamp_ns=1_000_000_000,
    )

    # Process frame
    info, cursor_pos, has_hand, cam_anchor_norm, is_pinch = process_calibration_frame(
        packet=pkt,
        timestamp_s=1.0,
        mapper=mapper,
        pinch_detector=pinch_detector,
        calibrator=calibrator,
        manual_confirm=False,
    )

    assert has_hand is True
    assert cam_anchor_norm is not None
    assert cursor_pos == (960, 540)
    assert info["is_inside"] is True
    assert info["dist_px"] == 0.0
    assert is_pinch is False
    assert info["point_name"] == "CENTER"


def test_process_calibration_frame_manual_and_pinch_confirmation():
    """Verify target confirmation via Space key (manual) and pinch closure."""
    app_config = AppConfig().apply_preset("m4_calibrated")
    mapper = CoordinateMapper.from_config(app_config.mapping, screen_size=(1920, 1080))
    pinch_detector = PinchDetector(press_threshold=0.32, release_threshold=0.40)
    calibrator = ReachabilityCalibrator(screen_size=(1920, 1080), preset_name="m4_calibrated", target_width_px=64.0)

    # 1. Manual confirm first point (CENTER)
    cam_x, cam_y = mapper.screen_to_anchor_norm(960, 540)
    pkt0 = make_synthetic_packet(1, cam_x + 0.02, cam_y, pinch_dist=0.50, has_hand=True, timestamp_ns=1_000_000_000)

    info, cursor_pos, has_hand, cam_anchor, is_pinch = process_calibration_frame(
        packet=pkt0,
        timestamp_s=1.0,
        mapper=mapper,
        pinch_detector=pinch_detector,
        calibrator=calibrator,
        manual_confirm=True,  # Operator pressed Space
    )
    assert calibrator.points[0].status == "REACHABLE"
    assert calibrator.points[0].confirmation_method == "MANUAL"
    assert calibrator.current_idx == 1

    # 2. Pinch confirm second point (TOP_CENTER at 960, 65)
    pt1 = calibrator.current_point
    assert pt1 is not None
    tx1, ty1 = pt1.screen_pos
    cam_x1, cam_y1 = mapper.screen_to_anchor_norm(tx1, ty1)

    # First frame open hand at target
    pkt_open = make_synthetic_packet(2, cam_x1 + 0.02, cam_y1, pinch_dist=0.50, has_hand=True, timestamp_ns=1_033_000_000)
    process_calibration_frame(pkt_open, 1.033, mapper, pinch_detector, calibrator)

    # Second frame pinch closed (dist=0.10 < 0.32)
    pkt_pinch = make_synthetic_packet(3, cam_x1 + 0.02, cam_y1, pinch_dist=0.10, has_hand=True, timestamp_ns=1_066_000_000)
    info_p, _, _, _, is_p = process_calibration_frame(pkt_pinch, 1.066, mapper, pinch_detector, calibrator)

    assert is_p is True
    assert pt1.status == "REACHABLE"
    assert pt1.confirmation_method == "PINCH"
    assert calibrator.current_idx == 2


def test_mocked_end_to_end_live_calibration_execution_and_clean_shutdown(tmp_path: Path):
    """Verify complete end-to-end live calibration execution with mocked capture and detector."""
    out_json = tmp_path / "live_calibration_result.json"
    mock_cap = MockCaptureDevice(width=640, height=480, max_frames=120)

    app_config = AppConfig().apply_preset("m4_calibrated")
    mapper = CoordinateMapper.from_config(app_config.mapping, screen_size=(1920, 1080))

    class GuidedDetector:
        """Mock detector that positions hand at the active calibration target."""
        def __init__(self, mapper_ref, calibrator_holder):
            self.mapper = mapper_ref
            self.calibrator_holder = calibrator_holder
            self.call_count = 0

        def detect(self, packet: FramePacket) -> LandmarkPacket:
            self.call_count += 1
            calib = self.calibrator_holder["calibrator"]
            pt = calib.current_point if calib else None
            if pt is not None:
                tx, ty = pt.screen_pos
                nx, ny = self.mapper.screen_to_anchor_norm(tx, ty)
                return make_synthetic_packet(
                    frame_id=packet.frame_id,
                    anchor_x=nx + 0.02,
                    anchor_y=ny,
                    pinch_dist=0.50,
                    has_hand=True,
                    timestamp_ns=packet.t_capture_end_ns,
                )
            return make_synthetic_packet(packet.frame_id, 0.50, 0.50, pinch_dist=0.50, has_hand=True)

    holder = {"calibrator": None}
    guided_det = GuidedDetector(mapper, holder)

    # Run live calibration in headless mode
    calib_instance = ReachabilityCalibrator(
        screen_size=(1920, 1080),
        preset_name="m4_calibrated",
        target_width_px=64.0,
        dwell_confirm_s=0.01,  # Fast dwell for testing
        timeout_per_point_s=2.0,
    )
    holder["calibrator"] = calib_instance

    res = run_live_calibration(
        preset_name="m4_calibrated",
        screen_size=(1920, 1080),
        dwell_confirm_s=0.01,
        timeout_per_point_s=2.0,
        output_path=out_json,
        capture_device=mock_cap,
        detector_override=guided_det,
        calibrator_override=calib_instance,
        headless=True,
    )

    # 1. Clean shutdown verified
    assert mock_cap.release_called is True

    # 2. Results validity
    assert res.points_total == 9
    assert res.points_reachable == 9
    assert res.reachability_ratio == 1.0
    assert res.is_valid is True
    assert res.camera_resolution == (640, 480)
    assert res.calibration_version == CALIBRATION_SCHEMA_VERSION

    # 3. Serialized JSON output matches schema
    assert out_json.is_file()
    saved_data = json.loads(out_json.read_text(encoding="utf-8"))
    assert saved_data["calibration_version"] == "1.0.0"
    assert saved_data["is_valid"] is True
    assert saved_data["camera_resolution"] == [640, 480]
    assert saved_data["screen_size"] == [1920, 1080]
    assert saved_data["points_reachable"] == 9

