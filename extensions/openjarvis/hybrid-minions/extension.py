"""Hybrid Minions Coordinator extension for JaegerAI.

Clean-room native Cloud-Supervisor + Local-oMLX-Worker protocol adapted from
OpenJarvis (Apache-2.0) by OpenJarvis Contributors (Stanford Hazy Research /
Scaling Intelligence Lab). Pure Python stdlib; zero external repos or patches.
"""

from __future__ import annotations

import math
import re
from typing import Any, Callable, Mapping, Sequence

_TOKEN_RE = re.compile(r"[a-z0-9_]+")
_CHARS_PER_TOKEN = 4.0


def _estimate_tokens(text: str) -> int:
    if not text:
        return 0
    return max(1, int(math.ceil(len(text) / _CHARS_PER_TOKEN)))


def _default_local_worker(job: Mapping[str, Any]) -> str:
    """Deterministic offline extractive local-worker fallback when oMLX is not injected."""
    task_tokens = set(_TOKEN_RE.findall(str(job.get("task") or "").lower()))
    content = str(job.get("content") or "")
    lines = [line.strip() for line in content.splitlines() if line.strip()]
    if not lines:
        return "NO_RELEVANT_EVIDENCE"

    scored: list[tuple[int, int, str]] = []
    for idx, line in enumerate(lines):
        line_tokens = set(_TOKEN_RE.findall(line.lower()))
        overlap = len(task_tokens & line_tokens)
        scored.append((overlap, -idx, line))

    scored.sort(reverse=True)
    top_lines = [line for score, _neg_idx, line in scored[:3] if score > 0]
    if not top_lines:
        top_lines = lines[:2]
    summary = " | ".join(item[:160] for item in top_lines)
    return summary[:360]


class HybridMinionsCoordinator:
    """Native Cloud-Supervisor + Local-oMLX-Worker extraction coordinator."""

    def __init__(
        self,
        *,
        ram_budget_gb: float = 32.0,
        max_local_chunks: int = 12,
        max_chunk_chars: int = 3000,
    ) -> None:
        self._ram_budget_gb = max(4.0, float(ram_budget_gb))
        self._max_local_chunks = max(1, int(max_local_chunks))
        self._max_chunk_chars = max(200, int(max_chunk_chars))

    def coordinate(
        self,
        task: str,
        documents: Sequence[str | Mapping[str, Any]],
        *,
        local_worker_fn: Callable[[Mapping[str, Any]], str] | None = None,
        ram_budget_gb: float | None = None,
        max_local_chunks: int | None = None,
        max_chunk_chars: int | None = None,
    ) -> dict[str, Any]:
        """Partition large inputs into bounded local-worker jobs and synthesize a cloud brief."""
        budget_gb = max(4.0, float(self._ram_budget_gb if ram_budget_gb is None else ram_budget_gb))
        chunk_limit = max(1, int(self._max_local_chunks if max_local_chunks is None else max_local_chunks))
        char_limit = max(200, int(self._max_chunk_chars if max_chunk_chars is None else max_chunk_chars))
        worker = local_worker_fn or _default_local_worker

        # Apple Silicon 32 GB rule: at most 1 heavy local model resident at a time.
        max_concurrent_models = 1 if budget_gb <= 48.0 else 2

        jobs: list[dict[str, Any]] = []
        raw_total_chars = 0
        truncated_chunks = 0

        for doc_idx, raw_doc in enumerate(documents):
            if isinstance(raw_doc, Mapping):
                source = str(raw_doc.get("source") or f"doc-{doc_idx + 1}")
                text = str(raw_doc.get("content") or raw_doc.get("text") or "")
            else:
                source = f"doc-{doc_idx + 1}"
                text = str(raw_doc or "")

            raw_total_chars += len(text)
            if not text:
                continue

            offset = 0
            text_len = len(text)
            while offset < text_len:
                end = min(text_len, offset + char_limit)
                if end < text_len:
                    nl = text.rfind("\n", offset + (char_limit // 2), end)
                    if nl > offset:
                        end = nl + 1
                if len(jobs) >= chunk_limit:
                    truncated_chunks += 1
                    offset = end
                    continue
                chunk_text = text[offset:end]
                job_id = f"minion-{len(jobs) + 1:02d}"
                jobs.append(
                    {
                        "job_id": job_id,
                        "source": source,
                        "chunk_index": len(jobs),
                        "start_char": offset,
                        "end_char": end,
                        "char_count": len(chunk_text),
                        "est_tokens": _estimate_tokens(chunk_text),
                        "task": task,
                        "content": chunk_text,
                        "worker_prompt": (
                            f"[LOCAL-WORKER {job_id} | source={source}]\n"
                            f"Objective: {task}\n"
                            "Return concise factual evidence (<= 3 bullets) grounded strictly in this chunk."
                        ),
                    }
                )
                offset = end

        extractions: list[dict[str, Any]] = []
        brief_lines: list[str] = [
            f"Supervisor Task: {task}",
            f"Local Worker Evidence ({len(jobs)} chunks processed, RAM cap {budget_gb:.1f} GB):",
        ]

        for job in jobs:
            extracted = str(worker(job) or "").strip() or "NO_RELEVANT_EVIDENCE"
            extractions.append(
                {
                    "job_id": job["job_id"],
                    "source": job["source"],
                    "extraction": extracted,
                    "est_tokens": _estimate_tokens(extracted),
                }
            )
            brief_lines.append(f"- [{job['job_id']} {job['source']}] {extracted}")

        supervisor_brief = "\n".join(brief_lines)
        raw_est_tokens = _estimate_tokens("x" * raw_total_chars) if raw_total_chars else 0
        brief_est_tokens = _estimate_tokens(supervisor_brief)
        token_reduction_ratio = (
            round(max(0.0, 1.0 - (brief_est_tokens / raw_est_tokens)), 4)
            if raw_est_tokens > 0
            else 0.0
        )

        # Omit raw chunk content from returned job metadata to keep response compact.
        job_summaries = [
            {
                "job_id": j["job_id"],
                "source": j["source"],
                "chunk_index": j["chunk_index"],
                "char_count": j["char_count"],
                "est_tokens": j["est_tokens"],
                "worker_prompt": j["worker_prompt"],
            }
            for j in jobs
        ]

        return {
            "task": task,
            "ram_budget_gb": budget_gb,
            "max_concurrent_local_models": max_concurrent_models,
            "jobs_executed": len(jobs),
            "truncated_chunks": truncated_chunks,
            "raw_est_tokens": raw_est_tokens,
            "brief_est_tokens": brief_est_tokens,
            "token_reduction_ratio": token_reduction_ratio,
            "jobs": job_summaries,
            "worker_extractions": extractions,
            "supervisor_brief": supervisor_brief,
        }


_COORDINATOR = HybridMinionsCoordinator()


def _handle_plan_minions(arguments: Mapping[str, Any] | None) -> dict[str, Any]:
    args = arguments or {}
    task = str(args.get("task") or "Summarize key findings.").strip()
    docs = args.get("documents") or args.get("chunks") or []
    if isinstance(docs, str):
        docs = [docs]
    if not isinstance(docs, Sequence):
        docs = []
    return _COORDINATOR.coordinate(
        task,
        docs,
        ram_budget_gb=args.get("ram_budget_gb"),
        max_local_chunks=args.get("max_local_chunks"),
        max_chunk_chars=args.get("max_chunk_chars"),
    )


def register(ctx: Any) -> None:
    """Register Hybrid Minions coordinator tool and orchestrator slot."""
    ctx.register_tool(
        "plan_hybrid_minions",
        _handle_plan_minions,
        description="Partition large documents into RAM-bounded local-worker extraction jobs and synthesize a compact cloud-supervisor brief with measured token reduction.",
        parameters={
            "type": "object",
            "properties": {
                "task": {"type": "string", "description": "Supervisor analysis or extraction task."},
                "documents": {"type": "array", "description": "List of document strings or {source, content} dicts."},
                "ram_budget_gb": {"type": "number", "description": "Local RAM budget in GB (default 32.0)."},
                "max_local_chunks": {"type": "integer"},
                "max_chunk_chars": {"type": "integer"},
            },
            "required": ["task", "documents"],
        },
        read_only=True,
    )
    if hasattr(ctx, "register_slot"):
        ctx.register_slot("orchestrator", _COORDINATOR)


def teardown() -> None:
    """No persistent state to release."""
    return None
