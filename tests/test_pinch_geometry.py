"""Tests for PinchDetector geometry: 3D metric world landmarks, 2D pixel fallback,
aspect ratio invariance, degenerate scale rejection, and 3D rotation invariance.
"""

from __future__ import annotations

import math
import numpy as np
import pytest

from aircontrol.core.types import (
    HandLandmarks,
    LANDMARK_NAMES,
    LandmarkPoint,
)
from aircontrol.gestures.pinch import PinchDetector


def make_landmarks(
    use_world_3d: bool = False,
    thumb_tip: tuple[float, float, float] = (0.5, 0.5, 0.0),
    index_tip: tuple[float, float, float] = (0.5, 0.53, 0.0),
    wrist: tuple[float, float, float] = (0.5, 0.8, 0.0),
    index_mcp: tuple[float, float, float] = (0.5, 0.5, 0.0),
) -> HandLandmarks:
    """Helper creating hand with optional 3D world landmarks."""
    lms = [LandmarkPoint(index=i, name=LANDMARK_NAMES[i], x=0.5, y=0.5, z=0.0) for i in range(21)]
    lms[0] = LandmarkPoint(index=0, name="WRIST", x=wrist[0], y=wrist[1], z=wrist[2])
    lms[4] = LandmarkPoint(index=4, name="THUMB_TIP", x=thumb_tip[0], y=thumb_tip[1], z=thumb_tip[2])
    lms[5] = LandmarkPoint(index=5, name="INDEX_FINGER_MCP", x=index_mcp[0], y=index_mcp[1], z=index_mcp[2])
    lms[8] = LandmarkPoint(index=8, name="INDEX_FINGER_TIP", x=index_tip[0], y=index_tip[1], z=index_tip[2])

    world_lms = None
    if use_world_3d:
        world_lms = [LandmarkPoint(index=i, name=LANDMARK_NAMES[i], x=0.0, y=0.0, z=0.0) for i in range(21)]
        world_lms[0] = LandmarkPoint(index=0, name="WRIST", x=wrist[0], y=wrist[1], z=wrist[2])
        world_lms[4] = LandmarkPoint(index=4, name="THUMB_TIP", x=thumb_tip[0], y=thumb_tip[1], z=thumb_tip[2])
        world_lms[5] = LandmarkPoint(index=5, name="INDEX_FINGER_MCP", x=index_mcp[0], y=index_mcp[1], z=index_mcp[2])
        world_lms[8] = LandmarkPoint(index=8, name="INDEX_FINGER_TIP", x=index_tip[0], y=index_tip[1], z=index_tip[2])

    return HandLandmarks(
        handedness="Right",
        score=0.99,
        landmarks=lms,
        world_landmarks=world_lms,
    )


class TestPinchCoordinateRepresentations:
    """Validates 3D world landmarks vs 2D pixel fallback."""

    def test_prefers_world_3d_when_available(self):
        detector = PinchDetector()
        hand = make_landmarks(
            use_world_3d=True,
            thumb_tip=(0.02, 0.05, 0.0),
            index_tip=(0.03, 0.05, 0.0),
            wrist=(0.0, -0.05, 0.0),
            index_mcp=(0.0, 0.05, 0.0),
        )

        evt, dist = detector.update(hand, image_width=640, image_height=480)
        assert detector.last_coordinate_representation == "world_3d"
        assert dist > 0.0

    def test_falls_back_to_pixel_2d_when_world_absent(self):
        detector = PinchDetector()
        hand = make_landmarks(
            use_world_3d=False,
            thumb_tip=(0.50, 0.50, 0.0),
            index_tip=(0.50, 0.53, 0.0),
        )

        evt, dist = detector.update(hand, image_width=640, image_height=480)
        assert detector.last_coordinate_representation == "pixel_2d"
        assert dist > 0.0

    def test_aspect_ratio_invariance_in_2d_fallback(self):
        """Converting normalized coordinates to pixel space ensures aspect ratio distortion does not warp distance."""
        detector = PinchDetector()

        # Thumb and index separated by dy = 0.03 in normalized coordinates
        hand = make_landmarks(
            use_world_3d=False,
            thumb_tip=(0.50, 0.50, 0.0),
            index_tip=(0.50, 0.53, 0.0),
            wrist=(0.50, 0.80, 0.0),
            index_mcp=(0.50, 0.50, 0.0),
        )

        # 4:3 aspect ratio (640x480)
        _, dist_43 = detector.update(hand, image_width=640, image_height=480)

        # 16:9 aspect ratio (1280x720) with identical physical palm proportions
        _, dist_169 = detector.update(hand, image_width=1280, image_height=720)

        # Both normalize pixel pinch distance by pixel palm scale:
        # dy_px = dy * H; palm_px = palm_dy * H.
        # Ratio = (dy * H) / (palm_dy * H) = dy / palm_dy, invariant under vertical scaling!
        assert math.isclose(dist_43, dist_169, rel_tol=1e-3)

    def test_degenerate_scale_rejection(self):
        """When wrist and index MCP coincide (scale <= 0), detector rejects division by zero safely."""
        detector = PinchDetector()
        # Palm scale is 0.0 (wrist == index_mcp)
        hand = make_landmarks(
            use_world_3d=False,
            thumb_tip=(0.5, 0.5, 0.0),
            index_tip=(0.5, 0.52, 0.0),
            wrist=(0.5, 0.5, 0.0),
            index_mcp=(0.5, 0.5, 0.0),
        )

        evt, dist = detector.update(hand, image_width=640, image_height=480)
        # Should return safe default distance 1.0 (unpinched) without throwing ZeroDivisionError
        assert dist == 1.0

    def test_3d_rigid_rotation_invariance(self):
        """Rotating 3D world landmarks rigidly in space preserves Euclidean distance exactly."""
        detector = PinchDetector()

        # Original unrotated 3D coordinates (metric meters)
        wrist = np.array([0.0, -0.08, 0.0])
        mcp = np.array([0.0, 0.02, 0.0])
        thumb = np.array([0.015, 0.03, 0.005])
        index = np.array([0.020, 0.03, 0.005])

        hand_orig = make_landmarks(
            use_world_3d=True,
            wrist=tuple(wrist),
            index_mcp=tuple(mcp),
            thumb_tip=tuple(thumb),
            index_tip=tuple(index),
        )
        _, dist_orig = detector.update(hand_orig)

        # Apply 3D rotation matrix (45 degrees yaw around Z + 30 degrees pitch around X)
        theta_z = math.radians(45.0)
        R_z = np.array([
            [math.cos(theta_z), -math.sin(theta_z), 0],
            [math.sin(theta_z), math.cos(theta_z), 0],
            [0, 0, 1],
        ])
        theta_x = math.radians(30.0)
        R_x = np.array([
            [1, 0, 0],
            [0, math.cos(theta_x), -math.sin(theta_x)],
            [0, math.sin(theta_x), math.cos(theta_x)],
        ])
        R = R_x @ R_z

        wrist_rot = R @ wrist
        mcp_rot = R @ mcp
        thumb_rot = R @ thumb
        index_rot = R @ index

        hand_rot = make_landmarks(
            use_world_3d=True,
            wrist=tuple(wrist_rot),
            index_mcp=tuple(mcp_rot),
            thumb_tip=tuple(thumb_rot),
            index_tip=tuple(index_rot),
        )
        _, dist_rot = detector.update(hand_rot)

        # Invariance assert: 3D Euclidean metric normalization is rotation invariant
        assert math.isclose(dist_orig, dist_rot, rel_tol=1e-5)
