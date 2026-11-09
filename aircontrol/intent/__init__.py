"""Temporal intent feature extraction, rule-based intent classification, and gated learned model package."""

from aircontrol.intent.classifier import (
    IntentDecision,
    IntentState,
    RuleBasedIntentClassifier,
)
from aircontrol.intent.features import (
    FEATURE_NAMES,
    TemporalIntentFeatureExtractor,
    TemporalIntentFeatures,
)
from aircontrol.intent.learned import (
    LearnedIntentGateReport,
    NumpyLogisticIntentClassifier,
    compute_macro_f1,
    verify_learned_intent_data_readiness,
)
from aircontrol.intent.shadow import (
    ACCEPTED_CANDIDATE3_SHA256,
    DEFAULT_SHADOW_MODEL_PATH,
    SHADOW_TELEMETRY_SCHEMA_VERSION,
    ShadowIntentEngine,
    ShadowIntentResult,
)

__all__ = [
    "ACCEPTED_CANDIDATE3_SHA256",
    "DEFAULT_SHADOW_MODEL_PATH",
    "FEATURE_NAMES",
    "IntentDecision",
    "IntentState",
    "LearnedIntentGateReport",
    "NumpyLogisticIntentClassifier",
    "RuleBasedIntentClassifier",
    "SHADOW_TELEMETRY_SCHEMA_VERSION",
    "ShadowIntentEngine",
    "ShadowIntentResult",
    "TemporalIntentFeatureExtractor",
    "TemporalIntentFeatures",
    "compute_macro_f1",
    "verify_learned_intent_data_readiness",
]
