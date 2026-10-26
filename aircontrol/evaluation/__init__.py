"""Evaluation and standardized interaction task runner package for AirControl AI."""

from aircontrol.evaluation.calibration import (
    CalibrationPointSpec,
    CalibrationResult,
    NINE_POINT_GRID,
    ReachabilityCalibrator,
)
from aircontrol.evaluation.tasks import (
    InteractionTaskRunner,
    TASK_MODES,
    TaskTrialSpec,
    compute_shannon_fitts_id,
)

__all__ = [
    "CalibrationPointSpec",
    "CalibrationResult",
    "NINE_POINT_GRID",
    "ReachabilityCalibrator",
    "InteractionTaskRunner",
    "TASK_MODES",
    "TaskTrialSpec",
    "compute_shannon_fitts_id",
]

