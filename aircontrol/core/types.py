"""Typed data models and transfer structures for AirControl AI."""

from __future__ import annotations

import enum
from dataclasses import dataclass
from typing import List, Optional, Tuple
import numpy as np


class ControlState(enum.Enum):
    """Safety and operational states for AirControl AI system."""
    DISABLED = "DISABLED"                # Safe boot default: tracking and vision run, 0 OS actions
    MONITORING_ONLY = "MONITORING_ONLY"  # Telemetry active, UI preview active, OS actions suppressed
    ACTIVE_CONTROL = "ACTIVE_CONTROL"    # User armed: full gesture-to-action dispatch active
    SUSPENDED = "SUSPENDED"              # Tracking lost: buttons released, coordinates frozen
    EMERGENCY_STOP = "EMERGENCY_STOP"    # Panic halt: all actions cleared, requires manual reset


@dataclass(frozen=True)
class Point2D:
    """Normalized 2D point [0.0, 1.0]."""
    x: float
    y: float

    def to_pixel(self, width: int, height: int) -> Tuple[int, int]:
        """Convert normalized coordinates to integer pixel coordinates."""
        return int(self.x * width), int(self.y * height)


@dataclass(frozen=True)
class Point3D:
    """Normalized or metric 3D point."""
    x: float
    y: float
    z: float

    def to_tuple(self) -> Tuple[float, float, float]:
        return (self.x, self.y, self.z)


@dataclass(frozen=True)
class LandmarkPoint:
    """A single detected hand landmark with MediaPipe metadata."""
    index: int                          # 0 to 20
    name: str                           # e.g., 'INDEX_FINGER_TIP'
    x: float                            # Normalized [0.0, 1.0]
    y: float                            # Normalized [0.0, 1.0]
    z: float = 0.0                      # Depth relative to wrist
    visibility: Optional[float] = None # Visibility confidence [0.0, 1.0] if available
    presence: Optional[float] = None   # Presence confidence [0.0, 1.0] if available

    @property
    def point2d(self) -> Point2D:
        return Point2D(self.x, self.y)

    @property
    def point3d(self) -> Point3D:
        return Point3D(self.x, self.y, self.z)


# Canonical 21 landmark names defined by MediaPipe Hand model
LANDMARK_NAMES: Tuple[str, ...] = (
    "WRIST",                   # 0
    "THUMB_CMC",               # 1
    "THUMB_MCP",               # 2
    "THUMB_IP",                # 3
    "THUMB_TIP",               # 4
    "INDEX_FINGER_MCP",        # 5
    "INDEX_FINGER_PIP",        # 6
    "INDEX_FINGER_DIP",        # 7
    "INDEX_FINGER_TIP",        # 8
    "MIDDLE_FINGER_MCP",       # 9
    "MIDDLE_FINGER_PIP",       # 10
    "MIDDLE_FINGER_DIP",       # 11
    "MIDDLE_FINGER_TIP",       # 12
    "RING_FINGER_MCP",         # 13
    "RING_FINGER_PIP",         # 14
    "RING_FINGER_DIP",         # 15
    "RING_FINGER_TIP",         # 16
    "PINKY_MCP",               # 17
    "PINKY_PIP",               # 18
    "PINKY_DIP",               # 19
    "PINKY_TIP",               # 20
)

# Standard skeletal graph connectivity for rendering 21 landmarks
HAND_CONNECTIONS: Tuple[Tuple[int, int], ...] = (
    # Palm
    (0, 1), (1, 2), (2, 3), (3, 4),        # Thumb
    (0, 5), (5, 6), (6, 7), (7, 8),        # Index
    (5, 9), (9, 10), (10, 11), (11, 12),    # Middle
    (9, 13), (13, 14), (14, 15), (15, 16), # Ring
    (13, 17), (17, 18), (18, 19), (19, 20),# Pinky
    (0, 17),                                # Palm base to pinky
)


@dataclass
class HandLandmarks:
    """Complete representation of a single hand's detected landmarks."""
    handedness: str                                 # "Left" or "Right"
    score: float                                    # Detection/classification confidence [0.0, 1.0]
    landmarks: List[LandmarkPoint]                  # 21 normalized landmarks
    world_landmarks: Optional[List[Point3D]] = None # Metric 3D landmarks (meters)

    def __post_init__(self):
        if len(self.landmarks) != 21:
            raise ValueError(f"HandLandmarks must have exactly 21 landmarks, got {len(self.landmarks)}")

    def get_landmark(self, index: int) -> LandmarkPoint:
        return self.landmarks[index]

    @property
    def wrist(self) -> LandmarkPoint:
        return self.landmarks[0]

    @property
    def thumb_tip(self) -> LandmarkPoint:
        return self.landmarks[4]

    @property
    def index_mcp(self) -> LandmarkPoint:
        return self.landmarks[5]

    @property
    def index_tip(self) -> LandmarkPoint:
        return self.landmarks[8]

    @property
    def middle_mcp(self) -> LandmarkPoint:
        return self.landmarks[9]

    @property
    def palm_scale(self) -> float:
        """Euclidean distance between Wrist (0) and Middle MCP (9)."""
        w = self.landmarks[0]
        m = self.landmarks[9]
        return float(np.sqrt((w.x - m.x)**2 + (w.y - m.y)**2))


@dataclass
class FramePacket:
    """Captured frame data with high-resolution monotonic timestamps."""
    frame_id: int
    image: np.ndarray                      # Raw BGR/RGB image array
    width: int
    height: int
    t_capture_start_ns: int                # Monotonic nanoseconds before read()
    t_capture_end_ns: int                  # Monotonic nanoseconds after read()

    @property
    def capture_duration_ms(self) -> float:
        return (self.t_capture_end_ns - self.t_capture_start_ns) / 1_000_000.0


@dataclass
class LandmarkPacket:
    """Results of hand landmark inference with full stage timestamp telemetry."""
    frame_id: int
    image: np.ndarray                      # Visual frame for rendering/overlay
    width: int
    height: int
    hands: List[HandLandmarks]             # Detected hands (empty if no hands)
    t_capture_start_ns: int
    t_capture_end_ns: int
    t_infer_start_ns: int
    t_infer_end_ns: int

    @property
    def has_hand(self) -> bool:
        return len(self.hands) > 0

    @property
    def primary_hand(self) -> Optional[HandLandmarks]:
        return self.hands[0] if self.hands else None

    @property
    def capture_latency_ms(self) -> float:
        """Hardware read wait and frame transfer duration."""
        return (self.t_capture_end_ns - self.t_capture_start_ns) / 1_000_000.0

    @property
    def queue_transit_ms(self) -> float:
        """Buffer latency: time between camera read completion and inference start."""
        return (self.t_infer_start_ns - self.t_capture_end_ns) / 1_000_000.0

    @property
    def queue_wait_ms(self) -> float:
        """Canonical queue wait time between frame capture completion and inference start."""
        return (self.t_infer_start_ns - self.t_capture_end_ns) / 1_000_000.0

    @property
    def inference_latency_ms(self) -> float:
        """Inference execution duration."""
        return (self.t_infer_end_ns - self.t_infer_start_ns) / 1_000_000.0

    @property
    def software_pipeline_latency_ms(self) -> float:
        """Software pipeline latency from frame read completion to inference completion.
        Note: Software timestamps cannot capture camera exposure or USB physical bus transfer delay.
        """
        return (self.t_infer_end_ns - self.t_capture_end_ns) / 1_000_000.0

    @property
    def total_latency_ms(self) -> float:
        """Alias for software_pipeline_latency_ms."""
        return self.software_pipeline_latency_ms


@dataclass
class LatencyMetrics:
    """Rolling window aggregation of pipeline latency and throughput."""
    fps: float = 0.0
    capture_fps: float = 0.0
    capture_median_ms: float = 0.0
    capture_p95_ms: float = 0.0
    queue_wait_median_ms: float = 0.0
    queue_wait_p95_ms: float = 0.0
    inference_median_ms: float = 0.0
    inference_p95_ms: float = 0.0
    total_median_ms: float = 0.0
    total_p95_ms: float = 0.0
    pipeline_median_ms: float = 0.0
    pipeline_p95_ms: float = 0.0
    loop_median_ms: float = 0.0
    loop_p95_ms: float = 0.0
    frames_processed: int = 0
    frames_dropped: int = 0
