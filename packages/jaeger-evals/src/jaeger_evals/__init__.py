"""jaeger-evals: SpanTree agentic trajectory evaluators and compaction verifier."""

from .consistency import (
    ConsistencyCase,
    ConsistencyCaseResult,
    ConsistencyReport,
    default_consistency_cases,
    estimate_prompt_tokens,
    evaluate_routing_consistency,
    find_hidden_prompt_tools,
)
from .evaluators import CompactionVerification, SpanTree, TraceSpan, verify_compaction_integrity

__all__ = [
    "CompactionVerification",
    "ConsistencyCase",
    "ConsistencyCaseResult",
    "ConsistencyReport",
    "SpanTree",
    "TraceSpan",
    "default_consistency_cases",
    "estimate_prompt_tokens",
    "evaluate_routing_consistency",
    "find_hidden_prompt_tools",
    "verify_compaction_integrity",
]
