"""Offline Nexus Market contract against isolated Gateway stores."""

from jaeger_skills import STARTER_SKILLS, ensure_starter_skills, parse_frontmatter

from jaeger_gateway.store import GatewayStore


def _store(root):
    return GatewayStore(root / "modular_gateway.sqlite3")


def test_market_exposes_only_installed_unmodified_starters(tmp_path):
    from jaeger_gateway.navigation_market import read_market

    store = _store(tmp_path)
    root = tmp_path / "skills"
    ensure_starter_skills(root)
    keep = "morning-briefing"
    for name in STARTER_SKILLS:
        if name != keep:
            (root / name / "SKILL.md").write_text("private /path/to/file")
    ensure_starter_skills(tmp_path / "workspace" / "skills")
    before = set(tmp_path.rglob("*"))
    result = read_market(store, {"kind": "skills"})
    assert set(tmp_path.rglob("*")) == before
    assert result == {
        "scope": "installed_starter_skills",
        "catalog_available": False,
        "items": [{
            "id": keep, "label": "Morning Briefing",
            "description": parse_frontmatter(STARTER_SKILLS[keep])["description"],
            "installed": True, "installable": False,
        }],
    }
    with (root / keep / 'SKILL.md').open('ab') as stream:
        stream.write(b'  additional instructions')
    assert not read_market(store, {'kind': 'skills'})['items']


def test_extension_inventory_no_probe(tmp_path):
    from jaeger_gateway.extensions import ExtensionRegistry
    from jaeger_gateway.navigation_market import read_market
    store = _store(tmp_path)
    registry = ExtensionRegistry(store, probes={'kanban': lambda: 1 / 0})
    items = read_market(store, {'kind': 'plugins'}, extensions=registry)['items']
    assert [r['id'] for r in items if r['installed']] == ['kanban']
    assert all(not r['installable'] for r in items)
    assert not registry._jobs


def test_market_modules_catalog_lists_all_features_and_live_skills_projection(tmp_path):
    import json
    from types import SimpleNamespace
    from jaeger_gateway.modules import MODULE_SPECS, ModuleToggleRegistry
    from jaeger_gateway.navigation_market import read_market

    store = _store(tmp_path)
    (tmp_path / "execution_mode.json").write_text(
        json.dumps({"autonomy_mode": "workspace_sandbox", "auto_review": {"enabled": False, "decider_id": ""}}),
        encoding="utf-8",
    )
    reg = ModuleToggleRegistry(tmp_path)
    snap = reg.snapshot()
    assert set(snap["modules"].keys()) == set(MODULE_SPECS.keys())
    assert {"minecraft", "stream_deck", "headlights", "autodream", "jev_auto_review", "browser_devtools"} <= set(snap["modules"].keys())

    # Toggling jev_auto_review syncs execution_mode.json auto_review.enabled
    reg.set_module("jev_auto_review", True)
    em = json.loads((tmp_path / "execution_mode.json").read_text(encoding="utf-8"))
    assert em["auto_review"]["enabled"] is True
    assert em["auto_review"]["decider_id"] == "builtin:jevos"

    # When runtime is passed, read_market('skills') projects all discovered live skills
    fake_rt = SimpleNamespace(
        _discover_skills=lambda: [
            {"name": "jaeger-design-gate", "description": "Audit Nexus CSS and boundary"},
            {"name": "custom-robotics", "description": "ARES-01 CAD workflow"},
        ]
    )
    res = read_market(store, {"kind": "skills"}, runtime=fake_rt)
    assert res["scope"] == "installed_skills_catalog"
    assert [it["id"] for it in res["items"]] == ["custom-robotics", "jaeger-design-gate"]
