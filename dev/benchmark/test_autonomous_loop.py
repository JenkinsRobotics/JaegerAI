"""Batch-worker acceptance through the Gateway, with scripted model responses.

python -B dev/benchmark/test_autonomous_loop.py
python -B -m pytest dev/benchmark/test_autonomous_loop.py
"""

from __future__ import annotations

import json
import os
import tempfile
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

from jaeger_gateway.runtime import ModularGatewayRuntime
from jaeger_models import CallableModel

_CHECK = """import json
from pathlib import Path

ids = []
for path in sorted(Path('.').glob('part-*.json')):
    ids.extend(json.loads(path.read_text()))
assert ids == list(range({total}))
print('checked', len(ids))
"""


def _call(call_id, name, **args):
    return {"id": call_id, "name": name, "arguments": args}


@contextmanager
def _gateway():
    with tempfile.TemporaryDirectory() as root:
        # Owner handoff routing requires the canonical project path, including on macOS.
        home = Path(root).resolve()
        project = home / "project"
        project.mkdir()
        env = {
            "HOME": str(home),
            "USERPROFILE": str(home),
            "JAEGER_HOME": str(home),
            "TMPDIR": str(home),
            "PATH": os.environ["PATH"],
            "PYTHONDONTWRITEBYTECODE": "1",
            "JAEGER_DISABLE_ALL_OPTIONAL_WORKERS": "1",
            "JAEGER_DISABLE_INTEGRATIONS": "1",
            "JAEGER_AUTONOMY_MODE": "full_access",
            "JAEGER_AUTO_RECOVERY_CYCLES": "0",
            "JAEGER_APPROVAL_TIMEOUT_S": "3",
        }
        with (
            patch.dict(os.environ, env, clear=True),
            patch.object(tempfile, "tempdir", str(home)),
        ):
            rt = ModularGatewayRuntime(state_dir=home / "state", workspace=project)
            try:
                yield rt
            finally:
                for agent in rt.subagents.list_agents(include_completed=False):
                    rt.subagents.cancel(agent["agent_id"])
                rt.close()


def _run_batch(total: int, per_step: int):
    summary = f"processed {total} items"
    task = f"Process all {total} IDs in groups of {per_step}. Verify the batches before reporting."
    dispatched = {}
    calls_per_step = []

    def lead(messages, _options):
        receipts = [m for m in messages if m["role"] == "tool"]
        if not receipts:
            launch = _call(
                "dispatch", "delegate_task", role="worker", task=task, max_steps=20
            )
            return {"content": "", "tool_calls": [launch]}
        assert len(receipts) == 1 and receipts[0]["name"] == "delegate_task"
        dispatched.update(json.loads(receipts[0]["content"]))
        return {"content": "Assigned"}

    def worker(messages, _options):
        # Five action batches. The final batch writes its part and the check,
        # then runs the check. The worker reads that receipt in a separate reply.
        receipts = [m for m in messages if m["role"] == "tool"]
        if receipts and receipts[-1]["name"] == "shell":
            assert f"checked {total}" in receipts[-1]["content"]
            calls_per_step.append(0)
            return {"content": summary}
        batch = len(receipts)
        start = batch * per_step
        assert start < total
        ids = list(range(start, start + per_step))
        calls = [
            _call(
                f"part-{batch}",
                "write_file",
                path=f"part-{batch}.json",
                content=json.dumps(ids),
            )
        ]
        if ids[-1] == total - 1:
            calls.extend(
                [
                    _call(
                        "check",
                        "write_file",
                        path="test_batch.py",
                        content=_CHECK.format(total=total),
                    ),
                    _call("verify", "shell", command="python3 -B test_batch.py"),
                ]
            )
        calls_per_step.append(len(calls))
        return {"content": "", "tool_calls": calls}

    with _gateway() as rt:
        rt.model = CallableModel("fixture/lead", lead)
        rt._background_model = lambda **_: CallableModel("fixture/worker", worker)
        sid = rt.store.create_session(workspace=str(rt.workspace))["session_id"]
        _, turn = rt.coordinator.submit(sid, task, owner_schedule_proposal_allowed=True)
        response = turn.result(timeout=10)
        assert response["content"] == "Assigned", response
        assert dispatched["status"] == "running"
        aid = dispatched["agent_id"]
        # await_result joins the worker future, including synchronous handoff delivery.
        result = rt.subagents.await_result(aid, timeout=15)
        assert result["status"] == "completed" and result["verdict"] == "complete", (
            result
        )
        assert not result.get("delivery_failures")
        assert calls_per_step == [1, 1, 1, 1, 3, 0]
        assert result["steps"] == len(calls_per_step)
        assert result["content"] == summary
        calls = result["tool_calls"]
        assert [call["tool"] for call in calls] == ["write_file"] * 6 + ["shell"]
        assert all(call["ok"] for call in calls)
        parts = sorted(rt.workspace.glob("part-*.json"))
        assert [json.loads(p.read_text()) for p in parts] == [
            list(range(i, i + per_step)) for i in range(0, total, per_step)
        ]

        transcript = rt.store.list_messages(sid)
        (handoff,) = [
            m for m in transcript if m["metadata"].get("source") == "subagent_handoff"
        ]
        assert handoff["metadata"]["agent_id"] == aid
        assert handoff["metadata"]["steps"] == result["steps"]
        assert handoff["content"].endswith(summary)
        assert "part-" not in json.dumps(transcript)
        assert "write_file" not in json.dumps(transcript)


def test_fifty_item_worker_loop():
    _run_batch(50, 10)


def test_twenty_item_dispatch_summary():
    _run_batch(20, 4)


if __name__ == "__main__":
    test_fifty_item_worker_loop()
    test_twenty_item_dispatch_summary()
    print(
        "ok: 50-item and 20-item Gateway workers each ran five batches and one summary"
    )
