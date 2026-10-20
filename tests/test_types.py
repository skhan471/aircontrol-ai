"""Unit tests for typed models, landmark structures, and timestamp metrics."""

import numpy as np
import pytest
from aircontrol.core.types import (
    ControlState,
    FramePacket,
    HandLandmarks,
    LANDMARK_NAMES,
    LandmarkPacket,
    LandmarkPoint,
    LatencyMetrics,
    Point2D,
    Point3D,
)


def test_point2d_to_pixel():
    p = Point2D(0.5, 0.25)
    px, py = p.to_pixel(640, 480)
    assert px == 320
    assert py == 120


def test_landmark_point_properties():
    lm = LandmarkPoint(index=8, name="INDEX_FINGER_TIP", x=0.4, y=0.6, z=-0.05)
    assert lm.point2d == Point2D(0.4, 0.6)
    assert lm.point3d == Point3D(0.4, 0.6, -0.05)
    assert lm.visibility is None
    assert lm.presence is None


def test_hand_landmarks_validation():
    # Valid hand requires exactly 21 landmarks
    valid_lms = [
        LandmarkPoint(index=i, name=LANDMARK_NAMES[i], x=0.1, y=0.1, z=0.0) for i in range(21)
    ]
    hand = HandLandmarks(handedness="Right", score=0.95, landmarks=valid_lms)
    assert hand.wrist.index == 0
    assert hand.thumb_tip.index == 4
    assert hand.index_mcp.index == 5
    assert hand.index_tip.index == 8
    assert hand.middle_mcp.index == 9

    # Invalid landmark count must raise ValueError
    with pytest.raises(ValueError):
        HandLandmarks(handedness="Right", score=0.95, landmarks=valid_lms[:15])


def test_palm_scale_calculation():
    # Wrist at (0.2, 0.2) and Middle MCP at (0.2, 0.5) => distance = 0.3
    lms = [LandmarkPoint(index=i, name=LANDMARK_NAMES[i], x=0.0, y=0.0, z=0.0) for i in range(21)]
    lms[0] = LandmarkPoint(index=0, name="WRIST", x=0.2, y=0.2, z=0.0)
    lms[9] = LandmarkPoint(index=9, name="MIDDLE_FINGER_MCP", x=0.2, y=0.5, z=0.0)
    hand = HandLandmarks(handedness="Right", score=0.99, landmarks=lms)
    assert pytest.approx(hand.palm_scale, rel=1e-5) == 0.3


def test_packet_latency_measurements():
    # Test FramePacket duration
    frame_img = np.zeros((100, 100, 3), dtype=np.uint8)
    t_start = 1_000_000_000  # 1.0s
    t_end = 1_015_000_000    # 1.015s (15 ms)
    frame_packet = FramePacket(
        frame_id=1,
        image=frame_img,
        width=100,
        height=100,
        t_capture_start_ns=t_start,
        t_capture_end_ns=t_end,
    )
    assert pytest.approx(frame_packet.capture_duration_ms, rel=1e-3) == 15.0

    # Test LandmarkPacket latency breakdown
    t_inf_start = 1_020_000_000  # 5 ms queue transit
    t_inf_end = 1_045_000_000    # 25 ms inference
    landmark_packet = LandmarkPacket(
        frame_id=1,
        image=frame_img,
        width=100,
        height=100,
        hands=[],
        t_capture_start_ns=t_start,
        t_capture_end_ns=t_end,
        t_infer_start_ns=t_inf_start,
        t_infer_end_ns=t_inf_end,
    )
    assert pytest.approx(landmark_packet.capture_latency_ms, rel=1e-3) == 15.0
    assert pytest.approx(landmark_packet.queue_transit_ms, rel=1e-3) == 5.0
    assert pytest.approx(landmark_packet.inference_latency_ms, rel=1e-3) == 25.0
    assert pytest.approx(landmark_packet.software_pipeline_latency_ms, rel=1e-3) == 30.0  # from cap_end to infer_end
    assert pytest.approx(landmark_packet.total_latency_ms, rel=1e-3) == 30.0
    assert landmark_packet.has_hand is False


def test_control_state_enum():
    assert ControlState.DISABLED.value == "DISABLED"
    assert ControlState.ACTIVE_CONTROL.value == "ACTIVE_CONTROL"
    assert ControlState.EMERGENCY_STOP.value == "EMERGENCY_STOP"
    assert ControlState.SUSPENDED.value == "SUSPENDED"
