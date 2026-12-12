"""Exercise isolated desktop routing at the actual provider transport boundary."""

import io
import json
import socket
from threading import Event

import pytest
from jaeger_gateway import ModularGatewayRuntime
from jaeger_gateway.runtime_modules import subagent_loop_builder
from jaeger_gateway.runtime_modules.autonomy_http_service import autonomy_subagents_http
from jaeger_gateway.runtime_modules.model_catalog_service import select_model
from jaeger_gateway.runtime_modules.subagent_delegator import capture_worker_route
from jaeger_models import CallableModel, ReplayModel, omlx, providers

LOCAL = "mlx-community/Qwen4-35B-A3B-oQ3e-mtp"
CLOUD = "gpt-fixture-reviewer"


@pytest.fixture
def desktop(tmp_path, monkeypatch, request):
    if getattr(request, "param", None) == "approved":
        monkeypatch.setenv("JAEGER_AUTONOMY_MODE", "full_access")
    for key, value in {
        "HOME": str(tmp_path),
        "JAEGER_DISABLE_INTEGRATIONS": "1",
        "JAEGER_DISABLE_ALL_OPTIONAL_WORKERS": "1",
        "JAEGER_DISABLE_EMBODIMENT": "1",
        "OPENAI_API_KEY": "fixture-only",
        "OMLX_BASE_URL": "http://127.0.0.1:1",
    }.items():
        monkeypatch.setenv(key, value)
    calls = []

    def answer(url, payload, **kwargs):
        calls.append((url, payload["model"]))
        return {"role": "assistant", "content": f"Reply from {payload['model']}."}

    def complete(*args, **kwargs):
        return {"choices": [{"message": answer(*args, **kwargs)}]}

    def stream(*args, **kwargs):
        yield "data: " + json.dumps({"choices": [{"delta": answer(*args, **kwargs)}]})
        yield "data: [DONE]"

    def no_network(*_):
        raise OSError("unexpected network")

    def admin(req, **kwargs):
        body = (
            {
                "models": [
                    {
                        "id": LOCAL,
                        "qwen4_ple_ssd_offload_supported": True,
                        "qwen4_ple_ssd_offload_forced": True,
                    }
                ]
            }
            if req.full_url.endswith("/admin/api/models")
            else {"models": [], "data": []}
        )
        return io.BytesIO(json.dumps(body).encode())

    monkeypatch.setattr(socket.socket, "connect", no_network)
    monkeypatch.setattr(omlx, "_urlopen", admin)
    monkeypatch.setattr(providers, "_post_json", complete)
    monkeypatch.setattr(providers, "_post_stream_lines", stream)
    ui = tmp_path / "ui"
    ui.mkdir()
    project = tmp_path / "project"
    project.mkdir()
    rt = ModularGatewayRuntime(
        state_dir=tmp_path / "state",
        workspace=project,
        static_ui_dir=ui,
        portable_core=True,
    )
    try:
        select_model(rt, f"omlx:{LOCAL}")
        yield rt, calls
    finally:
        rt.close()


def specialist(rt, enabled=True, model=CLOUD):
    return rt.bot_roster.upsert(
        bot_id="editor",
        name="Copy Editor",
        specialty="Review",
        model_override=f"openai:{model}",
        enabled=enabled,
    )


@pytest.mark.parametrize("desktop", ["approved"], indirect=True)
@pytest.mark.parametrize(
    ("prompt", "legacy_wait", "nested"),
    [
        ("Delegate the draft review to the editor specialist.", False, False),
        ("Ask the editor specialist to review this in the background.", True, False),
        ("Have a specialist review this title while we talk.", True, True),
    ],
)
def test_local_chat_while_specialist_is_in_flight(
    desktop, monkeypatch, prompt, legacy_wait, nested
):
    rt, calls = desktop
    specialist(rt)
    before = rt.routing.load()
    sid = rt.store.create_session(workspace=str(rt.workspace))["session_id"]
    started, release = Event(), Event()
    complete = providers._post_json

    def reviewer(url, payload, **kwargs):
        assert payload["model"] == CLOUD
        assert "Harbor Draft" in str(payload["messages"])
        started.set()
        assert release.wait(15)
        return complete(url, payload, **kwargs)

    def lead(url, payload, **kwargs):
        assert payload["model"] == LOCAL
        calls.append((url, LOCAL))
        messages = payload["messages"]
        if any(
            "Still there?" in str(m["content"]) for m in messages if m["role"] == "user"
        ):
            delta = {"content": "Still here."}
        elif any(m["role"] == "tool" for m in messages):
            delta = {"content": "Handed off."}
        else:
            args = {"role": "editor", "read_only": True, "task": "Review Harbor Draft."}
            if legacy_wait:
                args["wait"] = True
            name = "delegate_task"
            if nested:
                name, args = "tool_call", {"name": name, "arguments": args}
            fn = {"name": name, "arguments": json.dumps(args)}
            delta = {
                "tool_calls": [
                    {"index": 0, "id": "job", "type": "function", "function": fn}
                ]
            }
        yield "data: " + json.dumps({"choices": [{"delta": delta}]})
        yield "data: [DONE]"

    monkeypatch.setattr(providers, "_post_json", reviewer)
    monkeypatch.setattr(providers, "_post_stream_lines", lead)
    try:
        _, first = rt.coordinator.submit(sid, prompt)
        assert started.wait(5)
        assert first.result(timeout=3)["content"] == "Handed off."
        (worker,) = rt.subagents.list_agents(include_completed=False)
        assert worker["role"] == "editor"
        _, second = rt.coordinator.submit(sid, "Still there?")
        assert second.result(timeout=3)["content"] == "Still here."
        assert rt.subagents.get_agent(worker["agent_id"])["status"] == "running"
    finally:
        release.set()
    result = rt.subagents.await_result(worker["agent_id"], timeout=5)
    assert result["verdict"] == "complete" and CLOUD in result["content"]
    assert [model for _, model in calls] == [LOCAL, LOCAL, LOCAL, CLOUD]
    assert rt.routing.load() == before


@pytest.mark.parametrize("desktop", ["approved"], indirect=True)
@pytest.mark.parametrize(
    "nested_dispatch,nested_status,settled",
    [
        (False, False, False),
        (True, False, False),
        (False, True, False),
        (True, True, True),
    ],
)
def test_model_wait_defers_only_own_inflight_dispatch_this_turn(
    desktop, monkeypatch, nested_dispatch, nested_status, settled
):
    rt, _ = desktop
    specialist(rt)
    sid = rt.store.create_session(workspace=str(rt.workspace))["session_id"]
    started, release = Event(), Event()
    complete = providers._post_json
    seen = []

    def reviewer(url, payload, **kwargs):
        started.set()
        assert release.wait(15)
        return complete(url, payload, **kwargs)

    def tool(name, nested, **args):
        if nested:
            name, args = "tool_call", {"name": name, "arguments": args}
        return {
            "tool_calls": [{"id": f"call-{len(seen)}", "name": name, "arguments": args}]
        }

    def lead(messages, _options):
        if not any(m["role"] == "tool" for m in messages):
            return tool(
                "delegate_task",
                nested_dispatch,
                task="Review a title",
                role="editor",
                read_only=True,
            )
        reply = next(m["content"] for m in reversed(messages) if m["role"] == "tool")
        seen.append(json.loads(reply) if reply.startswith("{") else {"error": reply})
        aid = seen[0]["agent_id"]
        if len(seen) == 1:
            assert started.wait(5)
            return tool(
                "delegate_status", nested_status, agent_id=aid, drain_inbox=False
            )
        if len(seen) == 2:
            if settled:
                release.set()
                rt.subagents.await_result(aid, timeout=5)
            return tool(
                "delegate_status", nested_status, agent_id=aid, wait=True, timeout_s=1
            )
        return {"content": "Assigned."}

    monkeypatch.setattr(providers, "_post_json", reviewer)
    rt.model = CallableModel("local/proof", lead)
    try:
        _, first = rt.coordinator.submit(sid, "Delegate a review to the editor.")
        result = first.result(timeout=8)
        assert result["content"] == "Assigned.", result
        spawned, snapshot, status = seen
        aid = spawned["agent_id"]
        assert snapshot["status"] == "running" and "wait_deferred" not in snapshot
        if settled:
            assert status["status"] == "completed" and CLOUD in status["content"]
        else:
            assert status.get("wait_deferred") is True and status["agent_id"] == aid, (
                status
            )
            assert (
                status["status"] == "running" and "finish" in status["message"].lower()
            )
            assert rt.subagents.get_agent(aid)["status"] == "running"
    finally:
        release.set()
    rt.subagents.await_result(aid, timeout=5)
    handoffs = [
        m
        for m in rt.store.list_messages(sid)
        if m.get("metadata", {}).get("source") == "subagent_handoff"
    ]
    assert len(handoffs) == 1 and CLOUD in handoffs[0]["content"]
    assert handoffs[0]["metadata"]["agent_id"] == aid


@pytest.mark.parametrize("desktop", ["approved"], indirect=True)
def test_direct_registry_can_join_background_worker(desktop):
    rt, _ = desktop
    specialist(rt)
    launched = rt.tools.execute(
        "delegate_task", {"task": "Review a title", "role": "editor"}
    )
    assert launched.ok, launched.error
    aid = json.loads(launched.output)["agent_id"]
    joined = rt.tools.execute("delegate_status", {"agent_id": aid, "wait": True})
    assert joined.ok, joined.error
    status = json.loads(joined.output)
    assert status["status"] == "completed" and CLOUD in status["content"]


def test_cloud_override_limited_to_explicit_background_specialist(desktop):
    rt, calls = desktop
    assert not rt.bot_roster.list_bots()
    lead = rt.model
    routing = rt.routing.load()
    sid = rt.store.create_session(workspace=str(rt.workspace))["session_id"]

    def chat():
        _, future = rt.coordinator.submit(sid, "Hello")
        result = future.result(timeout=10)
        assert result["verdict"] == "complete", result
        assert LOCAL in result["content"]

    def delegate(role, expected):
        spawned = rt._delegate_task(
            task="Review this outline", role=role, read_only=True
        )
        assert spawned["status"] == "running"
        result = rt.subagents.await_result(spawned["agent_id"], timeout=10)
        assert result["verdict"] == "complete", result
        assert expected in result["content"]

    chat()
    delegate("worker", LOCAL)
    assert not rt.bot_roster.list_bots()
    specialist(rt)
    delegate("editor", CLOUD)
    delegate("reviewer", LOCAL)
    chat()
    assert rt.model is lead
    assert rt.routing.load() == routing
    assert [name for _, name in calls] == [LOCAL, LOCAL, CLOUD, LOCAL, LOCAL]
    assert "api.openai.com" in calls[2][0]
    assert all("127.0.0.1" in url for url, name in calls if name == LOCAL)


@pytest.mark.parametrize("role", ["editor", "Copy Editor"])
def test_disabled_specialist_rejected_before_spawn_and_at_launch(desktop, role):
    rt, calls = desktop
    specialist(rt, enabled=False)
    with pytest.raises(ValueError, match="disabled"):
        rt._delegate_task(task="Review", role=role)
    with pytest.raises(ValueError, match="disabled"):
        rt._build_subagent_loop("probe", role, None)
    assert not rt._subagent_meta and not calls


@pytest.mark.parametrize(
    "change", ["disabled", "removed", "replaced", "new_override", "generic_taken"]
)
def test_queued_worker_never_changes_provider_after_admission(
    desktop, monkeypatch, change
):
    rt, calls = desktop
    if change != "generic_taken":
        specialist(rt)
    original = rt.subagents._loop_factory

    def launch(*args):
        if change in {"removed", "replaced"}:
            rt.bot_roster.remove("editor")
        if change != "removed":
            specialist(
                rt,
                enabled=change != "disabled",
                model="unexpected" if change == "new_override" else CLOUD,
            )
        return original(*args)

    monkeypatch.setattr(rt.subagents, "_loop_factory", launch)
    spawned = rt._delegate_task(task="Review", role="editor")
    with pytest.raises(ValueError, match="disabled|changed"):
        rt.subagents.await_result(spawned["agent_id"], timeout=10)
    assert rt.subagents.get_agent(spawned["agent_id"])["status"] == "failed"
    assert not calls


@pytest.mark.parametrize("role", ["", "reviewer", "editor"])
@pytest.mark.parametrize("change", ["lead", "background", "remove_background"])
def test_queued_inherited_worker_rejects_route_changes(
    desktop, monkeypatch, role, change
):
    rt, calls = desktop
    if role == "editor":
        rt.bot_roster.upsert(bot_id=role, name="Copy Editor", specialty="Review")
    if change == "remove_background":
        select_model(rt, f"openai:{CLOUD}")
        rt.routing.update(background=f"omlx:{LOCAL}")
    original = rt.subagents._loop_factory

    def launch(*args):
        if change == "lead":
            select_model(rt, f"openai:{CLOUD}")
        else:
            rt.routing.update(
                background="" if change == "remove_background" else f"openai:{CLOUD}"
            )
        return original(*args)

    monkeypatch.setattr(rt.subagents, "_loop_factory", launch)
    spawned = rt._delegate_task(task="Review", role=role, read_only=True)
    with pytest.raises(ValueError, match="changed.*Dispatch again"):
        rt.subagents.await_result(spawned["agent_id"], timeout=10)
    assert rt.subagents.get_agent(spawned["agent_id"])["status"] == "failed"
    assert "inherited_route" not in rt._subagent_meta[spawned["agent_id"]]
    assert not calls


@pytest.mark.parametrize("pinned", [False, True])
def test_worker_uses_unchanged_explicit_route_when_lead_changes(
    desktop, monkeypatch, pinned
):
    rt, calls = desktop
    if pinned:
        specialist(rt)
    else:
        rt.routing.update(background=f"omlx:{LOCAL}")
    original = rt.subagents._loop_factory

    def launch(*args):
        select_model(rt, "openai:other-lead")
        return original(*args)

    monkeypatch.setattr(rt.subagents, "_loop_factory", launch)
    spawned = rt._delegate_task(task="Review", role="editor" if pinned else "")
    result = rt.subagents.await_result(spawned["agent_id"], timeout=10)
    assert result["verdict"] == "complete"
    assert [model for _, model in calls] == [CLOUD if pinned else LOCAL]
    assert "inherited_route" not in rt._subagent_meta[spawned["agent_id"]]


@pytest.mark.parametrize("restore", [True, False])
def test_background_resolution_cannot_use_a_transient_cloud_setting(
    desktop, monkeypatch, restore
):
    rt, calls = desktop
    resolver = rt._background_model
    seen = []

    def resolve(**kwargs):
        seen.append(True)
        rt.routing.update(background=f"openai:{CLOUD}")
        try:
            return resolver(**kwargs)
        finally:
            if restore:
                rt.routing.update(background="")

    monkeypatch.setattr(rt, "_background_model", resolve)
    if not restore:
        spawned = rt._delegate_task(task="Review this private note", read_only=True)
        with pytest.raises(ValueError, match="changed"):
            rt.subagents.await_result(spawned["agent_id"], timeout=5)
        assert seen == [True] and not calls
        return
    result = rt._delegate_task(
        task="Review this private note", read_only=True, wait=True
    )
    assert seen == [True]
    assert result["verdict"] == "complete"
    assert [model for _, model in calls] == [LOCAL]


@pytest.mark.parametrize("change", ["disabled", "removed", "repinned", "permissions"])
def test_specialist_revalidated_after_worker_setup(desktop, monkeypatch, change):
    rt, calls = desktop
    specialist(rt)
    tools = subagent_loop_builder.tools_for_workspace

    def setup(*args, **kwargs):
        if change == "removed":
            rt.bot_roster.remove("editor")
        elif change == "permissions":
            rt.bot_roster.upsert(
                bot_id="editor",
                name="Copy Editor",
                specialty="Review",
                model_override=f"openai:{CLOUD}",
                disabled_tools=["write_file"],
            )
        else:
            specialist(
                rt,
                enabled=change != "disabled",
                model="different" if change == "repinned" else CLOUD,
            )
        return tools(*args, **kwargs)

    monkeypatch.setattr(subagent_loop_builder, "tools_for_workspace", setup)
    spawned = rt._delegate_task(task="Review this note", role="editor")
    with pytest.raises(ValueError, match="disabled|changed"):
        rt.subagents.await_result(spawned["agent_id"], timeout=10)
    assert rt.subagents.get_agent(spawned["agent_id"])["status"] == "failed"
    assert not calls


def test_autonomous_worker_uses_admitted_route_for_resource_policy(
    desktop, monkeypatch
):
    rt, calls = desktop
    rt.routing.update(background=f"omlx:{LOCAL}", jev_local_model=f"omlx:{LOCAL}")
    load = rt.routing.load
    snapshots = []

    def counted_load():
        snapshots.append(load())
        return snapshots[-1]

    monkeypatch.setattr(rt.routing, "load", counted_load)
    route = capture_worker_route(rt, None, is_autonomous=True)["inherited_route"]
    model = route.launch(rt)
    assert model.model_id == f"omlx:{LOCAL}"
    assert len(snapshots) == 2  # admission and pre-launch validation
    rt.routing.update(coding_model=f"openai:{CLOUD}")
    with pytest.raises(ValueError, match="changed"):
        route.launch(rt)
    assert not calls


def test_offline_cannot_dispatch_even_a_configured_specialist(desktop):
    rt, calls = desktop
    specialist(rt)
    rt.model = ReplayModel(
        [
            {
                "tool_calls": [
                    {
                        "id": "dispatch",
                        "name": "delegate_task",
                        "arguments": {"task": "Review", "role": "editor"},
                    }
                ]
            },
            {"content": "Local only."},
        ],
        model_id="local/proof",
    )
    sid = rt.store.create_session(workspace=str(rt.workspace))["session_id"]
    _, future = rt.coordinator.submit(
        sid, "Review this", client_controls={"offline_only": True}
    )
    result = future.result(timeout=10)
    assert "delegate_task" not in str(rt.model.calls[0]["kwargs"]["tools"])
    assert any(
        c["tool"] == "delegate_task" and not c["ok"] for c in result["tool_calls"]
    )
    assert not rt._subagent_meta and not calls


@pytest.mark.parametrize(
    ("tool", "role"),
    [
        ("delegate_task", "worker"),
        ("dispatch_autonomous_work", "autonomous_worker"),
        ("http", "autonomous_worker"),
    ],
)
def test_implicit_role_is_generic_even_when_a_specialist_shares_its_name(
    desktop, tool, role
):
    rt, calls = desktop
    rt.bot_roster.upsert(
        bot_id=role,
        name="Reviewer",
        specialty="Review",
        model_override=f"openai:{CLOUD}",
    )

    def run(**kwargs):
        payload = {"task": "Review the outline", **kwargs}
        if tool == "http":
            record = autonomy_subagents_http(rt, "dispatch", payload)
        else:
            response = rt.tools.execute(tool, payload)
            assert response.ok, response.error
            record = json.loads(response.output)
        assert record["role"] == role and record["status"] == "running"
        result = rt.subagents.await_result(record["agent_id"], timeout=10)
        assert result["verdict"] == "complete"
        return result["content"]

    assert LOCAL in run()
    assert CLOUD in run(role=role)
    assert [name for _, name in calls] == [LOCAL, CLOUD]
