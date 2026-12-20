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
    from jaeger_gateway.phone_catalog import options

    data = [
        {"id": "sample:cloud", "provider": "ollama_cloud", "chat_capable": True},
        {"id": "sample:8b-cloud", "provider": "ollama_cloud", "chat_capable": True},
    ]
    out = options({"models": data}, "sample:cloud")
    assert out["provider"] == "ollama_cloud"
    assert out["model"] == "sample:cloud"
    assert len(out["providers"]) == 1
    row = out["providers"][0]
    assert row["slug"] == "ollama_cloud"
    assert row["models"] == sorted(["sample:cloud", "sample:8b-cloud"])


if __name__ == "__main__":
    unittest.main()
