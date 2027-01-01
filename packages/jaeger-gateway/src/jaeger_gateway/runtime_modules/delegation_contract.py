"""Normalize chat worker briefs before admission and verify outputs before publication."""

import json
from collections.abc import Mapping
from contextvars import copy_context
from pathlib import Path
from typing import Any

from jaeger_contracts.completion import normalize_completion
from jaeger_orchestration.output_contract import append_output_contract
from jaeger_orchestration.worker_batches import (
    DEFAULT_BATCH_FANOUT_CAP,
    WorkerBatchRunner,
    WorkerBrief,
    validate_worker_output,
)

from ..work_completion import verify_workspace_completion


def scope(value):
    if value is None:
        return None
    if not isinstance(value, (list, tuple)) or any(not isinstance(x, str) or not x.strip() for x in value):
        raise ValueError("tool_scope must be a list of tool names")
    return sorted({name.strip() for name in value})


def requirements(files, schema):
    if files is not None and not isinstance(files, (list, tuple)):
        raise ValueError("deliverables must list workspace paths")
    if files:
        normalize_completion({"artifacts": list(files)})
    if schema is not None:
        if not isinstance(schema, Mapping) or len(json.dumps(schema)) > 8192:
            raise ValueError("Provide a JSON schema up to 8 KiB")
        def check(value):
            if isinstance(value, Mapping):
                if any(k in value for k in ("$ref", "$dynamicRef", "$recursiveRef")):
                    raise ValueError("Only inline worker schemas are supported")
                for child in value.values():
                    check(child)
            elif isinstance(value, list):
                for child in value:
                    check(child)
        check(schema)


def describe(task, files, schema):
    if files:
        task += "\nRequired workspace files: " + json.dumps(files)
    return append_output_contract(task, schema) if schema is not None else task


def file_snapshot(workspace, files):
    """Use the same bounded, symlink-safe reader at admission and settlement."""
    initial = {}
    for name in files or ():
        proof = verify_workspace_completion(workspace, {"artifacts": [name]})
        for receipt in proof.get("artifacts", ()):
            initial[receipt["path"]] = receipt["sha256"]
    return initial


def settle(result: dict[str, Any], workspace: Path, files, schema, initial=None):
    if not files and schema is None:
        return
    issues = []
    contract = {"artifacts": list(files or ()), "schema": schema is not None}
    if files:
        proof = verify_workspace_completion(workspace, {"artifacts": list(files)})
        if proof["status"] != "verified":
            issues.append(proof["error"])
        else:
            contract["receipts"] = proof["artifacts"]
            for receipt in proof["artifacts"]:
                if (initial or {}).get(receipt["path"]) == receipt["sha256"]:
                    issues.append(f"Required deliverable unchanged since dispatch: {receipt['path']}")
    if schema is not None:
        content = result.get("content") or ""
        try:
            json.loads(content)
            valid = validate_worker_output(content, schema).valid
        except (ValueError, TypeError, RecursionError):
            valid = False
        if not valid:
            issues.append("Worker response must be a single JSON document matching output_schema.")
    if issues:
        result.update(ok=False, verdict="incomplete", error=" ".join(issues),
                      content=" ".join(issues), verification={"status": "failed", "issues": issues})
    result["contract"] = {**contract, "status": "failed" if issues else "verified"}


def dispatch_batch(dispatch, batch, *, task, tool_scope, deliverables, output_schema, **common):
    """Run admission only in the batch pool. Workers themselves use the Gateway's pool."""
    if not isinstance(batch, list) or not 1 <= len(batch) <= DEFAULT_BATCH_FANOUT_CAP:
        raise ValueError(f"Submit between one and {DEFAULT_BATCH_FANOUT_CAP} chat briefs")
    entries = []
    scopes = {}
    parent = copy_context()
    allowed = {"name", "title", "task", "brief", "read_only", "max_steps", "tool_scope",
               "allowed_tools", "deliverables", "output_schema", "role", "profile_id"}
    claimed = set()
    for index, item in enumerate(batch):
        if not isinstance(item, Mapping) or set(item) - allowed:
            raise ValueError("Unsupported worker brief fields")
        text = item.get("brief") or item.get("task")
        if not isinstance(text, str) or not text.strip() or len(text) + len(task) > 11996:
            raise ValueError("Each worker needs its own brief or task")
        if "tool_scope" in item and "allowed_tools" in item:
            raise ValueError("Use only one worker scope")
        tools = scope(item.get("tool_scope", item.get("allowed_tools")))
        if tool_scope is not None:
            tools = tool_scope if tools is None else sorted(set(tools).intersection(tool_scope))
        files = item.get("deliverables", deliverables)
        schema = item.get("output_schema", output_schema)
        if (deliverables and files != deliverables) or (output_schema is not None and schema != output_schema):
            raise ValueError("Child brief cannot replace a shared output contract")
        requirements(files, schema)
        for path in files or ():
            if path.casefold() in claimed:
                raise ValueError("Each worker must own distinct deliverables")
            claimed.add(path.casefold())
        name = str(item.get("name") or item.get("title") or f"worker-{index+1}").strip()
        if not name or name in scopes:
            raise ValueError("Worker names must be unique")
        opts = dict(common, read_only=common["read_only"] or bool(item.get("read_only")),
                    max_steps=min(common["max_steps"], int(item.get("max_steps", 28))),
                    role=common["role"] or item.get("role", ""),
                    profile_id=common["profile_id"] or item.get("profile_id", ""),
                    tool_scope=tools, deliverables=files, output_schema=schema)
        if opts["role"] and opts["profile_id"]:
            raise ValueError("Choose a role or profile per worker")
        scopes[name] = opts
        entries.append(WorkerBrief(name=name, brief=task + "\n\n" + text))

    def launch(brief):
        row = parent.copy().run(dispatch, task=brief.brief, title=brief.name, **scopes[brief.name])
        return {"assignment_id": row["agent_id"], "output": row}

    summary = WorkerBatchRunner().run(entries, launch)
    ids = [item.assignment_id for item in summary.items if item.ok]
    return {"batch_id": summary.batch_id, "agent_ids": ids, "ok": summary.ok,
            "status": "running" if summary.ok else "partial" if ids else "failed",
            "workers": [item.output if item.ok else {"name": item.name, "errors": item.errors}
                        for item in summary.items],
            "message": "Each admitted worker will report separately. Do not repeat admitted assignments."}
