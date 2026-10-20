"""Unit tests for HandLandmarkDetector and landmark extraction."""

import time
import numpy as np
from aircontrol.core.config import TrackingConfig
from aircontrol.core.types import FramePacket
from aircontrol.vision.detector import HandLandmarkDetector


def test_detector_initialization():
    detector = HandLandmarkDetector(TrackingConfig())
    assert detector.backend_type in ("solutions", "tasks", "mock")
    detector.close()


def test_detector_detect_on_frame():
    detector = HandLandmarkDetector(TrackingConfig())
    img = np.zeros((480, 640, 3), dtype=np.uint8)
    t_now = time.perf_counter_ns()
    packet = FramePacket(
        frame_id=42,
        image=img,
        width=640,
        height=480,
        t_capture_start_ns=t_now - 10_000_000,
        t_capture_end_ns=t_now,
    )

    result = detector.detect(packet)
    assert result.frame_id == 42
    assert result.width == 640
    assert result.height == 480
    assert result.t_infer_end_ns >= result.t_infer_start_ns
    assert result.inference_latency_ms >= 0.0

    # If backend is mock/synthetic, hands should be present and valid
    if detector.backend_type == "mock":
        assert result.has_hand is True
        hand = result.primary_hand
        assert hand is not None
        assert len(hand.landmarks) == 21
        assert hand.palm_scale > 0.0

    detector.close()


def test_safe_float_opt():
    from aircontrol.vision.detector import _safe_float_opt
    assert _safe_float_opt(None) is None
    assert _safe_float_opt("0.85") == 0.85
    assert _safe_float_opt(0.92) == 0.92
    assert _safe_float_opt("invalid") is None


def test_detector_none_visibility_regression():
    """Regression test: Ensure landmarks with None visibility/presence do not raise TypeError."""
    from unittest.mock import MagicMock
    from aircontrol.core.types import FramePacket
    detector = HandLandmarkDetector(TrackingConfig())

    # Create mock landmark with None visibility and presence (replicating MediaPipe Tasks behavior)
    class MockNormalizedLandmark:
        def __init__(self, x=0.5, y=0.5, z=0.0):
            self.x = x
            self.y = y
            self.z = z
            self.visibility = None
            self.presence = None

    class MockCategory:
        category_name = "Right"
        score = 0.95

    mock_result = MagicMock()
    mock_result.hand_landmarks = [[MockNormalizedLandmark() for _ in range(21)]]
    mock_result.handedness = [[MockCategory()]]
    mock_result.hand_world_landmarks = []

    # Inject mock detector result
    detector._backend_type = "tasks"
    detector._mp_detector = MagicMock()
    detector._mp_detector.detect.return_value = mock_result

    frame_packet = FramePacket(
        frame_id=1,
        image=np.zeros((480, 640, 3), dtype=np.uint8),
        width=640,
        height=480,
        t_capture_start_ns=0,
        t_capture_end_ns=1000,
    )

    # Must execute without TypeError
    packet = detector.detect(frame_packet)
    assert packet.has_hand is True
    hand = packet.primary_hand
    assert hand is not None
    assert len(hand.landmarks) == 21
    # Verify visibility and presence are preserved as None without inventing confidence
    for lm in hand.landmarks:
        assert lm.visibility is None
        assert lm.presence is None

    detector.close()
