"""Pydantic-based configuration management for AirControl AI."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Literal, Optional
from pydantic import BaseModel, Field


class CameraConfig(BaseModel):
    """Camera acquisition settings."""
    device_index: int = Field(default=0, ge=-1, description="Webcam device index (-1 for synthetic)")
    width: int = Field(default=640, gt=0, description="Capture frame width")
    height: int = Field(default=480, gt=0, description="Capture frame height")
    target_fps: int = Field(default=30, gt=0, le=120, description="Target acquisition framerate")
    backend: Literal["DSHOW", "MSMF", "DEFAULT"] = Field(
        default="DSHOW", description="Capture backend API (DSHOW recommended for Windows)"
    )
    fourcc: str = Field(
        default="MJPG", description="Preferred camera FOURCC format applied before resolution/FPS negotiation"
    )
    buffer_size: int = Field(default=1, ge=1, le=5, description="OpenCV internal buffer size")
    queue_size: int = Field(default=3, ge=1, le=10, description="Pipeline frame queue size (drop-oldest jitter buffer)")
    exposure: Optional[float] = Field(default=None, description="Manual camera exposure setting (if supported)")


class TrackingConfig(BaseModel):
    """MediaPipe hand landmark tracking settings."""
    max_num_hands: int = Field(default=1, ge=1, le=4, description="Maximum hands to track simultaneously")
    min_detection_confidence: float = Field(
        default=0.5, ge=0.0, le=1.0, description="Minimum confidence for hand detection"
    )
    min_tracking_confidence: float = Field(
        default=0.5, ge=0.0, le=1.0, description="Minimum confidence for landmark tracking"
    )
    model_complexity: int = Field(default=1, ge=0, le=1, description="MediaPipe model complexity (0=Lite, 1=Full)")


PresetName = Literal[
    "m2_default",
    "baseline_raw",
    "m3_fixed",
    "m3_one_euro",
    "m3_pinch_aware",
    "m4_rule_intent",
    "m4_dwell",
    "m4_full",
    "m4_precision",
    "m4_pinch_lock",
    "m4_calibrated",
]


class FilterConfig(BaseModel):
    """Adaptive One Euro and Low-Pass smoothing filter settings."""
    filter_type: Literal["none", "fixed", "one_euro"] = Field(
        default="none", description="Filter algorithm: none (raw), fixed (low-pass), or one_euro (adaptive)"
    )
    fc_min: float = Field(default=1.0, gt=0.0, description="Minimum cutoff frequency at rest (Hz)")
    beta: float = Field(default=0.005, ge=0.0, description="Speed sensitivity coefficient")
    d_cutoff: float = Field(default=1.0, gt=0.0, description="Cutoff frequency for derivative calculation (Hz)")
    pinch_stabilization: bool = Field(
        default=False, description="Enable pinch-onset stabilization dampening"
    )
    max_gap_s: float = Field(
        default=0.25, gt=0.0, description="Maximum timestamp gap before resetting filter state (seconds)"
    )


class IntentConfig(BaseModel):
    """Temporal intent feature extraction and deterministic rule-based classifier settings."""
    press_threshold: float = Field(
        default=0.08, gt=0.0, description="Normalized pinch distance threshold to trigger candidate click"
    )
    release_threshold: float = Field(
        default=0.14, gt=0.0, description="Normalized pinch distance threshold to release click (hysteresis)"
    )
    dwell_time_ms: float = Field(
        default=80.0, ge=0.0, description="Required pinch hold time before click dispatch (ms)"
    )
    cooldown_ms: float = Field(
        default=150.0, ge=0.0, description="Post-click lockout time preventing double clicks (ms)"
    )
    drag_delay_ms: float = Field(
        default=250.0, ge=0.0, description="Pinch dwell duration before transitioning to drag (ms)"
    )
    enabled: bool = Field(
        default=False, description="Enable Milestone 4 temporal intent recognition layer"
    )
    window_ms: float = Field(
        default=300.0, gt=0.0, le=2000.0, description="Rolling observation window duration in milliseconds"
    )
    max_gap_s: float = Field(
        default=0.25, gt=0.0, description="Maximum timestamp gap before resetting feature window (seconds)"
    )
    stationary_speed_threshold_px_s: float = Field(
        default=45.0, gt=0.0, description="Instantaneous speed threshold for continuous stationary duration (px/s)"
    )
    moving_enter_speed_px_s: float = Field(
        default=65.0, gt=0.0, description="Hysteresis upper speed threshold to enter MOVING state (px/s)"
    )
    stationary_enter_speed_px_s: float = Field(
        default=40.0, gt=0.0, description="Hysteresis lower speed threshold to enter STATIONARY state (px/s)"
    )
    stationary_min_duration_ms: float = Field(
        default=80.0, ge=0.0, description="Minimum continuous stationary duration required for STATIONARY state (ms)"
    )
    gesture_pinch_rate_threshold_per_s: float = Field(
        default=0.55, gt=0.0, description="Absolute pinch-distance rate of change threshold for GESTURE_TRANSITION (1/s)"
    )
    gesture_pinch_proximity_threshold: float = Field(
        default=0.36, gt=0.0, description="Normalized pinch distance proximity threshold for GESTURE_TRANSITION"
    )
    min_state_duration_ms: float = Field(
        default=60.0, ge=0.0, description="Minimum state duration in milliseconds before non-priority transitions"
    )
    direction_change_angle_deg: float = Field(
        default=60.0, gt=0.0, le=180.0, description="Minimum turn angle in degrees to count as a direction change"
    )
    shadow_mode: bool = Field(
        default=False, description="Enable Candidate 3 learned intent in observation-only shadow mode (0% dispatch authority)"
    )
    shadow_model_path: str = Field(
        default="models/learned_intent_candidate3.json", description="Path to Candidate 3 model JSON for shadow mode"
    )
    shadow_expected_sha256: str = Field(
        default="90eff236320be5f5ae0caebdcb5bbec8e7b9d963c33a77db744e16f3ea4f7a60",
        description="Expected SHA-256 digest for shadow model",
    )
    mode: Literal["rule", "shadow", "learned_canary"] = Field(
        default="rule",
        description="Intent arbitration mode: 'rule' (default baseline), 'shadow' (observation-only), or 'learned_canary' (Phase 2 opt-in Safety-Veto + Active-Closing canary)",
    )
    canary_active_closing_rate_max: float = Field(
        default=-0.10,
        le=0.05,
        description="Maximum pinch_distance_rate_per_s required to confirm active finger closing for GESTURE_TRANSITION (negative = closing; default -0.10 1/s blocks static hover saturation)",
    )
    canary_transit_veto_enabled: bool = Field(
        default=True,
        description="Enable Candidate 3 high-confidence MOVING transit veto on rising-edge PINCH_DOWN",
    )
    canary_transit_veto_min_prob: float = Field(
        default=0.48,
        ge=0.0,
        le=1.0,
        description="Minimum P(MOVING) probability required for Candidate 3 MOVING transit veto",
    )
    canary_transit_veto_min_velocity_px_s: float = Field(
        default=400.0,
        ge=0.0,
        description="Minimum cursor velocity (px/s) required for Candidate 3 MOVING transit veto",
    )
    canary_max_latency_ms: float = Field(
        default=1.0,
        gt=0.0,
        description="Single-frame classifier latency ceiling (ms) above which canary fails closed to rule baseline",
    )
    canary_max_rolling_mean_latency_ms: float = Field(
        default=0.15,
        gt=0.0,
        description="Rolling 100-frame mean classifier latency ceiling (ms) above which canary fails closed to rule baseline",
    )


class DwellConfig(BaseModel):
    """Dwell-based target selection settings (Milestone 4 Step 3)."""
    enabled: bool = Field(
        default=False, description="Enable optional dwell-based selection"
    )
    dwell_duration_ms: float = Field(
        default=800.0, gt=0.0, le=5000.0, description="Stationary hold duration required to trigger a dwell click (ms)"
    )
    move_cancel_radius_px: float = Field(
        default=22.0, gt=0.0, description="Maximum allowed excursion from dwell anchor before cancelling dwell (px)"
    )
    rearm_distance_px: float = Field(
        default=45.0, gt=0.0, description="Minimum movement distance required after a click before another dwell timer can start (px)"
    )
    cooldown_ms: float = Field(
        default=250.0, ge=0.0, description="Post-click cooldown duration before rearming can start a new dwell timer (ms)"
    )
    max_stationary_speed_px_s: float = Field(
        default=55.0, gt=0.0, description="Maximum instantaneous cursor speed to initiate or sustain dwell when rule intent is disabled (px/s)"
    )
    require_stationary_intent: bool = Field(
        default=False, description="Require RuleBasedIntentClassifier state == STATIONARY to accumulate and complete dwell"
    )
    max_gap_s: float = Field(
        default=0.25, gt=0.0, description="Maximum monotonic timestamp gap before resetting pending dwell (seconds)"
    )


class GestureConfig(BaseModel):
    """Pinch and scroll gesture parameters including ablation preset flags."""
    press_threshold: float = Field(default=0.28, gt=0.0, description="Normalized pinch press threshold")
    release_threshold: float = Field(default=0.38, gt=0.0, description="Normalized pinch release threshold")
    latch_enabled: bool = Field(default=True, description="Enable pinch-onset target latching")
    latch_radius_px: int = Field(default=18, ge=0, description="Target latching deadzone radius in pixels")
    latch_timeout_s: float = Field(default=0.20, ge=0.0, description="Target latching timeout in seconds")
    hysteresis_enabled: bool = Field(default=True, description="Enable hysteresis band between press and release")
    rearm_enabled: bool = Field(default=True, description="Require finger separation before next click")
    scroll_threshold: float = Field(default=0.02, gt=0.0, description="Normalized vertical displacement threshold for scroll")
    pinch_lock_enabled: bool = Field(default=False, description="Enable pinch-onset coordinate locking to pre-pinch position")
    pinch_lock_history_s: float = Field(default=0.15, gt=0.0, description="Pre-pinch history lookback window in seconds")
    pinch_lock_radius_px: int = Field(default=30, ge=0, description="Pinch coordinate lock drag breakout radius in pixels")
    pinch_lock_timeout_s: float = Field(default=0.25, gt=0.0, description="Pinch coordinate lock timeout in seconds")


class SafetyConfig(BaseModel):
    """Safe startup, emergency stop, tracking grace, and auto-suspension settings."""
    safe_startup: bool = Field(
        default=True, description="Strictly disable desktop control at boot until user explicitly arms it"
    )
    auto_suspend_on_loss: bool = Field(
        default=True, description="Automatically release buttons and suspend control when hand tracking is lost"
    )
    tracking_loss_grace_ms: float = Field(
        default=150.0, ge=0.0, le=2000.0, description="Monotonic grace period before auto-suspension on tracking loss (ms)"
    )
    reacquisition_open_ms: float = Field(
        default=300.0, ge=0.0, le=2000.0, description="Continuous open hand duration required to rearm clicks after suspension (ms)"
    )
    tracking_loss_frame_threshold: int = Field(
        default=3, ge=1, le=30, description="Consecutive frames without hand (fallback metric)"
    )
    emergency_stop_hotkey: str = Field(
        default="Ctrl+Alt+Shift+Q", description="Global emergency stop keyboard shortcut"
    )


class MappingConfig(BaseModel):
    """Camera-to-screen coordinate mapping configuration."""
    anchor: Literal["INDEX_MCP", "INDEX_TIP", "MIDDLE_MCP", "WRIST", "PALM_CENTROID"] = Field(
        default="INDEX_MCP", description="Hand landmark anchor for cursor position"
    )
    active_margin_x: float = Field(default=0.15, ge=0.0, le=0.45, description="Horizontal active region margin")
    active_margin_y: float = Field(default=0.15, ge=0.0, le=0.45, description="Vertical active region margin")
    mirror_x: bool = Field(default=True, description="Mirror horizontal coordinate for natural interaction")
    mirror_y: bool = Field(default=False, description="Mirror vertical coordinate")
    precision_gain_enabled: bool = Field(default=False, description="Enable fine-movement velocity damping and screen calibration")
    fine_speed_threshold_px_s: float = Field(default=120.0, gt=0.0, description="Speed threshold for fine sub-pixel damping near targets (px/s)")
    fine_gain: float = Field(default=0.45, gt=0.0, le=1.0, description="Dampened cursor gain at low speeds near targets")
    ballistic_gain: float = Field(default=1.15, ge=1.0, description="Accelerated cursor gain during fast ballistic strokes")
    calibration_offset_x: float = Field(default=0.0, description="Normalized horizontal calibration offset")
    calibration_offset_y: float = Field(default=0.0, description="Normalized vertical calibration offset")
    calibration_scale_x: float = Field(default=1.0, gt=0.0, description="Horizontal calibration scale")
    calibration_scale_y: float = Field(default=1.0, gt=0.0, description="Vertical calibration scale")
    calibration_file: Optional[str] = Field(default=None, description="Path to active reachability calibration JSON")
    calibration_version: str = Field(default="1.0.0", description="Calibration schema version")
    calibration_valid: bool = Field(default=False, description="Whether calibration parameters are currently valid")
    calibration_invalidation_reason: Optional[str] = Field(default=None, description="Reason why calibration was invalidated or rejected")
    calibration_screen_width: Optional[int] = Field(default=None, description="Calibrated screen width")
    calibration_screen_height: Optional[int] = Field(default=None, description="Calibrated screen height")
    calibration_camera_width: Optional[int] = Field(default=None, description="Calibrated camera width")
    calibration_camera_height: Optional[int] = Field(default=None, description="Calibrated camera height")
    allow_partial_calibration: bool = Field(default=False, description="Allow partial reachability calibration for diagnostic runs (default: False, requires 9/9)")


# Backwards compatibility alias
SystemConfig = SafetyConfig


class AppConfig(BaseModel):
    """Master application configuration hierarchy with ablation preset support."""
    preset: PresetName = Field(
        default="m2_default", description="Active configuration preset"
    )
    camera: CameraConfig = Field(default_factory=CameraConfig)
    tracking: TrackingConfig = Field(default_factory=TrackingConfig)
    filters: FilterConfig = Field(default_factory=FilterConfig)
    intent: IntentConfig = Field(default_factory=IntentConfig)
    dwell: DwellConfig = Field(default_factory=DwellConfig)
    gesture: GestureConfig = Field(default_factory=GestureConfig)
    safety: SafetyConfig = Field(default_factory=SafetyConfig)
    mapping: MappingConfig = Field(default_factory=MappingConfig)

    @classmethod
    def from_preset(cls, preset_name: PresetName) -> AppConfig:
        """Create a new validated AppConfig with the specified ablation preset applied."""
        return cls().apply_preset(preset_name)

    def apply_preset(self, preset_name: PresetName) -> AppConfig:
        """Apply an ablation preset and return a newly validated AppConfig instance."""
        data = self.model_dump()
        data["preset"] = preset_name
        data["dwell"]["enabled"] = False
        data["dwell"]["require_stationary_intent"] = False
        data["intent"]["enabled"] = False

        if preset_name == "baseline_raw":
            data["mapping"]["anchor"] = "INDEX_TIP"
            data["gesture"]["latch_enabled"] = False
            data["gesture"]["hysteresis_enabled"] = False
            data["gesture"]["rearm_enabled"] = False
            data["gesture"]["press_threshold"] = 0.28
            data["gesture"]["release_threshold"] = 0.28  # Single threshold
            data["intent"]["press_threshold"] = 0.28
            data["intent"]["release_threshold"] = 0.28
            data["filters"]["filter_type"] = "none"
            data["filters"]["beta"] = 0.0
            data["filters"]["pinch_stabilization"] = False
        elif preset_name == "m2_default":
            data["mapping"]["anchor"] = "INDEX_MCP"
            data["gesture"]["latch_enabled"] = True
            data["gesture"]["hysteresis_enabled"] = True
            data["gesture"]["rearm_enabled"] = True
            data["gesture"]["press_threshold"] = 0.28
            data["gesture"]["release_threshold"] = 0.38
            data["intent"]["press_threshold"] = 0.28
            data["intent"]["release_threshold"] = 0.38
            data["filters"]["filter_type"] = "none"
            data["filters"]["beta"] = 0.005
            data["filters"]["pinch_stabilization"] = False
        elif preset_name == "m3_fixed":
            # Fixed-cutoff low-pass smoothing (controlled comparison with m3_one_euro)
            data["mapping"]["anchor"] = "INDEX_MCP"
            data["gesture"]["latch_enabled"] = False
            data["gesture"]["hysteresis_enabled"] = True
            data["gesture"]["rearm_enabled"] = True
            data["gesture"]["press_threshold"] = 0.28
            data["gesture"]["release_threshold"] = 0.38
            data["intent"]["press_threshold"] = 0.28
            data["intent"]["release_threshold"] = 0.38
            data["filters"]["filter_type"] = "fixed"
            data["filters"]["fc_min"] = 1.5
            data["filters"]["beta"] = 0.0
            data["filters"]["d_cutoff"] = 1.0
            data["filters"]["pinch_stabilization"] = False
        elif preset_name == "m3_one_euro":
            # Adaptive One Euro filtering without pinch-onset latching (isolates filter impact)
            data["mapping"]["anchor"] = "INDEX_MCP"
            data["gesture"]["latch_enabled"] = False
            data["gesture"]["hysteresis_enabled"] = True
            data["gesture"]["rearm_enabled"] = True
            data["gesture"]["press_threshold"] = 0.28
            data["gesture"]["release_threshold"] = 0.38
            data["intent"]["press_threshold"] = 0.28
            data["intent"]["release_threshold"] = 0.38
            data["filters"]["filter_type"] = "one_euro"
            data["filters"]["fc_min"] = 1.0
            data["filters"]["beta"] = 0.005
            data["filters"]["d_cutoff"] = 1.0
            data["filters"]["pinch_stabilization"] = False
        elif preset_name == "m3_pinch_aware":
            # Adaptive One Euro filtering combined with pinch-aware stabilization and target latching (FROZEN)
            data["mapping"]["anchor"] = "INDEX_MCP"
            data["gesture"]["latch_enabled"] = True
            data["gesture"]["latch_radius_px"] = 18
            data["gesture"]["latch_timeout_s"] = 0.20
            data["gesture"]["hysteresis_enabled"] = True
            data["gesture"]["rearm_enabled"] = True
            data["gesture"]["press_threshold"] = 0.28
            data["gesture"]["release_threshold"] = 0.38
            data["intent"]["press_threshold"] = 0.28
            data["intent"]["release_threshold"] = 0.38
            data["intent"]["enabled"] = False
            data["filters"]["filter_type"] = "one_euro"
            data["filters"]["fc_min"] = 1.0
            data["filters"]["beta"] = 0.005
            data["filters"]["d_cutoff"] = 1.0
            data["filters"]["pinch_stabilization"] = True
        elif preset_name == "m4_rule_intent":
            # Milestone 4 Step 2: Frozen m3_pinch_aware foundation + deterministic rule-based intent recognition (observational)
            data["mapping"]["anchor"] = "INDEX_MCP"
            data["gesture"]["latch_enabled"] = True
            data["gesture"]["latch_radius_px"] = 18
            data["gesture"]["latch_timeout_s"] = 0.20
            data["gesture"]["hysteresis_enabled"] = True
            data["gesture"]["rearm_enabled"] = True
            data["gesture"]["press_threshold"] = 0.28
            data["gesture"]["release_threshold"] = 0.38
            data["intent"]["press_threshold"] = 0.28
            data["intent"]["release_threshold"] = 0.38
            data["intent"]["enabled"] = True
            data["filters"]["filter_type"] = "one_euro"
            data["filters"]["fc_min"] = 1.0
            data["filters"]["beta"] = 0.005
            data["filters"]["d_cutoff"] = 1.0
            data["filters"]["pinch_stabilization"] = True
        elif preset_name == "m4_dwell":
            # Milestone 4 Step 3: Frozen m3_pinch_aware foundation + optional dwell selection (pinch retained)
            data["mapping"]["anchor"] = "INDEX_MCP"
            data["gesture"]["latch_enabled"] = True
            data["gesture"]["latch_radius_px"] = 18
            data["gesture"]["latch_timeout_s"] = 0.20
            data["gesture"]["hysteresis_enabled"] = True
            data["gesture"]["rearm_enabled"] = True
            data["gesture"]["press_threshold"] = 0.28
            data["gesture"]["release_threshold"] = 0.38
            data["intent"]["press_threshold"] = 0.28
            data["intent"]["release_threshold"] = 0.38
            data["intent"]["enabled"] = False
            data["dwell"]["enabled"] = True
            data["dwell"]["dwell_duration_ms"] = 800.0
            data["dwell"]["move_cancel_radius_px"] = 22.0
            data["dwell"]["rearm_distance_px"] = 45.0
            data["dwell"]["cooldown_ms"] = 250.0
            data["dwell"]["require_stationary_intent"] = False
            data["filters"]["filter_type"] = "one_euro"
            data["filters"]["fc_min"] = 1.0
            data["filters"]["beta"] = 0.005
            data["filters"]["d_cutoff"] = 1.0
            data["filters"]["pinch_stabilization"] = True
        elif preset_name == "m4_full":
            # Milestone 4 Step 3: Frozen m3_pinch_aware foundation + rule-based intent recognition + dwell selection (pinch retained)
            data["mapping"]["anchor"] = "INDEX_MCP"
            data["gesture"]["latch_enabled"] = True
            data["gesture"]["latch_radius_px"] = 18
            data["gesture"]["latch_timeout_s"] = 0.20
            data["gesture"]["hysteresis_enabled"] = True
            data["gesture"]["rearm_enabled"] = True
            data["gesture"]["press_threshold"] = 0.28
            data["gesture"]["release_threshold"] = 0.38
            data["intent"]["press_threshold"] = 0.28
            data["intent"]["release_threshold"] = 0.38
            data["intent"]["enabled"] = True
            data["dwell"]["enabled"] = True
            data["dwell"]["dwell_duration_ms"] = 800.0
            data["dwell"]["move_cancel_radius_px"] = 22.0
            data["dwell"]["rearm_distance_px"] = 45.0
            data["dwell"]["cooldown_ms"] = 250.0
            data["dwell"]["require_stationary_intent"] = True
            data["filters"]["filter_type"] = "one_euro"
            data["filters"]["fc_min"] = 1.0
            data["filters"]["beta"] = 0.005
            data["filters"]["d_cutoff"] = 1.0
            data["filters"]["pinch_stabilization"] = True
        elif preset_name == "m4_precision":
            # Milestone 4.3: Precision pointing with fine-movement velocity damping and screen-space calibration
            data["mapping"]["anchor"] = "INDEX_MCP"
            data["mapping"]["precision_gain_enabled"] = True
            data["mapping"]["fine_speed_threshold_px_s"] = 120.0
            data["mapping"]["fine_gain"] = 0.45
            data["mapping"]["ballistic_gain"] = 1.15
            data["gesture"]["latch_enabled"] = True
            data["gesture"]["latch_radius_px"] = 18
            data["gesture"]["latch_timeout_s"] = 0.20
            data["gesture"]["hysteresis_enabled"] = True
            data["gesture"]["rearm_enabled"] = True
            data["gesture"]["press_threshold"] = 0.28
            data["gesture"]["release_threshold"] = 0.38
            data["intent"]["press_threshold"] = 0.28
            data["intent"]["release_threshold"] = 0.38
            data["intent"]["enabled"] = True
            data["dwell"]["enabled"] = True
            data["dwell"]["dwell_duration_ms"] = 800.0
            data["dwell"]["move_cancel_radius_px"] = 22.0
            data["dwell"]["rearm_distance_px"] = 45.0
            data["dwell"]["cooldown_ms"] = 250.0
            data["dwell"]["require_stationary_intent"] = True
            data["filters"]["filter_type"] = "one_euro"
            data["filters"]["fc_min"] = 0.5
            data["filters"]["beta"] = 0.007
            data["filters"]["d_cutoff"] = 1.0
            data["filters"]["pinch_stabilization"] = True
        elif preset_name == "m4_pinch_lock":
            # Milestone 4.4: Pinch-onset coordinate locking with precision gain and One Euro filter
            data["mapping"]["anchor"] = "INDEX_MCP"
            data["mapping"]["precision_gain_enabled"] = True
            data["mapping"]["fine_speed_threshold_px_s"] = 120.0
            data["mapping"]["fine_gain"] = 0.45
            data["mapping"]["ballistic_gain"] = 1.15
            data["gesture"]["latch_enabled"] = True
            data["gesture"]["latch_radius_px"] = 18
            data["gesture"]["latch_timeout_s"] = 0.20
            data["gesture"]["hysteresis_enabled"] = True
            data["gesture"]["rearm_enabled"] = True
            data["gesture"]["press_threshold"] = 0.28
            data["gesture"]["release_threshold"] = 0.38
            data["gesture"]["pinch_lock_enabled"] = True
            data["gesture"]["pinch_lock_history_s"] = 0.15
            data["gesture"]["pinch_lock_radius_px"] = 30
            data["gesture"]["pinch_lock_timeout_s"] = 0.25
            data["intent"]["press_threshold"] = 0.28
            data["intent"]["release_threshold"] = 0.38
            data["intent"]["enabled"] = True
            data["dwell"]["enabled"] = False
            data["dwell"]["dwell_duration_ms"] = 800.0
            data["dwell"]["move_cancel_radius_px"] = 22.0
            data["dwell"]["rearm_distance_px"] = 45.0
            data["dwell"]["cooldown_ms"] = 250.0
            data["dwell"]["require_stationary_intent"] = True
            data["filters"]["filter_type"] = "one_euro"
            data["filters"]["fc_min"] = 0.5
            data["filters"]["beta"] = 0.007
            data["filters"]["d_cutoff"] = 1.0
            data["filters"]["pinch_stabilization"] = True
        elif preset_name == "m4_calibrated":
            # Milestone 4.4.3: Controlled reachability calibration and selection recovery
            data["mapping"]["anchor"] = "INDEX_MCP"
            data["mapping"]["precision_gain_enabled"] = True
            data["mapping"]["fine_speed_threshold_px_s"] = 120.0
            data["mapping"]["fine_gain"] = 0.45
            data["mapping"]["ballistic_gain"] = 1.15
            data["gesture"]["latch_enabled"] = True
            data["gesture"]["latch_radius_px"] = 18
            data["gesture"]["latch_timeout_s"] = 0.20
            data["gesture"]["hysteresis_enabled"] = True
            data["gesture"]["rearm_enabled"] = True
            data["gesture"]["press_threshold"] = 0.32
            data["gesture"]["release_threshold"] = 0.40
            data["gesture"]["pinch_lock_enabled"] = True
            data["gesture"]["pinch_lock_history_s"] = 0.20
            data["gesture"]["pinch_lock_radius_px"] = 30
            data["gesture"]["pinch_lock_timeout_s"] = 0.45
            data["intent"]["press_threshold"] = 0.32
            data["intent"]["release_threshold"] = 0.40
            data["intent"]["enabled"] = True
            data["dwell"]["enabled"] = False
            data["dwell"]["dwell_duration_ms"] = 800.0
            data["dwell"]["move_cancel_radius_px"] = 22.0
            data["dwell"]["rearm_distance_px"] = 45.0
            data["dwell"]["cooldown_ms"] = 250.0
            data["dwell"]["require_stationary_intent"] = True
            data["filters"]["filter_type"] = "one_euro"
            data["filters"]["fc_min"] = 0.5
            data["filters"]["beta"] = 0.007
            data["filters"]["d_cutoff"] = 1.0
            data["filters"]["pinch_stabilization"] = True
        else:
            raise ValueError(f"Unknown preset name: {preset_name}")

        return AppConfig.model_validate(data)

    def save_json(self, path: Path) -> None:
        """Serialize configuration to a JSON file."""
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(self.model_dump_json(indent=2), encoding="utf-8")

    @classmethod
    def load_json(cls, path: Path) -> AppConfig:
        """Load and validate configuration from a JSON file."""
        if not path.is_file():
            return cls()
        data = json.loads(path.read_text(encoding="utf-8"))
        return cls.model_validate(data)
