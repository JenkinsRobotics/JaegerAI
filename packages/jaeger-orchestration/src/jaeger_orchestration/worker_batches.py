"""Durable Worker briefs, structured output validation, and bounded parallel Worker batches."""

from __future__ import annotations

import concurrent.futures
import json
import logging
import uuid
from dataclasses import dataclass, field
from typing import Any, Callable, Mapping, Sequence

from .output_contract import OutputContractValidation, validate_output

logger = logging.getLogger(__name__)

DEFAULT_BATCH_FANOUT_CAP = 4
MAX_BATCH_SIZE = 16


@dataclass(frozen=True)
class WorkerBrief:
    """Scoped brief for a temporary Worker with explicit deliverables and tool allowlist."""

    name: str
    brief: str
    deliverables: tuple[str, ...] = ()
    allowed_tools: tuple[str, ...] = ()
    output_schema: dict[str, Any] | None = None
    role_preset: str = "worker"
    parent_agent_id: str = "jaeger"
    batch_id: str = ""
    max_steps: int = 24
    timeout_s: float = 90.0

    def __post_init__(self) -> None:
        if not str(self.name or "").strip():
            raise ValueError("WorkerBrief.name is required")
        if not str(self.brief or "").strip():
            raise ValueError("WorkerBrief.brief is required")

    @classmethod
    def from_mapping(cls, raw: Mapping[str, Any], *, batch_id: str = "", parent_agent_id: str = "jaeger") -> WorkerBrief:
        name = str(raw.get("name") or raw.get("title") or "").strip()
        brief = str(raw.get("brief") or raw.get("task") or "").strip()
        raw_deliv = raw.get("deliverables") or ()
        if isinstance(raw_deliv, str):
            deliverables = (raw_deliv.strip(),) if raw_deliv.strip() else ()
        else:
            deliverables = tuple(str(x).strip() for x in raw_deliv if str(x).strip())
        raw_tools = raw.get("allowed_tools") or raw.get("tool_scope") or raw.get("tools") or ()
        if isinstance(raw_tools, str):
            allowed_tools = (raw_tools.strip(),) if raw_tools.strip() else ()
        else:
            allowed_tools = tuple(str(x).strip() for x in raw_tools if str(x).strip())
        schema = raw.get("output_schema")
        output_schema = dict(schema) if isinstance(schema, Mapping) else None
        return cls(
            name=name,
            brief=brief,
            deliverables=deliverables,
            allowed_tools=allowed_tools,
            output_schema=output_schema,
            role_preset=str(raw.get("role_preset") or raw.get("profile_id") or raw.get("role") or "worker").strip() or "worker",
            parent_agent_id=str(raw.get("parent_agent_id") or parent_agent_id).strip() or "jaeger",
            batch_id=str(raw.get("batch_id") or batch_id).strip(),
            max_steps=max(1, int(raw.get("max_steps") or 24)),
            timeout_s=max(5.0, float(raw.get("timeout_s") or 90.0)),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "brief": self.brief,
            "deliverables": list(self.deliverables),
            "allowed_tools": list(self.allowed_tools),
            "output_schema": dict(self.output_schema) if self.output_schema is not None else None,
            "role_preset": self.role_preset,
            "parent_agent_id": self.parent_agent_id,
            "batch_id": self.batch_id,
            "max_steps": self.max_steps,
            "timeout_s": self.timeout_s,
        }


@dataclass(frozen=True)
class WorkerBatchItemResult:
    """Structured result for one Worker inside a batch."""

    name: str
    batch_id: str
    ok: bool
    output: Any = None
    parsed: dict[str, Any] | list[Any] | None = None
    schema_valid: bool = True
    errors: tuple[str, ...] = ()
    assignment_id: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "batch_id": self.batch_id,
            "ok": self.ok,
            "output": self.output,
            "parsed": self.parsed,
            "schema_valid": self.schema_valid,
            "errors": list(self.errors),
            "assignment_id": self.assignment_id,
        }


@dataclass(frozen=True)
class WorkerBatchSummary:
    """Aggregated result for a batch of Workers."""

    batch_id: str
    items: tuple[WorkerBatchItemResult, ...] = ()

    @property
    def ok(self) -> bool:
        return bool(self.items) and all(item.ok for item in self.items)

    @property
    def passed_count(self) -> int:
        return sum(1 for item in self.items if item.ok)

    @property
    def failed_count(self) -> int:
        return sum(1 for item in self.items if not item.ok)

    def to_dict(self) -> dict[str, Any]:
        return {
            "batch_id": self.batch_id,
            "ok": self.ok,
            "total": len(self.items),
            "passed": self.passed_count,
            "failed": self.failed_count,
            "items": [item.to_dict() for item in self.items],
        }


def validate_worker_output(
    raw_output: Any,
    output_schema: Mapping[str, Any] | None,
) -> OutputContractValidation:
    """Validate Worker output against an optional JSON Schema via output_contract.py."""
    if output_schema is None:
        return OutputContractValidation(valid=True, parsed=raw_output if isinstance(raw_output, (dict, list)) else None)
    text = raw_output if isinstance(raw_output, str) else json.dumps(raw_output)
    return validate_output(text, dict(output_schema))


class WorkerBatchRunner:
    """Runs a batch of scoped WorkerBriefs with bounded fan-out and schema validation."""

    def __init__(self, *, max_workers: int = DEFAULT_BATCH_FANOUT_CAP) -> None:
        self._max_workers = max(1, min(int(max_workers), DEFAULT_BATCH_FANOUT_CAP))

    def run(
        self,
        briefs: Sequence[WorkerBrief | Mapping[str, Any]],
        executor: Callable[[WorkerBrief], Mapping[str, Any] | str],
        *,
        batch_id: str = "",
        parent_agent_id: str = "jaeger",
    ) -> WorkerBatchSummary:
        if not briefs:
            raise ValueError("Worker batch must contain at least one brief")
        if len(briefs) > MAX_BATCH_SIZE:
            raise ValueError(f"Worker batch exceeds max size ({MAX_BATCH_SIZE})")
        bid = str(batch_id or f"batch_{uuid.uuid4().hex[:10]}").strip()
        normalized: list[WorkerBrief] = []
        for item in briefs:
            if isinstance(item, WorkerBrief):
                if not item.batch_id:
                    item = WorkerBrief(**{**item.to_dict(), "batch_id": bid})
                normalized.append(item)
            else:
                normalized.append(WorkerBrief.from_mapping(item, batch_id=bid, parent_agent_id=parent_agent_id))

        def _run_one(brief: WorkerBrief) -> WorkerBatchItemResult:
            try:
                raw = executor(brief)
            except (RuntimeError, ValueError, TypeError, OSError) as exc:
                logger.warning("Worker batch item %s failed: %s", brief.name, exc)
                return WorkerBatchItemResult(
                    name=brief.name,
                    batch_id=bid,
                    ok=False,
                    schema_valid=False,
                    errors=(str(exc),),
                )
            assignment_id = ""
            payload: Any = raw
            if isinstance(raw, Mapping):
                assignment_id = str(raw.get("assignment_id") or "")
                if "output" in raw:
                    payload = raw["output"]
                elif "result" in raw:
                    payload = raw["result"]
            validation = validate_worker_output(payload, brief.output_schema)
            if not validation.valid:
                return WorkerBatchItemResult(
                    name=brief.name,
                    batch_id=bid,
                    ok=False,
                    output=payload,
                    parsed=validation.parsed,
                    schema_valid=False,
                    errors=tuple(validation.errors),
                    assignment_id=assignment_id,
                )
            return WorkerBatchItemResult(
                name=brief.name,
                batch_id=bid,
                ok=True,
                output=payload,
                parsed=validation.parsed,
                schema_valid=True,
                errors=(),
                assignment_id=assignment_id,
            )

        workers = min(self._max_workers, len(normalized))
        with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
            results = list(pool.map(_run_one, normalized))
        return WorkerBatchSummary(batch_id=bid, items=tuple(results))
