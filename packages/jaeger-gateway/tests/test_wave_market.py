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
