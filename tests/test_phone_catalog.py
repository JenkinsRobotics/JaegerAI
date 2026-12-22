import unittest
from jaeger_gateway.phone_catalog import skills, options, local_choice

class PhoneCatalogTests(unittest.TestCase):
    def test_skills_isolation_sorted_dedup(self):
        rows = [
            {"name": "zeta", "security_verdict": "safe", "path": "/etc/passwd", "key": "k"},
            {"name": "alpha", "security_verdict": "safe"},
            {"name": "alpha", "security_verdict": "safe"},
            {"name": "alpha", "security_verdict": "safe"},
            {"name": "../etc", "security_verdict": "safe"},
            {"name": "bad/name", "security_verdict": "safe"},
            {"name": "nope", "security_verdict": "unsafe"},
            {"name": "http://x", "security_verdict": "safe"},
            {"name": "x" * 80, "security_verdict": "safe"},
        ]
        out = skills(rows)
        self.assertEqual([i["name"] for i in out], ["alpha", "zeta"])
        self.assertEqual(len(out), 2)
        for i in out:
            self.assertEqual(i["description"], "")
            self.assertEqual(i["category"], "Jaeger")
            self.assertIs(i["enabled"], True)
            self.assertEqual(set(i), {"name", "description", "category", "enabled"})

    def test_options_isolation_selected_absent_no_mutation(self):
        data = {"models": [
            {"id": "omlx:b", "chat_capable": True, "is_cloud": False, "provider_label": "Local", "api_key": "***", "path": "/m"},
            {"id": "omlx:a", "chat_capable": True, "is_cloud": False, "provider_label": "Local"},
            {"id": "omlx:a", "chat_capable": True, "is_cloud": False, "provider_label": "Local"},
            {"id": "cloud:gpt", "chat_capable": True, "is_cloud": True, "provider_label": "CloudCo"},
            {"id": "gguf:z", "chat_capable": False, "is_cloud": False, "provider_label": "GGUF"},
            {"id": "/tmp:x", "chat_capable": True, "is_cloud": False, "provider_label": "X"},
        ]}
        snap = [dict(m) for m in data["models"]]
        out = options(data, "omlx:ghost")
        self.assertEqual(data["models"], snap)
        self.assertEqual(out["provider"], "omlx")
        self.assertEqual(out["model"], "ghost")
        blob = repr(out)
        self.assertNotIn("SECRET", blob)
        self.assertNotIn("/m", blob)
        self.assertNotIn("/tmp", blob)
        by = {p["slug"]: p for p in out["providers"]}
        self.assertEqual(by["omlx"]["models"], ["a", "b", "ghost"])
        self.assertEqual(by["omlx"]["total_models"], 3)
        self.assertTrue(by["omlx"]["is_current"])
        self.assertEqual(by["cloud"]["models"], ["gpt"])
        self.assertFalse(by["cloud"]["is_current"])
        self.assertNotIn("gguf", by)

    def test_local_choice_blocks_cloud(self):
        data = {"models": [
            {"id": "omlx:ok", "chat_capable": True, "is_cloud": False, "path": "/w"},
            {"id": "gguf:ok", "chat_capable": True, "is_cloud": False},
            {"id": "omlx:wet", "chat_capable": True, "is_cloud": True},
            {"id": "omlx:mute", "chat_capable": False, "is_cloud": False},
            {"id": "openai:x", "chat_capable": True, "is_cloud": False},
        ]}
        self.assertEqual(local_choice(data, "omlx", "ok"), "omlx:ok")
        self.assertEqual(local_choice(data, "gguf", "ok"), "gguf:ok")
        for args in [("omlx", "wet"), ("omlx", "mute"), ("omlx", "nope"), ("openai", "x"), ("omlx", "../x")]:
            with self.assertRaises(ValueError):
                local_choice(data, *args)


def test_options_ollama_cloud_tag_grouping():
    from jaeger_gateway.phone_catalog import options, picker, parse_choice

    data = [
        {"id": "sample:cloud", "provider": "ollama_cloud", "chat_capable": True, "is_cloud": True},
        {"id": "sample:8b-cloud", "provider": "ollama_cloud", "chat_capable": True, "is_cloud": True},
    ]
    out = options({"models": data}, "sample:cloud")
    assert out["provider"] == "ollama_cloud"
    assert out["model"] == "sample:cloud"
    assert len(out["providers"]) == 1
    row = out["providers"][0]
    assert row["slug"] == "ollama_cloud"
    assert row["models"] == sorted(["sample:cloud", "sample:8b-cloud"])

    pick = picker({"models": data}, "sample:cloud")
    assert pick["providers"][0]["authenticated"] is True
    assert pick["providers"][0]["selectable_models"] == sorted(["sample:cloud", "sample:8b-cloud"])
    assert parse_choice({"models": data}, {"value": "sample:cloud", "provider": "ollama_cloud"}) == "sample:cloud"
    assert parse_choice({"models": data}, {"value": "sample:8b-cloud"}) == "sample:8b-cloud"


def test_model_visibility_hides_unused_and_keeps_active():
    from jaeger_gateway.runtime_modules.model_catalog_service import apply_model_visibility

    models = [
        {"id": "omlx:Qwen3-4B-Instruct-2507-4bit", "provider": "omlx_local", "chat_capable": True},
        {"id": "gguf:gemma-4-E4B-it-Q4_K_M", "provider": "local_gguf", "chat_capable": True},
        {"id": "mlx:Qwen3-TTS", "provider": "local_mlx", "chat_capable": False},
        {"id": "kimi-k2.7-code:cloud", "provider": "ollama_cloud", "chat_capable": True},
    ]
    kept, hidden_count = apply_model_visibility(
        models,
        active="omlx:Qwen3-4B-Instruct-2507-4bit",
        visibility={
            "hidden_providers": ["local_gguf", "local_mlx"],
            "hidden_models": [],
            "allowed_models": [],
            "hide_non_chat": True,
        },
    )
    assert [m["id"] for m in kept] == ["omlx:Qwen3-4B-Instruct-2507-4bit", "kimi-k2.7-code:cloud"]
    assert hidden_count == 2


def test_phone_picker_supports_subscription_cli_models():
    from jaeger_gateway.phone_catalog import picker, parse_choice

    data = {
        "models": [
            {
                "id": "codex:gpt-6-sol",
                "provider": "codex",
                "provider_label": "ChatGPT (Subscription)",
                "chat_capable": True,
                "is_cloud": True,
                "available": True,
            },
            {
                "id": "grok:default",
                "provider": "grok",
                "provider_label": "Grok (Subscription)",
                "chat_capable": True,
                "is_cloud": True,
                "available": True,
            },
        ]
    }
    pick = picker(data, "codex:gpt-6-sol")
    assert pick["provider"] == "codex"
    assert pick["model"] == "gpt-6-sol"
    by_slug = {p["slug"]: p for p in pick["providers"]}
    assert by_slug["codex"]["authenticated"] is True
    assert by_slug["codex"]["name"] == "ChatGPT (Subscription)"
    assert by_slug["codex"]["selectable_models"] == ["gpt-6-sol"]
    assert by_slug["grok"]["authenticated"] is True
    assert parse_choice(data, {"value": "gpt-6-sol", "provider": "codex"}) == "codex:gpt-6-sol"
    assert parse_choice(data, {"value": "codex:gpt-6-sol"}) == "codex:gpt-6-sol"
    assert parse_choice(data, {"value": "grok:default"}) == "grok:default"


def test_phone_picker_supports_antigravity_gemini_and_claude_buckets():
    from jaeger_gateway.phone_catalog import picker, parse_choice

    data = {
        "models": [
            {
                "id": "agy-gemini:gemini-4-neon-high",
                "provider": "agy-gemini",
                "provider_label": "Gemini (Antigravity)",
                "chat_capable": True,
                "is_cloud": True,
                "available": True,
            },
            {
                "id": "agy-claude:claude-opus-5-5-high",
                "provider": "agy-claude",
                "provider_label": "Claude (Antigravity)",
                "chat_capable": True,
                "is_cloud": True,
                "available": True,
            },
        ]
    }
    pick = picker(data, "agy-gemini:gemini-4-neon-high")
    by_slug = {p["slug"]: p for p in pick["providers"]}
    assert by_slug["agy-gemini"]["authenticated"] is True
    assert by_slug["agy-gemini"]["selectable_models"] == ["gemini-4-neon-high"]
    assert by_slug["agy-claude"]["authenticated"] is True
    assert parse_choice(data, {"value": "gemini-4-neon-high", "provider": "agy-gemini"}) == "agy-gemini:gemini-4-neon-high"
    assert parse_choice(data, {"value": "agy-claude:claude-opus-5-5-high"}) == "agy-claude:claude-opus-5-5-high"


def test_phone_picker_supports_xai_oauth():
    from jaeger_gateway.phone_catalog import picker, parse_choice

    data = {
        "models": [
            {
                "id": "xai-oauth:grok-4",
                "provider": "xai-oauth",
                "provider_label": "Grok (xAI OAuth)",
                "chat_capable": True,
                "is_cloud": True,
                "available": True,
            }
        ]
    }
    pick = picker(data, "xai-oauth:grok-4")
    assert pick["provider"] == "xai-oauth"
    assert pick["model"] == "grok-4"
    assert pick["providers"][0]["authenticated"] is True
    assert parse_choice(data, {"value": "grok-4", "provider": "xai-oauth"}) == "xai-oauth:grok-4"


if __name__ == "__main__":
    unittest.main()
