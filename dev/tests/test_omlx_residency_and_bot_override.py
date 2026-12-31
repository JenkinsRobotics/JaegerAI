"""Cross-engine single-heavy-model residency proofs (Ollama <-> oMLX) & per-bot `model_override` tests."""

from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import threading
import urllib.parse
from pathlib import Path
from typing import Any

import pytest

from jaeger_gateway.runtime import ModularGatewayRuntime
from jaeger_gateway.runtime_modules.runtime_bootstrap import register_default_residency_backends
from jaeger_gateway.runtime_modules.subagent_loop_builder import guard_local_model_port
from jaeger_gateway.runtime_modules.turn_model_router import infer_model_provider
from jaeger_models import (
    OmlxLocalModel,
    ReplayModel,
    StickyFallbackModel,
    build_default_model,
    estimate_local_model_gb,
    infer_local_model_backend,
    is_cloud_model_id,
    is_local_heavy_model,
)
from jaeger_orchestration import PriorityTier, ResourceGovernor


class _CrossEngineTracker:
    """Thread-safe ground-truth residency state shared across fake Ollama & fake oMLX HTTP servers."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.ollama_loaded: set[str] = set()
        self.omlx_loaded: set[str] = set()
        self.omlx_pinned: set[str] = set()
        self.omlx_ignore_unload = False
        self.ssd_offload = True
        self.omlx_required_admin_key = "test-omlx-admin-key"
        self.max_concurrent_resident = 0
        self.events: list[tuple[str, str]] = []
        self.ollama_chat_barrier: threading.Event | None = None
        self.ollama_chat_entered = threading.Event()

    def _record_watermark_locked(self) -> None:
        total = len(self.ollama_loaded) + len(self.omlx_loaded)
        if total > self.max_concurrent_resident:
            self.max_concurrent_resident = total


def _start_fake_ollama(tracker: _CrossEngineTracker) -> tuple[ThreadingHTTPServer, str]:
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, _fmt: str, *_args: Any) -> None:
            return

        def _send_json(self, code: int, payload: Any) -> None:
            raw = json.dumps(payload).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self) -> None:
            if self.path == "/api/ps":
                with tracker.lock:
                    models = [
                        {"name": m, "model": m, "size": 7_000_000_000, "size_vram": 6_500_000_000}
                        for m in sorted(tracker.ollama_loaded)
                    ]
                self._send_json(200, {"models": models})
                return
            if self.path == "/api/tags":
                self._send_json(200, {"models": []})
                return
            self._send_json(404, {"error": "not found"})

        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length") or "0")
            body = json.loads(self.rfile.read(length).decode("utf-8") or "{}")
            if self.path == "/api/show":
                self._send_json(200, {"model_info": {"general.context_length": 32768}})
                return
            if self.path == "/api/chat":
                model = str(body.get("model") or "").strip()
                keep_alive = body.get("keep_alive")
                if keep_alive == 0:
                    with tracker.lock:
                        tracker.ollama_loaded.discard(model)
                        tracker.events.append(("ollama_unload", model))
                    self._send_json(200, {"model": model, "done": True})
                    return
                with tracker.lock:
                    tracker.ollama_loaded.add(model)
                    tracker._record_watermark_locked()
                    tracker.events.append(("ollama_chat", model))
                    barrier = tracker.ollama_chat_barrier
                tracker.ollama_chat_entered.set()
                if barrier is not None:
                    barrier.wait(timeout=5.0)
                if body.get("stream"):
                    chunk = json.dumps({
                        "model": model,
                        "message": {"role": "assistant", "content": f"ollama-reply:{model}"},
                        "done": True,
                        "prompt_eval_count": 12,
                        "eval_count": 6,
                    }).encode("utf-8") + b"\n"
                    self.send_response(200)
                    self.send_header("Content-Type", "application/x-ndjson")
                    self.send_header("Content-Length", str(len(chunk)))
                    self.end_headers()
                    self.wfile.write(chunk)
                    return
                self._send_json(
                    200,
                    {
                        "model": model,
                        "message": {"role": "assistant", "content": f"ollama-reply:{model}"},
                        "done": True,
                        "prompt_eval_count": 12,
                        "eval_count": 6,
                    },
                )
                return
            self._send_json(404, {"error": "not found"})

    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_port}"


def _start_fake_omlx(tracker: _CrossEngineTracker) -> tuple[ThreadingHTTPServer, str]:
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, _fmt: str, *_args: Any) -> None:
            return

        def _send_json(self, code: int, payload: Any) -> None:
            raw = json.dumps(payload).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def _check_admin_auth(self) -> bool:
            req_key = tracker.omlx_required_admin_key
            if not req_key:
                return True
            auth = (self.headers.get("Authorization") or "").strip()
            return auth == f"Bearer {req_key}"

        def do_GET(self) -> None:
            if self.path == "/admin/api/models":
                if not self._check_admin_auth():
                    self._send_json(401, {"error": "admin API key required"})
                    return
                with tracker.lock:
                    rows = [
                        {
                            "id": m,
                            "name": m,
                            "status": "loaded",
                            "loaded_memory_gb": 16.8,
                            "pinned": m in tracker.omlx_pinned,
                        }
                        for m in sorted(tracker.omlx_loaded)
                    ]
                    checkpoint = "mlx-community/Qwen4-35B-A3B-oQ3e-mtp"
                    if checkpoint not in tracker.omlx_loaded:
                        rows.append({"id": checkpoint, "status": "unloaded"})
                    for row in rows:
                        if row["id"] == checkpoint:
                            row["qwen4_ple_ssd_offload_supported"] = True
                            row["settings"] = {"qwen4_ple_ssd_offload": tracker.ssd_offload}
                self._send_json(200, {"models": rows, "total_loaded_memory_gb": 16.8 * len(tracker.omlx_loaded)})
                return
            self._send_json(404, {"error": "not found"})

        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length") or "0")
            raw_body = self.rfile.read(length).decode("utf-8") if length else "{}"
            body = json.loads(raw_body or "{}")
            if self.path.startswith("/admin/api/models/") and self.path.endswith("/unload"):
                if not self._check_admin_auth():
                    self._send_json(401, {"error": "admin API key required"})
                    return
                encoded_id = self.path[len("/admin/api/models/") : -len("/unload")]
                model_id = urllib.parse.unquote(encoded_id)
                with tracker.lock:
                    tracker.events.append(("omlx_unload", model_id))
                    if model_id not in tracker.omlx_loaded:
                        self._send_json(400, {"error": "Model not loaded"})
                        return
                    if not tracker.omlx_ignore_unload:
                        tracker.omlx_loaded.discard(model_id)
                self._send_json(200, {"ok": True, "unloaded": model_id})
                return
            if self.path == "/v1/chat/completions":
                model = str(body.get("model") or "").strip()
                with tracker.lock:
                    tracker.omlx_loaded.add(model)
                    tracker._record_watermark_locked()
                    tracker.events.append(("omlx_chat", model))
                if body.get("stream"):
                    chunks = (
                        f"data: {json.dumps({'choices': [{'delta': {'content': f'omlx-reply:{model}'}}]})}\n\n"
                        f"data: {json.dumps({'choices': [], 'usage': {'prompt_tokens': 14, 'completion_tokens': 7}})}\n\n"
                        "data: [DONE]\n\n"
                    ).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "text/event-stream")
                    self.send_header("Content-Length", str(len(chunks)))
                    self.end_headers()
                    self.wfile.write(chunks)
                    return
                self._send_json(
                    200,
                    {
                        "id": "chatcmpl_omlx_1",
                        "choices": [{"message": {"role": "assistant", "content": f"omlx-reply:{model}"}}],
                        "usage": {"prompt_tokens": 14, "completion_tokens": 7},
                    },
                )
                return
            self._send_json(404, {"error": "not found"})

    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_port}"


def test_model_provider_and_local_backend_classification(monkeypatch) -> None:
    qwen4_id = "omlx:mlx-community/Qwen4-35B-A3B-oQ3e-mtp"
    assert infer_local_model_backend(qwen4_id) == "omlx"
    assert is_local_heavy_model(qwen4_id) is True
    assert is_cloud_model_id(qwen4_id) is False
    assert infer_model_provider(qwen4_id) == "omlx_local"
    assert estimate_local_model_gb(qwen4_id) > 24.0

    monkeypatch.setenv("OMLX_BASE_URL", "http://127.0.0.1:8000")
    mod = build_default_model(model=qwen4_id)
    assert isinstance(mod, OmlxLocalModel)
    assert mod.model_id == qwen4_id
    assert mod.profile().provider == "omlx_local"

    # Regression: mlx:/gguf: with `/` must NOT be misclassified as openrouter cloud!
    assert infer_local_model_backend("mlx:mlx-community/Qwen3-8B-4bit") == "local_engine"
    assert infer_model_provider("mlx:mlx-community/Qwen3-8B-4bit") == "local_mlx"
    assert infer_local_model_backend("gguf:gemma-4-E4B-it-Q4_K_M") == "local_engine"
    assert infer_model_provider("gguf:gemma-4-E4B-it-Q4_K_M") == "local_gguf"
    assert infer_local_model_backend("qwen3.5:9b") == "ollama"
    assert infer_local_model_backend("ollama:qwen3-vl:8b-instruct") == "ollama"

    # Cloud models never claim a local heavy-model slot
    for cloud in (
        "deepseek-v4-pro:0813-cloud",
        "gpt-oss:120b-cloud",
        "anthropic:claude-sonnet-4-5",
        "openai:gpt-5",
        "gemini:gemini-2.5-pro",
        "openrouter:anthropic/claude-3.7-sonnet",
        "anthropic/claude-3.7-sonnet",
    ):
        assert infer_local_model_backend(cloud) is None
        assert is_local_heavy_model(cloud) is False

    # Oversized 70B local model is rejected by 24 GB cap on 32 GB Mac
    gov = ResourceGovernor(memory_cap_gb=24.0)
    ok, reason = gov.acquire_heavy_model(
        "omlx:mlx-community/Qwen4-35B-A3B-oQ3e-mtp",
        tier=PriorityTier.OWNER_WORK,
        estimated_gb=estimate_local_model_gb("omlx:mlx-community/Qwen4-35B-A3B-oQ3e-mtp"),
        backend="omlx",
    )
    assert ok is False
    assert "exceeds_memory_cap_gb" in reason


def test_real_http_cross_engine_ollama_and_omlx_single_residency_invariant(tmp_path: Path, monkeypatch) -> None:
    tracker = _CrossEngineTracker()
    ollama_srv, ollama_url = _start_fake_ollama(tracker)
    omlx_srv, omlx_url = _start_fake_omlx(tracker)
    qwen4_id = "omlx:mlx-community/Qwen4-35B-A3B-oQ3e-mtp"
    qwen4_bare = "mlx-community/Qwen4-35B-A3B-oQ3e-mtp"

    monkeypatch.setenv("OLLAMA_HOST", ollama_url)
    monkeypatch.setenv("OMLX_BASE_URL", omlx_url)
    monkeypatch.setenv("OMLX_API_KEY", tracker.omlx_required_admin_key)

    rt = ModularGatewayRuntime(state_dir=tmp_path / "state", workspace=tmp_path, portable_core=True)
    try:
        register_default_residency_backends(
            rt.governor,
            include_network_engines=True,
            ollama_url=ollama_url,
            omlx_url=omlx_url,
            omlx_api_key=tracker.omlx_required_admin_key,
        )
        rt.bot_roster.upsert(
            bot_id="local_ollama",
            name="Local Ollama",
            specialty="Fast local Ollama worker",
            model_override="ollama:qwen3.5:9b",
        )
        rt.bot_roster.upsert(
            bot_id="local_qwen4",
            name="Local Qwen4",
            specialty="Heavy local oMLX Qwen4-35B specialist",
            model_override=qwen4_id,
        )

        # 1) Subagent on @local_ollama honors model_override & loads Ollama qwen3.5:9b
        loop_ollama = rt._build_subagent_loop("sub_ol_1", "local_ollama", None, is_autonomous=False)
        res1 = loop_ollama.run_turn("Ping Ollama")
        assert "ollama-reply:qwen3.5:9b" in res1["content"]
        assert tracker.ollama_loaded == {"qwen3.5:9b"}
        assert tracker.omlx_loaded == set()

        # 2) Subagent on @local_qwen4 MUST actively unload Ollama BEFORE loading oMLX Qwen4-35B!
        loop_omlx = rt._build_subagent_loop("sub_om_1", "local_qwen4", None, is_autonomous=False)
        res2 = loop_omlx.run_turn("Ping oMLX")
        assert f"omlx-reply:{qwen4_bare}" in res2["content"]
        assert tracker.ollama_loaded == set()
        assert tracker.omlx_loaded == {qwen4_bare}

        # 3) Direct Gateway chat on sess_bot_local_ollama MUST evict oMLX BEFORE loading Ollama!
        rt.store.create_session(session_id="sess_bot_local_ollama", title="Direct Chat · Local Ollama")
        _rid3, fut3 = rt.coordinator.submit("sess_bot_local_ollama", "Direct Ollama turn")
        res3 = fut3.result(timeout=10.0)
        assert "ollama-reply:qwen3.5:9b" in res3["content"]
        assert res3.get("task_route") == "bot:local_ollama"
        assert tracker.omlx_loaded == set()
        assert tracker.ollama_loaded == {"qwen3.5:9b"}

        # 4) Direct Gateway chat on sess_bot_local_qwen4 MUST evict Ollama BEFORE loading oMLX!
        rt.store.create_session(session_id="sess_bot_local_qwen4", title="Direct Chat · Local Qwen4")
        _rid4, fut4 = rt.coordinator.submit("sess_bot_local_qwen4", "Direct oMLX turn")
        res4 = fut4.result(timeout=10.0)
        assert f"omlx-reply:{qwen4_bare}" in res4["content"]
        assert res4.get("task_route") == "bot:local_qwen4"
        assert tracker.ollama_loaded == set()
        assert tracker.omlx_loaded == {qwen4_bare}

        # 5) Cloud Main Chat turn must NOT grab a heavy-model slot or evict warm oMLX!
        cloud_model = ReplayModel([{"content": "cloud-ok", "tool_calls": []}], model_id="deepseek-v4-pro:0813-cloud")
        cloud_model.model_id = "deepseek-v4-pro:0813-cloud"  # type: ignore[attr-defined]
        rt.model = cloud_model
        rt.store.create_session(session_id="sess_cloud_main", title="Main Chat")
        _rid5, fut5 = rt.coordinator.submit("sess_cloud_main", "Hello cloud")
        res5 = fut5.result(timeout=10.0)
        assert res5["content"] == "cloud-ok"
        assert tracker.omlx_loaded == {qwen4_bare}

        # INVARIANT: Across every engine switch & every HTTP call, NEVER more than 1 heavy model resident!
        assert tracker.max_concurrent_resident == 1
        assert ("ollama_unload", "qwen3.5:9b") in tracker.events
        assert ("omlx_unload", qwen4_bare) in tracker.events
    finally:
        rt.close()
        ollama_srv.shutdown()
        omlx_srv.shutdown()


def test_fail_closed_when_omlx_refuses_eviction_or_lacks_admin_auth(tmp_path: Path, monkeypatch) -> None:
    tracker = _CrossEngineTracker()
    ollama_srv, ollama_url = _start_fake_ollama(tracker)
    omlx_srv, omlx_url = _start_fake_omlx(tracker)
    qwen4_bare = "mlx-community/Qwen4-35B-A3B-oQ3e-mtp"
    tracker.omlx_loaded.add(qwen4_bare)
    tracker.max_concurrent_resident = 1

    monkeypatch.setenv("OLLAMA_HOST", ollama_url)
    monkeypatch.setenv("OMLX_BASE_URL", omlx_url)

    try:
        # Case A: Wrong / missing oMLX admin key (HTTP 401) -> FAIL CLOSED, Ollama NEVER loads!
        gov_auth = ResourceGovernor(memory_cap_gb=24.0)
        register_default_residency_backends(
            gov_auth,
            include_network_engines=True,
            ollama_url=ollama_url,
            omlx_url=omlx_url,
            omlx_api_key="wrong-subkey",
        )
        ok_a, reason_a = gov_auth.acquire_heavy_model("qwen3.5:9b", tier=PriorityTier.OWNER_WORK, backend="ollama")
        assert ok_a is False
        assert "residency_probe_failed:omlx" in reason_a
        assert "OMLX_API_KEY" in reason_a

        # Case B: oMLX model is pinned -> FAIL CLOSED, refuses to load Ollama alongside it!
        tracker.omlx_pinned.add(qwen4_bare)
        gov_pin = ResourceGovernor(memory_cap_gb=24.0)
        register_default_residency_backends(
            gov_pin,
            include_network_engines=True,
            ollama_url=ollama_url,
            omlx_url=omlx_url,
            omlx_api_key=tracker.omlx_required_admin_key,
        )
        ok_b, reason_b = gov_pin.acquire_heavy_model("qwen3.5:9b", tier=PriorityTier.OWNER_WORK, backend="ollama")
        assert ok_b is False
        assert "eviction_failed:omlx" in reason_b
        assert "pinned" in reason_b
        tracker.omlx_pinned.clear()

        # Case C: oMLX accepts /unload HTTP 200 but model STILL stays loaded -> post-unload probe catches it!
        tracker.omlx_ignore_unload = True
        ok_c, reason_c = gov_pin.acquire_heavy_model("qwen3.5:9b", tier=PriorityTier.OWNER_WORK, backend="ollama")
        assert ok_c is False
        assert "eviction_failed:omlx" in reason_c
        assert tracker.ollama_loaded == set()
        assert tracker.max_concurrent_resident == 1
    finally:
        ollama_srv.shutdown()
        omlx_srv.shutdown()


def test_concurrent_ollama_and_omlx_bots_cannot_double_load(tmp_path: Path, monkeypatch) -> None:
    tracker = _CrossEngineTracker()
    barrier = threading.Event()
    tracker.ollama_chat_barrier = barrier
    ollama_srv, ollama_url = _start_fake_ollama(tracker)
    omlx_srv, omlx_url = _start_fake_omlx(tracker)
    qwen4_id = "omlx:mlx-community/Qwen4-35B-A3B-oQ3e-mtp"

    monkeypatch.setenv("OLLAMA_HOST", ollama_url)
    monkeypatch.setenv("OMLX_BASE_URL", omlx_url)
    monkeypatch.setenv("OMLX_API_KEY", tracker.omlx_required_admin_key)

    rt = ModularGatewayRuntime(state_dir=tmp_path / "state", workspace=tmp_path, portable_core=True)
    try:
        register_default_residency_backends(
            rt.governor,
            include_network_engines=True,
            ollama_url=ollama_url,
            omlx_url=omlx_url,
            omlx_api_key=tracker.omlx_required_admin_key,
        )
        rt.bot_roster.upsert(bot_id="b_ol", name="OL", specialty="Ollama", model_override="ollama:qwen3.5:9b")
        rt.bot_roster.upsert(bot_id="b_om", name="OM", specialty="oMLX", model_override=qwen4_id)

        loop_ol = rt._build_subagent_loop("sub_c1", "b_ol", None, is_autonomous=False)
        loop_om = rt._build_subagent_loop("sub_c2", "b_om", None, is_autonomous=False)

        first_out: dict[str, Any] = {}

        def _run_first() -> None:
            first_out["res"] = loop_ol.run_turn("Hold Ollama slot")

        t1 = threading.Thread(target=_run_first, daemon=True)
        t1.start()
        assert tracker.ollama_chat_entered.wait(timeout=5.0)

        # While @b_ol holds the active heavy-model lease, @b_om MUST fail closed (busy_with) and NEVER load oMLX!
        with pytest.raises(RuntimeError, match="busy_with:qwen3.5:9b"):
            loop_om._model.complete([{"role": "user", "content": "Try concurrent oMLX"}])  # noqa: SLF001
        assert tracker.omlx_loaded == set()
        assert tracker.max_concurrent_resident == 1

        # Release @b_ol -> now @b_om evicts Ollama and succeeds cleanly with max_concurrent_resident still == 1
        barrier.set()
        t1.join(timeout=5.0)
        assert "ollama-reply:qwen3.5:9b" in first_out["res"]["content"]

        res_om = loop_om.run_turn("Now run oMLX")
        assert "omlx-reply:" in res_om["content"]
        assert tracker.ollama_loaded == set()
        assert tracker.max_concurrent_resident == 1
    finally:
        barrier.set()
        rt.close()
        ollama_srv.shutdown()
        omlx_srv.shutdown()


def test_qwen4_memory_requires_the_matching_server_and_enabled_offload() -> None:
    tracker = _CrossEngineTracker()
    server, url = _start_fake_omlx(tracker)
    mid = "omlx:mlx-community/Qwen4-35B-A3B-oQ3e-mtp"
    model = OmlxLocalModel(mid, base_url=url, api_key=tracker.omlx_required_admin_key)
    guarded = guard_local_model_port(model, governor=ResourceGovernor(memory_cap_gb=24.0),
                                     owner_tag="fixture", is_autonomous=False)
    try:
        assert estimate_local_model_gb(mid, model=model) == 19.0
        assert estimate_local_model_gb(mid, model=OmlxLocalModel(mid, base_url=url, api_key="wrong")) > 24
        assert estimate_local_model_gb(mid.replace("oQ3e", "oQ4e"), model=model) > 24
        tracker.ssd_offload = False
        with pytest.raises(RuntimeError, match="exceeds_memory_cap"):
            guarded.complete([{"role":"user", "content":"hello"}])
        assert not tracker.omlx_loaded
    finally:
        server.shutdown()
        server.server_close()


def test_cloud_primary_with_local_fallback_guards_local_leg() -> None:
    gov = ResourceGovernor(memory_cap_gb=24.0)
    calls: list[str] = []
    orig_acq = gov.acquire_heavy_model
    orig_rel = gov.release_heavy_model

    def _spy_acq(model_id: str, **kw: Any):
        calls.append(f"acq:{model_id}:{kw.get('backend')}")
        return orig_acq(model_id, **kw)

    def _spy_rel(model_id: str | None = None):
        calls.append(f"rel:{model_id}")
        return orig_rel(model_id)

    gov.acquire_heavy_model = _spy_acq  # type: ignore[method-assign]
    gov.release_heavy_model = _spy_rel  # type: ignore[method-assign]

    class _FailingCloud:
        name = "ollama:deepseek-v4-pro:0813-cloud"
        model_id = "deepseek-v4-pro:0813-cloud"

        def complete(self, _messages: Any, **_kw: Any) -> Any:
            raise RuntimeError("HTTP 503 cloud overloaded")

    local_omlx = ReplayModel([{"content": "fallback-omlx-ok", "tool_calls": []}], model_id="omlx:Qwen3-8B-4bit")
    local_omlx.model_id = "omlx:Qwen3-8B-4bit"  # type: ignore[attr-defined]
    wrapped = guard_local_model_port(
        StickyFallbackModel(primary=_FailingCloud(), fallbacks=(local_omlx,)),
        governor=gov,
        owner_tag="sess_fb",
        is_autonomous=False,
    )
    out = wrapped.complete([{"role": "user", "content": "hi"}])
    assert out["content"] == "fallback-omlx-ok"
    assert calls == [
        "acq:omlx:Qwen3-8B-4bit:omlx",
        "rel:omlx:Qwen3-8B-4bit",
    ]


def test_local_engine_and_omlx_cross_engine_eviction_and_snapshot(monkeypatch) -> None:
    import jaeger_models.local_engine as local_engine

    tracker = _CrossEngineTracker()
    ollama_srv, ollama_url = _start_fake_ollama(tracker)
    omlx_srv, omlx_url = _start_fake_omlx(tracker)
    qwen4_id = "omlx:mlx-community/Qwen4-35B-A3B-oQ3e-mtp"
    qwen4_bare = "mlx-community/Qwen4-35B-A3B-oQ3e-mtp"

    gov = ResourceGovernor(memory_cap_gb=24.0)
    register_default_residency_backends(
        gov,
        include_network_engines=True,
        ollama_url=ollama_url,
        omlx_url=omlx_url,
        omlx_api_key=tracker.omlx_required_admin_key,
    )
    assert gov.snapshot()["residency_backends"] == ["local_engine", "ollama", "omlx"]

    try:
        # Simulate an in-process MLX model currently resident in local_engine
        with local_engine._RESIDENT_LOCK:  # noqa: SLF001
            local_engine._RESIDENT_SLOT.update({  # noqa: SLF001
                "key": "mlx:fake-qwen3-8b",
                "runtime": "mlx",
                "model_id": "mlx:mlx-community/Qwen3-8B-4bit",
                "size_gb": 5.2,
                "payload": object(),
            })
        assert len(local_engine.list_resident_local_models()) == 1

        # Acquiring oMLX MUST evict in-process local_engine FIRST and verify it cleared
        ok, status = gov.acquire_heavy_model(qwen4_id, tier=PriorityTier.OWNER_WORK, estimated_gb=17.5, backend="omlx")
        assert ok is True
        assert "mlx:mlx-community/Qwen3-8B-4bit" in status
        assert local_engine.list_resident_local_models() == []
        gov.release_heavy_model(qwen4_id)

        # Now simulate oMLX loaded and call evict_all_resident() (e.g. Droid sleep)
        tracker.omlx_loaded.add(qwen4_bare)
        ev_ok, evicted, ev_err = gov.evict_all_resident(reason="droid_sleep")
        assert ev_ok is True
        assert ev_err == ""
        assert any(qwen4_bare in item for item in evicted)
        assert tracker.omlx_loaded == set()
    finally:
        local_engine.unload_resident_local_model()
        ollama_srv.shutdown()
        omlx_srv.shutdown()


def test_concurrent_same_model_lease_refcount_prevents_premature_eviction() -> None:
    gov = ResourceGovernor(memory_cap_gb=24.0)
    qwen4_id = "omlx:mlx-community/Qwen4-35B-A3B-oQ3e-mtp"

    ok1, _ = gov.acquire_heavy_model(qwen4_id, tier=PriorityTier.OWNER_WORK, owner_tag="tab_1", estimated_gb=17.5, backend="omlx")
    ok2, _ = gov.acquire_heavy_model(qwen4_id, tier=PriorityTier.OWNER_WORK, owner_tag="tab_2", estimated_gb=17.5, backend="omlx")
    assert ok1 is True and ok2 is True
    assert gov.snapshot()["active_heavy_model"]["lease_refs"] == 2

    # First tab finishes -> second tab still holds the lease, so Ollama MUST still see busy_with!
    gov.release_heavy_model(qwen4_id)
    assert gov.snapshot()["active_heavy_model"]["lease_refs"] == 1
    ok_conflict, reason_conflict = gov.acquire_heavy_model("qwen3.5:9b", tier=PriorityTier.OWNER_WORK, backend="ollama")
    assert ok_conflict is False
    assert "busy_with:" in reason_conflict

    # Second tab finishes -> lease clears and Ollama can now acquire
    gov.release_heavy_model(qwen4_id)
    assert gov.snapshot()["active_heavy_model"] is None
    ok_ol1, _ = gov.acquire_heavy_model("ollama:qwen3.5:9b", tier=PriorityTier.OWNER_WORK, backend="ollama")
    ok_ol2, _ = gov.acquire_heavy_model("qwen3.5:9b", tier=PriorityTier.OWNER_WORK, backend="ollama")
    assert ok_ol1 is True and ok_ol2 is True
    assert gov.snapshot()["active_heavy_model"]["lease_refs"] == 2
    gov.release_heavy_model("qwen3.5:9b")
    assert gov.snapshot()["active_heavy_model"]["lease_refs"] == 1
    gov.release_heavy_model("ollama:qwen3.5:9b")
    assert gov.snapshot()["active_heavy_model"] is None
