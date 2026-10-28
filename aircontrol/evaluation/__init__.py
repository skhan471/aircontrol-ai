"""Evaluation and standardized interaction task runner package for AirControl AI."""

from aircontrol.evaluation.calibration import (
    CALIBRATION_SCHEMA_VERSION,
    CalibrationPointSpec,
    CalibrationResult,
    NINE_POINT_GRID,
    ReachabilityCalibrator,
    apply_calibration_to_mapper,
    validate_calibration_provenance,
    validate_calibration_transforms,
)
from aircontrol.evaluation.tasks import (
    InteractionTaskRunner,
    TASK_MODES,
    TaskTrialSpec,
    compute_shannon_fitts_id,
)

__all__ = [
    "CALIBRATION_SCHEMA_VERSION",
    "CalibrationPointSpec",
    "CalibrationResult",
    "NINE_POINT_GRID",
    "ReachabilityCalibrator",
    "apply_calibration_to_mapper",
    "validate_calibration_provenance",
    "validate_calibration_transforms",
    "InteractionTaskRunner",
    "TASK_MODES",
    "TaskTrialSpec",
    "compute_shannon_fitts_id",
]

