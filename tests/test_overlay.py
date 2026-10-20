"""Unit tests for landmark rendering and telemetry HUD overlay."""

import numpy as np
from aircontrol.core.types import (
    ControlState,
    HandLandmarks,
    LANDMARK_NAMES,
    LandmarkPacket,
    LandmarkPoint,
    LatencyMetrics,
)
from aircontrol.vision.overlay import draw_landmarks_on_image, draw_telemetry_hud


def test_draw_landmarks_on_image():
    # Create black 640x480 test image
    img = np.zeros((480, 640, 3), dtype=np.uint8)
    lms = [
        LandmarkPoint(index=i, name=LANDMARK_NAMES[i], x=0.5, y=0.5, z=0.0) for i in range(21)
    ]
    # Set thumb tip and index tip
    lms[4] = LandmarkPoint(index=4, name="THUMB_TIP", x=0.45, y=0.45, z=0.0)
    lms[8] = LandmarkPoint(index=8, name="INDEX_FINGER_TIP", x=0.48, y=0.45, z=0.0)
    hand = HandLandmarks(handedness="Right", score=0.99, landmarks=lms)

    annotated = draw_landmarks_on_image(img, [hand])
    assert annotated.shape == img.shape
    # Ensure drawing modified the image (non-zero pixels present)
    assert np.sum(annotated) > 0


def test_draw_telemetry_hud():
    img = np.zeros((480, 640, 3), dtype=np.uint8)
    metrics = LatencyMetrics(
        fps=32.5,
        capture_median_ms=8.2,
        capture_p95_ms=11.0,
        inference_median_ms=21.4,
        inference_p95_ms=26.0,
        total_median_ms=29.6,
        total_p95_ms=35.0,
        frames_processed=150,
        frames_dropped=2,
    )
    hud_img = draw_telemetry_hud(
        img,
        metrics=metrics,
        control_state=ControlState.DISABLED,
    )
    assert hud_img.shape == img.shape
    assert np.sum(hud_img) > 0

    # Ensure robust handling with None inputs
    hud_none = draw_telemetry_hud(img, metrics=None, control_state=ControlState.EMERGENCY_STOP, packet=None)
    assert hud_none.shape == img.shape
    assert np.sum(hud_none) > 0
