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

_REPORT_EXPORT_ATTRS = frozenset({
    "ExportResult",
    "analyze_paired_ab",
    "analyze_session",
    "export_session_report",
    "find_latest_session_jsonl",
    "render_html_report",
    "render_markdown_report",
})

_ABLATION_M8_ATTRS = frozenset({
    "ABLATION_CONFIGS",
    "AblationConfigSpec",
    "AblationExportResult",
    "replay_session_across_configs",
    "run_m8_ablation",
    "run_and_export_m8_ablation",
})

_STUDY_PROTOCOL_M8_ATTRS = frozenset({
    "LIGHTING_CONDITIONS",
    "MOVEMENT_SPEEDS",
    "RECOMMENDED_MANUAL_EXPOSURE",
    "StudyCellSpec",
    "StudyManifest",
    "compute_balance_summary",
    "generate_study_manifest",
    "load_study_manifest",
    "save_study_manifest",
})

_COHORT_M8_ATTRS = frozenset({
    "CohortExportResult",
    "render_cohort_html",
    "render_cohort_latex",
    "render_cohort_markdown",
    "run_and_export_m8_cohort",
    "run_m8_cohort_aggregation",
})


def __getattr__(name: str):
    """Lazily expose evaluation submodules without eager runpy imports."""
    if name in _REPORT_EXPORT_ATTRS:
        from aircontrol.evaluation import report_export as _re
        return getattr(_re, name)
    if name in _ABLATION_M8_ATTRS:
        from aircontrol.evaluation import ablation_m8 as _ab
        return getattr(_ab, name)
    if name in _STUDY_PROTOCOL_M8_ATTRS:
        from aircontrol.evaluation import study_protocol_m8 as _sp
        return getattr(_sp, name)
    if name in _COHORT_M8_ATTRS:
        from aircontrol.evaluation import cohort_m8 as _co
        return getattr(_co, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


__all__ = [
    "CALIBRATION_SCHEMA_VERSION",
    "CalibrationPointSpec",
    "CalibrationResult",
    "NINE_POINT_GRID",
    "ReachabilityCalibrator",
    "apply_calibration_to_mapper",
    "validate_calibration_provenance",
    "validate_calibration_transforms",
    "ExportResult",
    "analyze_paired_ab",
    "analyze_session",
    "export_session_report",
    "find_latest_session_jsonl",
    "render_html_report",
    "render_markdown_report",
    "InteractionTaskRunner",
    "TASK_MODES",
    "TaskTrialSpec",
    "compute_shannon_fitts_id",
]

