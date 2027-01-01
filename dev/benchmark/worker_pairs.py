"""Explicit live smoke benchmark for subscription workers. No live chats or external artifacts."""
from __future__ import annotations

import argparse
from contextlib import chdir
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic

from jaeger_gateway.coordinator import ACTIVE_RUN_CONTEXT
from jaeger_gateway.runtime import ModularGatewayRuntime
from jaeger_gateway.sse_middleware import _TRUSTED_SUPERVISED_SESSION
from jaeger_models.cli_subscription import CliSubscriptionModel

ASTRA = "codex:gpt-6.3-astra"
NEON = "agy-gemini:gemini-4-neon"
PROFILES = {
    "astra": (ASTRA, None),
    "orchestrator": ("agy-gemini:gemini-pro-orchestrator-neon", None),
    "astra-helium": (ASTRA, "agy-gemini:gemini-helium"),
    "neon-grok": (NEON, "grok:grok-4.7"),
    "astra-neon": (ASTRA, NEON),
}
CASES = {
    "inventory": (
        "Reconcile stock for A and B. Start A=13 B=8. Events in order (id,sku,delta): "
        "1,A,-4 2,B,7 1,A,-4 3,B,-9 4,A,6 5,B,-8 6,B,3. Process each ID once. "
        "Reject changes that would leave negative stock. Return only JSON with integer keys A and B "
        "(final quantities) and rejected (array of rejected integer IDs, excluding duplicates).",
        {"A": 15, "B": 9, "rejected": [5]},
    ),
    "boundary": (
        "Audit a half-open interval overlap check. It currently compares max(start1,start2) <= min(end1,end2). "
        "Return only JSON with operator (the corrected comparison operator as a string) and failures "
        "(1-based indexes where the current check gives a wrong answer). Cases: [0,3) vs [3,8), "
        "[2,4) vs [1,3), [2,2) vs [1,5), [0,1) vs [4,5), [-3,0) vs [0,9).",
        {"operator": "<", "failures": [1, 3, 5]},
    ),
}


def measure(rt, name, case):
    planner, executor = PROFILES[name]
    task, expected = CASES[case]
    rt.routing.update(primary=planner, primary_pinned=True, background=planner, worker_policy="cloud_only",
                      allow_cross_provider=False, fallback="", coding_model="", research_model="")
    sid = rt.store.create_session(workspace=str(rt.workspace))["session_id"]
    pair = None
    if executor:
        pair = dict(model=executor, provider=executor.partition(":")[0], calls=3, tokens=40000)
    rt.store.update_session_preferences(sid, model=planner, workspace=None, worker_pair=pair)
    metrics = {"profile": name, "case": case, "calls": [], "passed": False}
    start = monotonic()

    def plan(phase, instruction):
        reply = CliSubscriptionModel(planner, timeout_s=90).complete(
            [{"role": "user", "content": "No tools. " + instruction}], tools=[], session_id=sid + phase)
        usage = reply.get("usage") or {}
        metrics["calls"].append({"phase": phase, "route": planner,
                                  "served": reply.get("served_model") or "",
                                  "input": usage.get("prompt_tokens"), "output": usage.get("completion_tokens")})
        if reply.get("tool_calls") or not reply.get("content"):
            raise ValueError("Unexpected planner output")
        return reply["content"].strip()

    token = _TRUSTED_SUPERVISED_SESSION.set(sid)
    ctx = ACTIVE_RUN_CONTEXT.set({"session_id": sid, "owner_authenticated": True,
                                  "active_model_info": {"model_id": planner}})
    try:
        hint = plan("plan", "Give a one-sentence verification plan without the answer. " + task) if executor else ""
        schema = {"type": "object", "required": list(expected)}
        row = rt._delegate_task(task=task + "\nUse no tools. " + hint, wait=True, timeout_s=150,
                                max_steps=4, tool_scope=[], read_only=True, output_schema=schema)
        outcome = rt.subagents.await_result(row["agent_id"], timeout=5)
        execution = outcome.get("execution") or {}
        usage = outcome.get("usage") or {}
        metrics["calls"].append({"phase": "execute", "route": execution.get("selected_model"),
                                  "served": outcome.get("served_model"), "input": usage.get("prompt_tokens"),
                                  "output": usage.get("completion_tokens"), "calls": usage.get("model_calls")})
        metrics["tools"] = len(outcome.get("tool_calls") or [])
        metrics["status"] = outcome.get("status")
        if execution.get("selected_model") != (executor or planner) or outcome["status"] != "completed":
            raise ValueError("Worker route or contract failure")
        draft = outcome["content"]
        metrics["worker_correct"] = json.loads(draft) == expected
        final = plan("review", task + "\nIndependently verify this draft and return the corrected final JSON only. "
                     + draft[:512]) if executor else draft
        metrics["passed"] = json.loads(final) == expected and not metrics["tools"]
    except Exception as exc:
        metrics["error"] = type(exc).__name__
    finally:
        ACTIVE_RUN_CONTEXT.reset(ctx)
        _TRUSTED_SUPERVISED_SESSION.reset(token)
    metrics["seconds"] = round(monotonic() - start, 2)
    return metrics


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--live", action="store_true", required=True)
    parser.add_argument("--profile", choices=list(PROFILES))
    parser.add_argument("--case", choices=list(CASES))
    args = parser.parse_args()
    for key in list(os.environ):
        if key.endswith("_API_KEY") or key in ("GOOGLE_APPLICATION_CREDENTIALS", "JAEGER_AGY_TRANSPORT"):
            os.environ.pop(key)
    with TemporaryDirectory() as folder, chdir(folder):
        root = Path(folder)
        ws = root / "work"
        ws.mkdir()
        os.environ.update(JAEGER_HOME=str(root / "state"), JAEGER_STATE_DIR=str(root / "state"),
                          JAEGER_CACHE_DIR=str(root / "cache"), JAEGER_DISABLE_INTEGRATIONS="1")
        with chdir(ws):
            rt = ModularGatewayRuntime(state_dir=root / "state", workspace=ws, model_id=ASTRA)
            try:
                for case in ([args.case] if args.case else CASES):
                    for name in ([args.profile] if args.profile else PROFILES):
                        print(json.dumps(measure(rt, name, case)), flush=True)
            finally:
                rt.close()


if __name__ == "__main__":
    main()
