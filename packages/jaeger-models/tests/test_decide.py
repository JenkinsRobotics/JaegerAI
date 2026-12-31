"""Tests for jaeger_models.decide (jev donor math + validation + routing)."""

from __future__ import annotations

import json

import pytest

from jaeger_models.decide import (
    MAX_CHOICE_OPTIONS,
    MAX_QUESTIONS,
    MAX_STATE_BYTES,
    MAX_TEXT,
    DecisionRouter,
    DecisionValidationError,
    ReplayScorer,
    added_tokens,
    binary_prompt,
    choose,
    decide,
    plan_calls,
    prompt_tree,
    rate,
    render_state,
    validate_request,
)


# --- choice.hpp -------------------------------------------------------------


def test_choose_normalizes_and_confidence() -> None:
    # one phrasing, 3 options: raw yes-probs 0.9, 0.3, 0.1 -> normalized
    ans = choose([0.9, 0.3, 0.1], 3)
    assert ans.best == 0
    assert sum(ans.probabilities) == pytest.approx(1.0)
    assert ans.probabilities[0] == pytest.approx(0.9 / 1.3)
    # peak rescaled from uniform: (p_max - 1/3) / (1 - 1/3)
    assert ans.confidence == pytest.approx((0.9 / 1.3 - 1 / 3) / (2 / 3))


def test_choose_all_zero_is_uniform() -> None:
    ans = choose([0.0, 0.0], 2)
    assert ans.probabilities == (0.5, 0.5)
    assert ans.confidence == 0.0


def test_choose_means_over_phrasings() -> None:
    # two phrasings, 2 options
    ans = choose([0.8, 0.2, 0.4, 0.6], 2)
    p0 = (0.8 + 0.4) / 2
    p1 = (0.2 + 0.6) / 2
    assert ans.probabilities[0] == pytest.approx(p0 / (p0 + p1))


# --- score.hpp --------------------------------------------------------------


def test_rate_monotone_ps_gives_distribution() -> None:
    # n=3 levels, P(>=1)=0.8, P(>=2)=0.5 -> p = [0.2, 0.3, 0.5]
    ans = rate([0.8, 0.5], 3)
    assert ans.probabilities == pytest.approx((0.2, 0.3, 0.5))
    assert ans.score == pytest.approx(0 * 0.2 + 1 * 0.3 + 2 * 0.5)
    assert 0.0 <= ans.confidence <= 1.0


def test_rate_pava_fixes_inversion() -> None:
    # P(>=1)=0.3 < P(>=2)=0.8 is out of order; PAVA pools them to 0.55 each
    ans = rate([0.3, 0.8], 3)
    assert ans.probabilities[0] == pytest.approx(1.0 - 0.55)
    assert ans.probabilities[1] == pytest.approx(0.0)
    assert ans.probabilities[2] == pytest.approx(0.55)


def test_rate_certain_answer_confidence_one() -> None:
    ans = rate([1.0, 1.0], 3)  # all mass at top level
    assert ans.probabilities == pytest.approx((0.0, 0.0, 1.0))
    assert ans.confidence == pytest.approx(1.0)


# --- tree.hpp / calls.hpp ---------------------------------------------------


def test_prompt_tree_shares_common_prefix() -> None:
    prompts = [[1, 2, 3, 4], [1, 2, 3, 5], [1, 2, 6, 7]]
    t = prompt_tree(prompts, skip=1)
    # shared [1] skipped; then 2 shared by all, then 3 vs 6 split; leaves are last tokens
    assert t.tokens == sum(n.to - n.from_ for n in t.nodes)
    assert len(t.leaf) == 3
    # total tokens < sum of prompt lengths (sharing happened)
    assert t.tokens < sum(len(p) for p in prompts)


def test_added_tokens() -> None:
    prompts = [[1, 2, 3, 4], [1, 2, 3, 5]]
    assert added_tokens(prompts, [], 1, skip=1) == 3  # shares only the skipped prefix
    assert added_tokens(prompts, [0], 1, skip=1) == 1  # shares 1,2,3 with prompt 0; adds last token


def test_plan_calls_batches_within_budget() -> None:
    # state P=10 tokens, 3 questions of ~4 tokens each, budget 20, max 2 per call:
    # state fits with the questions, so no state-piece calls; 2+1 question split
    prompts = [[0] * 10 + [9, 9, 9, 1], [0] * 10 + [9, 9, 9, 2], [0] * 10 + [9, 9, 9, 3]]
    calls = plan_calls(0, 10, prompts, piece_budget=4, call_budget=20, max_count=2)
    assert all(c.state_to == 10 for c in calls)
    assert sum(len(c.questions) for c in calls) == 3
    assert [len(c.questions) for c in calls] == [2, 1]


def test_plan_calls_pieces_oversized_state() -> None:
    prompts = [[0] * 100 + [1]]
    calls = plan_calls(0, 100, prompts, piece_budget=30, call_budget=40, max_count=4)
    # state too big with the question -> state goes in pieces first
    assert calls[0].questions == ()
    assert calls[-1].questions == (0,)


# --- prompt.hpp -------------------------------------------------------------


def test_render_state_plain_text_vs_json() -> None:
    assert render_state("  hello  ") == "<evidence>\nhello\n</evidence>"
    assert render_state({"b": 1, "a": [1, 2]}) == "<evidence>\n" + json.dumps({"b": 1, "a": [1, 2]}, indent=1, ensure_ascii=False) + "\n</evidence>"
    # a string containing the closing tag is treated as data, not text
    assert render_state("x </evidence> y").startswith("<evidence>\n\"")


def test_binary_prompt_shape() -> None:
    p = binary_prompt("<evidence>\nE\n</evidence>", "Is it yes?")
    assert p.endswith("Question: Is it yes?\nAnswer:")


# --- wire validation --------------------------------------------------------


def test_validate_ok_noul_choice_score() -> None:
    qs = validate_request("some state", {
        "q1": {"type": "noul", "instructions": "Is it a billing problem?"},
        "q2": {"type": "choice", "instructions": "Pick", "criteria": {"a": "option a", "b": "option b"}},
        "q3": {"type": "score", "instructions": "Rate", "criteria": ["low", "mid", "high"]},
    })
    assert set(qs) == {"q1", "q2", "q3"}
    assert qs["q2"].options == ("a", "b")
    assert qs["q3"].levels == ("low", "mid", "high")


def test_validate_rejects_oversized_state() -> None:
    with pytest.raises(DecisionValidationError):
        validate_request("x" * (MAX_STATE_BYTES + 1), {"q": {"type": "noul"}})


def test_validate_rejects_too_many_questions() -> None:
    qs = {f"q{i}": {"type": "noul"} for i in range(MAX_QUESTIONS + 1)}
    with pytest.raises(DecisionValidationError):
        validate_request("s", qs)


def test_validate_rejects_long_text_and_bad_counts() -> None:
    with pytest.raises(DecisionValidationError):
        validate_request("s", {"q": {"type": "noul", "instructions": "x" * (MAX_TEXT + 1)}})
    with pytest.raises(DecisionValidationError):
        validate_request("s", {"q": {"type": "choice", "instructions": "p", "criteria": {str(i): "o" for i in range(MAX_CHOICE_OPTIONS + 1)}}})
    with pytest.raises(DecisionValidationError):
        validate_request("s", {"q": {"type": "score", "instructions": "r", "criteria": ["only-one"]}})
    with pytest.raises(DecisionValidationError):
        validate_request("s", {"q": {"type": "bogus"}})


# --- decide end-to-end with ReplayScorer ------------------------------------


def test_decide_noul_choice_score() -> None:
    scorer = ReplayScorer(lambda p: 0.9 if "Candidate: a" in p or "billing" in p else (0.8 if "Level: high" in p else (0.6 if "Level: mid" in p else 0.2)))
    out = decide(
        "My invoice shows a charge I do not recognize.",
        {
            "billing": {"type": "noul", "instructions": "Is this a billing problem?"},
            "pick": {"type": "choice", "instructions": "Pick a topic", "criteria": {"a": "billing", "b": "other"}},
            "sev": {"type": "score", "instructions": "Severity", "criteria": ["low", "mid", "high"]},
        },
        scorer,
    )
    assert out["billing"]["noul"] == pytest.approx(0.9)
    assert out["pick"]["best"] == "a"
    assert out["sev"]["probabilities"]["high"] > out["sev"]["probabilities"]["low"]


# --- DecisionRouter ---------------------------------------------------------


def test_router_sensitive_fails_closed_local() -> None:
    r = DecisionRouter(ReplayScorer([0.99, 0.01]))  # would pick local anyway
    d = r.route(sensitive=True, task_kind="chat", complexity="high")
    assert d.target == "local" and d.confidence == 1.0


def test_router_force_cloud() -> None:
    r = DecisionRouter(ReplayScorer([0.99, 0.01]))
    assert r.route(force_cloud=True).target == "cloud"


def test_router_low_confidence_escalates_to_cloud() -> None:
    # choice with near-uniform probabilities -> confidence ~0 -> escalate
    r = DecisionRouter(ReplayScorer([0.5, 0.5]), min_confidence=0.5)
    d = r.route(task_kind="reasoning", complexity="high")
    assert d.target == "cloud"
    assert "escalate" in d.reason


def test_router_confident_local_stays_local() -> None:
    r = DecisionRouter(ReplayScorer([0.95, 0.05]), min_confidence=0.5)
    d = r.route(task_kind="classify", complexity="low")
    assert d.target == "local"
    assert d.confidence > 0.5


def test_choice_criteria_descriptions_reach_scorer() -> None:
    scorer = ReplayScorer([0.9, 0.1])
    decide(
        "Short prompt",
        {
            "route": {
                "type": "choice",
                "instructions": "Pick target",
                "criteria": {
                    "local": "Fast private on-device handling",
                    "cloud": "Deep frontier multi-step reasoning",
                },
            }
        },
        scorer,
    )
    assert len(scorer.calls) == 2
    assert "Fast private on-device handling" in scorer.calls[0]
    assert "Deep frontier multi-step reasoning" in scorer.calls[0]


def test_validation_error_items_shape() -> None:
    with pytest.raises(DecisionValidationError) as exc_info:
        validate_request("s", {"q": {"type": "bogus"}})
    assert len(exc_info.value.items) == 1
    loc, msg, typ = exc_info.value.items[0]
    assert loc == ("body", "questions", "q", "type")
    assert "Invalid question type" in msg
    assert typ == "union_tag_invalid"


def test_ollama_scorer_top_level_logprobs_and_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    import math
    from jaeger_models.decide import OllamaScorer

    seen_bodies: list[dict] = []

    def fake_generate(self, prompt, *, num_predict, temperature, logprobs):
        seen_bodies.append({"num_predict": num_predict, "temperature": temperature, "logprobs": logprobs})
        return {
            "response": "Yes",
            "logprobs": [
                {
                    "token": "Yes",
                    "logprob": math.log(0.8),
                    "top_logprobs": [
                        {"token": "Yes", "logprob": math.log(0.8)},
                        {"token": "No", "logprob": math.log(0.2)},
                    ],
                }
            ],
        }

    monkeypatch.setattr(OllamaScorer, "_generate", fake_generate)
    scorer = OllamaScorer(model="qwen3:1.7b", samples=3, use_logprobs=True)
    p = scorer.p_yes("prompt")
    assert p == pytest.approx(0.8)
    assert scorer.last_mode == "logprobs"
    assert len(seen_bodies) == 1 and seen_bodies[0]["logprobs"] is True

    # When logprobs are null/absent, fall back to sampling cleanly
    monkeypatch.setattr(
        OllamaScorer,
        "_generate",
        lambda self, prompt, *, num_predict, temperature, logprobs: {"response": "yes", "logprobs": None},
    )
    p2 = scorer.p_yes("prompt")
    assert p2 == pytest.approx(1.0)
    assert scorer.last_mode == "sampling"


def test_router_scorer_error_fallback_and_bounded_history() -> None:
    class BrokenScorer:
        def p_yes(self, _prompt: str) -> float:
            raise ConnectionError("ollama down")

    r = DecisionRouter(BrokenScorer(), on_error_target="cloud", max_history=3)
    d = r.route(task_kind="chat", complexity="auto", prompt="Architect a distributed scheduler")
    assert d.target == "cloud"
    assert d.scorer_mode == "error_fallback"
    assert "ConnectionError" in d.reason
    assert d.error == "ollama down"

    # Sensitive still fails closed to local even with broken scorer or force_cloud
    d_sens = r.route(sensitive=True, force_cloud=True)
    assert d_sens.target == "local"

    for _ in range(5):
        r.route(force_local=True)
    assert len(r.history) == 3


def test_jev_routed_model_routing_failover_and_fail_closed(tmp_path) -> None:
    from jaeger_models import (
        HybridRoutingStore,
        JevRoutedModel,
        ProviderConfigStore,
        ReplayModel,
    )

    local = ReplayModel([{"content": "local-ok"}, RuntimeError("local crashed")], model_id="qwen3.5:9b")
    cloud = ReplayModel([{"content": "cloud-ok"}, {"content": "cloud-backup"}], model_id="anthropic:claude-sonnet-4-5")
    # 1st call: confident local; 2nd call: uncertain -> escalate cloud; 3rd call: sensitive -> local (crashes -> MUST NOT leak to cloud!)
    router = DecisionRouter(ReplayScorer([0.95, 0.05, 0.5, 0.5]), min_confidence=0.5)
    routed = JevRoutedModel(local_model=local, cloud_model=cloud, router=router)

    r1 = routed.complete([{"role": "user", "content": "hi"}])
    assert r1["content"] == "local-ok"
    assert routed.last_decision is not None and routed.last_decision.target == "local"

    r2 = routed.complete([{"role": "user", "content": "architect a compiler"}])
    assert r2["content"] == "cloud-ok"
    assert routed.last_decision is not None and routed.last_decision.target == "cloud"

    with pytest.raises(RuntimeError, match="local crashed"):
        routed.complete([{"role": "user", "content": "private key audit"}], sensitive=True)
    assert len(cloud.calls) == 1  # never leaked to cloud

    # Live multi-turn / tool-active owner chat stays on cloud (no mid-conversation downgrade to local)
    cloud_multi = ReplayModel([{"content": "cloud-continuous"}, {"content": "cloud-deep"}], model_id="deepseek-v4-pro:0813-cloud")
    local_multi = ReplayModel([{"content": "local-auto"}], model_id="qwen3.5:9b")
    always_local_router = DecisionRouter(ReplayScorer([0.99, 0.01, 0.99, 0.01, 0.99, 0.01]), min_confidence=0.5)
    routed_multi = JevRoutedModel(
        local_model=local_multi,
        cloud_model=cloud_multi,
        router=always_local_router,
        default_target="cloud",
    )
    tool_history = [
        {"role": "user", "content": "check notes"},
        {"role": "assistant", "content": "", "tool_calls": [{"id": "1", "name": "notes_list"}]},
        {"role": "tool", "content": "ok"},
        {"role": "user", "content": "how do I approve?"},
    ]
    rm1 = routed_multi.complete(tool_history)
    assert rm1["content"] == "cloud-continuous"
    assert routed_multi.last_decision is not None
    assert routed_multi.last_decision.reason == "owner_multiturn_cloud_continuity"
    # Autonomous background run with same history (no tools) still respects JEV local routing
    rm_auto = routed_multi.complete(tool_history, is_autonomous=True)
    assert rm_auto["content"] == "local-auto"

    # Tool-bearing turns: local model NEVER decides tool calls — action/autonomous turns go strictly
    # to cloud, while quick casual greetings may use local with `tools` stripped from kwargs.
    dummy_tools = [{"type": "function", "function": {"name": "shell_exec", "parameters": {}}}]
    cloud_tools = ReplayModel([{"content": "cloud-tool-action"}, {"content": "cloud-auto-tools"}], model_id="deepseek-v4-pro:0813-cloud")
    local_tools = ReplayModel([{"content": "hey there!"}], model_id="qwen3.5:9b")
    always_local_router2 = DecisionRouter(ReplayScorer([0.99, 0.01, 0.99, 0.01]), min_confidence=0.5)
    routed_tools = JevRoutedModel(
        local_model=local_tools,
        cloud_model=cloud_tools,
        router=always_local_router2,
        default_target="cloud",
    )
    rt_action = routed_tools.complete(
        [{"role": "user", "content": "check my emails and fix the deploy script"}],
        tools=dummy_tools,
    )
    assert rt_action["content"] == "cloud-tool-action"
    assert routed_tools.last_decision is not None
    assert routed_tools.last_decision.reason == "tool_orchestration_cloud_only"
    assert cloud_tools.calls[-1]["kwargs"].get("tools") == dummy_tools

    rt_auto_tools = routed_tools.complete(
        [{"role": "user", "content": "hi"}],
        tools=dummy_tools,
        is_autonomous=True,
    )
    assert rt_auto_tools["content"] == "cloud-auto-tools"
    assert routed_tools.last_decision is not None
    assert routed_tools.last_decision.reason == "tool_orchestration_cloud_only"

    rt_casual = routed_tools.complete(
        [{"role": "user", "content": "hey there!"}],
        tools=dummy_tools,
    )
    assert rt_casual["content"] == "hey there!"
    assert "tools" not in local_tools.calls[-1]["kwargs"]

    # HybridRoutingStore round-trips JEV fields cleanly
    store = HybridRoutingStore(tmp_path)
    cfg = store.update(
        routing_mode="jev",
        primary="anthropic:claude-sonnet-4-5",
        fallback="qwen3.5:9b",
        jev_decider_model="qwen3:1.7b",
        jev_local_model="qwen3.5:9b",
        jev_cloud_model="anthropic:claude-sonnet-4-5",
        jev_min_confidence=0.65,
        jev_sensitive_local_only=True,
    )
    assert cfg.routing_mode == "jev"
    assert store.load().jev_decider_model == "qwen3:1.7b"
    assert store.load().jev_min_confidence == pytest.approx(0.65)

    # ProviderConfigStore persists masked keys in secrets.env and pins cloud models
    pstore = ProviderConfigStore(tmp_path)
    res = pstore.configure_provider("openrouter", api_key="sk-or-v1-test1234567890")
    assert res["ok"] is True
    assert res["provider"]["configured"] is True
    assert "test1234567890" not in res["provider"]["api_key_masked"]
    assert res["provider"]["api_key_masked"].startswith("sk-o")
    entry = pstore.add_cloud_model("google/gemini-2.5-pro", provider="openrouter")
    assert entry["id"] == "openrouter:google/gemini-2.5-pro"
    assert any(m["id"] == "openrouter:google/gemini-2.5-pro" for m in pstore.list_pinned_cloud_models())
    cleared = pstore.configure_provider("openrouter", clear_api_key=True)
    assert cleared["provider"]["has_api_key"] is False


def test_decide_uses_score_batch_fast_path() -> None:
    batch_calls: list[list[str]] = []

    class BatchScorer:
        last_mode = "llamacpp_tree"

        def p_yes(self, _prompt: str) -> float:
            raise AssertionError("decide() should call score_batch() when available")

        def score_batch(self, prompts):
            batch_calls.append(list(prompts))
            return [0.9 if ("Candidate: local" in p or "refund" in p or "Level: high" in p) else 0.1 for p in prompts]

    out = decide(
        "Customer wants a refund.",
        {
            "is_refund": {"type": "noul", "instructions": "Does the customer want a refund?"},
            "route": {
                "type": "choice",
                "instructions": "Pick tier",
                "criteria": {"local": "Fast local", "cloud": "Deep cloud"},
            },
            "sev": {"type": "score", "instructions": "Severity", "criteria": ["low", "mid", "high"]},
        },
        BatchScorer(),
    )
    # All 5 binary prompts (1 noul + 2 choice + 2 score) evaluated in ONE shared-prefix batch
    assert len(batch_calls) == 1
    assert len(batch_calls[0]) == 5
    assert "Candidate: local: Fast local" in batch_calls[0][1]
    assert out["is_refund"]["noul"] == pytest.approx(0.9)
    assert out["route"]["best"] == "local"


def test_discover_jev_gguf_and_prefix_trie(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    from jaeger_models.decide import (
        _build_prefix_trie_nodes,
        _parse_sha256sums,
        discover_jev_gguf,
    )

    monkeypatch.delenv("JAEGER_DECIDE_GGUF", raising=False)
    assert discover_jev_gguf(tmp_path) is None

    jevos_dir = tmp_path / "models" / "jevos"
    jevos_dir.mkdir(parents=True)
    q8 = jevos_dir / "jevos-v5-q8_0.gguf"
    q8.write_bytes(b"0" * 1_100_000)
    assert discover_jev_gguf(tmp_path) == q8

    q4 = jevos_dir / "jevos-v5-q4_k_m.gguf"
    q4.write_bytes(b"0" * 1_100_000)
    # q4_k_m is preferred over q8_0 for lowest latency
    assert discover_jev_gguf(tmp_path) == q4

    # Prefix trie merges shared tokens [10, 20, 30] across both sequences
    nodes = _build_prefix_trie_nodes([[10, 20, 30, 41], [10, 20, 30, 42]], [0, 1], start_pos=0)
    assert len(nodes) == 5  # 3 shared + 2 distinct leaves (vs 8 unshared)
    assert [nd.seqs for nd in nodes[:3]] == [[0, 1], [0, 1], [0, 1]]
    assert sum(1 for nd in nodes if nd.leaves) == 2

    # Checksum parser handles standard GNU sha256sum format
    sums = "deadbeef1234  jevos-v5-q4_k_m.gguf\ncafebabe5678 *jevos-v5-q8_0.gguf\n"
    assert _parse_sha256sums(sums, "jevos-v5-q4_k_m.gguf") == "deadbeef1234"
    assert _parse_sha256sums(sums, "jevos-v5-q8_0.gguf") == "cafebabe5678"
    assert _parse_sha256sums(sums, "missing.gguf") is None


def test_local_engine_discovery_and_provider_dispatch(tmp_path) -> None:
    from jaeger_models import (
        LlamaCppChatModel,
        MlxLocalModel,
        build_default_model,
        discover_local_models,
        estimate_model_pricing,
        resolve_gguf_path,
    )

    # Create a fake chat GGUF (> 50 MB sparse) and a jevos GGUF (should be excluded from chat list)
    chat_dir = tmp_path / "models" / "my-model"
    chat_dir.mkdir(parents=True)
    chat_gguf = chat_dir / "Sample-Chat-Q4_K_M.gguf"
    with chat_gguf.open("wb") as fh:
        fh.seek(60_000_000)
        fh.write(b"\0")

    jevos_dir = tmp_path / "models" / "jevos"
    jevos_dir.mkdir(parents=True)
    jevos_gguf = jevos_dir / "jevos-v5-q4_k_m.gguf"
    with jevos_gguf.open("wb") as fh:
        fh.seek(60_000_000)
        fh.write(b"\0")

    mlx_dir = tmp_path / "models" / "mlx" / "mlx-community--Qwen3-8B-4bit"
    mlx_dir.mkdir(parents=True)
    (mlx_dir / "config.json").write_text('{"model_type": "qwen3"}', encoding="utf-8")
    (mlx_dir / "tokenizer_config.json").write_text('{}', encoding="utf-8")
    (mlx_dir / ".jaeger_repo.json").write_text('{"repo_id": "mlx-community/Qwen3-8B-4bit"}', encoding="utf-8")

    asr_dir = tmp_path / "models" / "mlx" / "mlx-community--whisper-large-v3-turbo"
    asr_dir.mkdir(parents=True)
    (asr_dir / "config.json").write_text('{"model_type": "whisper"}', encoding="utf-8")
    (asr_dir / ".jaeger_repo.json").write_text('{"repo_id": "mlx-community/whisper-large-v3-turbo"}', encoding="utf-8")

    found = discover_local_models(tmp_path)
    ids = {m["id"] for m in found}
    assert "gguf:Sample-Chat-Q4_K_M" in ids
    assert "mlx:mlx-community/Qwen3-8B-4bit" in ids
    assert "gguf:jevos-v5-q4_k_m" not in ids
    assert "mlx:mlx-community/whisper-large-v3-turbo" not in ids

    assert resolve_gguf_path("gguf:Sample-Chat-Q4_K_M", tmp_path) == chat_gguf.resolve()
    assert isinstance(build_default_model(model="mlx:mlx-community/Qwen3-8B-4bit"), MlxLocalModel)
    assert isinstance(build_default_model(model="gguf:Sample-Chat-Q4_K_M"), LlamaCppChatModel)

    p_mlx = estimate_model_pricing("mlx:mlx-community/Qwen3-8B-4bit")
    assert p_mlx.provider == "local_mlx"
    assert p_mlx.data_residency == "local_on_device"
    assert p_mlx.input_per_mtok_usd == 0.0
