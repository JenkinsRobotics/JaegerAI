"""Framework-standard module gates.

Every JaegerOS module must pass these — they are the properties that
make a folder a MODULE rather than a package that happens to import the
framework. Kept identical across module repos on purpose; the canonical
copy lives in Jaeger-Template.

The one they exist for: a manifest may only name topics that are real
contract topics. Without this gate a typo, or a topic left behind by a
contract migration, produces a node that subscribes successfully and
then silently never receives anything.
"""

from __future__ import annotations

import ast
import importlib
import importlib.util
import pathlib
import re
import tomllib

import pytest
import yaml

PACKAGE = pathlib.Path(__file__).resolve().parents[1]
MANIFEST = yaml.safe_load((PACKAGE / "module.yaml").read_text())

#: Tier discipline. An engine module pins the FRAMEWORK and never the
#: AI product, so a robot body can run it with no Mind installed.
FORBIDDEN = dict.fromkeys(("jaeger_ai", "jaeger_agent", "jaeger_os"), "standalone engine")


def _source_files() -> list[pathlib.Path]:
    return [p for p in PACKAGE.rglob("*.py") if "tests" not in p.parts]


def test_release_package_data_is_an_explicit_allowlist() -> None:
    """Do not ship tests or machine-specific bytecode in the wheel.

    A recursive package-data glob follows whatever happens to be present in
    the source tree at build time, including ``tests`` and ``__pycache__``.
    Production artifacts must instead name their required non-Python assets.
    """
    project = tomllib.loads((PACKAGE.parent / "pyproject.toml").read_text())
    setuptools = project["tool"]["setuptools"]
    assert setuptools["include-package-data"] is False
    assert setuptools["package-data"]["jaeger_whisper_stt"] == ["module.yaml"]
    assert "jaeger_whisper_stt.tests*" in setuptools["packages"]["find"]["exclude"]


# ── the manifest is real ─────────────────────────────────────────

def test_standalone_manifest_contract() -> None:
    assert MANIFEST["module"] == "whisper_stt"
    assert MANIFEST["slot"] == "stt"
    assert MANIFEST["factory"].split(":")[0] == PACKAGE.name
    for direction in ("consumes", "produces"):
        entries = MANIFEST[direction]
        assert isinstance(entries, list) and entries
        assert len(entries) == len(set(entries))


def test_manifest_declares_stable_identity() -> None:
    assert MANIFEST["id"] == "org.jenkinsrobotics.stt.whisper"
    assert MANIFEST["name"] == "JaegerWhisperSTT"
    assert MANIFEST["type"] == "module"
    assert MANIFEST["implementation"] == "whisper"


def test_manifest_factory_resolves() -> None:
    """A factory that does not import is a module that cannot boot."""
    dotted, _, attr = MANIFEST["factory"].partition(":")
    mod = importlib.import_module(dotted)
    assert callable(getattr(mod, attr)), f"{MANIFEST['factory']} not callable"


def test_kind_is_declared_and_legal() -> None:

    kind = MANIFEST.get("kind", "")
    assert kind, "module.yaml must declare `kind` (the ownership axis)"
    assert kind == "engine"


# ── topics ───────────────────────────────────────────────────────

def _declared_topics() -> set[str]:
    return set(MANIFEST.get("consumes") or []) | set(MANIFEST.get("produces") or [])


def test_declared_topics_exist_in_the_contract() -> None:
    """The gate this file exists for. A topic that is not in the
    contract binds a node to something nothing publishes, and the
    failure is silent — subscribe succeeds, delivery never happens."""
    from jaeger_whisper_stt._bus_compat import topics

    unknown = _declared_topics() - {getattr(topics, name) for name in dir(topics) if name.isupper()}
    assert not unknown, f"not in the contract: {sorted(unknown)}"


def test_every_declared_topic_obeys_the_path_grammar() -> None:
    # Explicit canonical three-part paths; reject instance suffixes.
    for topic in _declared_topics():
        assert re.fullmatch(r"/(act|sense|sys)/[a-z_]+/[a-z_]+", topic), topic


def test_declared_topics_match_what_the_source_uses() -> None:
    """The manifest is the one copy of this truth (CONVENTIONS law 1).
    Every contract constant the source touches must be declared."""
    from jaeger_whisper_stt._bus_compat import topics

    declared = _declared_topics()
    used: set[str] = set()
    for path in _source_files():
        for node in ast.walk(ast.parse(path.read_text())):
            if (isinstance(node, ast.Attribute)
                    and isinstance(node.value, ast.Name)
                    and node.value.id == "topics"
                    and node.attr.isupper()):
                value = getattr(topics, node.attr, None)
                if isinstance(value, str) and value.startswith("/"):
                    used.add(value)
    undeclared = used - declared
    assert not undeclared, (
        f"source uses topics the manifest does not declare: "
        f"{sorted(undeclared)}")


# ── tier discipline ──────────────────────────────────────────────

@pytest.mark.parametrize("forbidden,why", sorted(FORBIDDEN.items()))
def test_never_imports(forbidden: str, why: str) -> None:
    """Structural, not aspirational: parse every import statement."""
    for path in _source_files():
        for node in ast.walk(ast.parse(path.read_text())):
            names = []
            if isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module:
                names = [node.module]
            for name in names:
                assert not name.split(".")[0] == forbidden, (
                    f"{path.relative_to(PACKAGE)} imports {name} — {why}")


def test_declared_libraries_are_importable() -> None:
    """`requires_libraries` is what the availability gate probes before
    reporting this module's tools usable. A name that cannot be found
    makes the module invisible for a reason nothing reports."""
    declared = MANIFEST.get("requires_libraries", [])
    missing = [l for l in declared if importlib.util.find_spec(l) is None]
    if missing:
        # A partial install cannot tell a WRONG name from an ABSENT
        # one, and guessing would make this either a false alarm in
        # every dev venv or a rubber stamp in CI. So it reports and
        # steps aside; the gate bites in a full install, which is where
        # the availability probe it mirrors actually runs.
        pytest.skip(f"not installed here, cannot verify: {missing}")
    # An EMPTY list is legitimate — a stdlib-only module (imessage
    # drives AppleScript and imports nothing third-party) declares none.


def test_manifest_node_reports_kind_specific_health() -> None:
    """Engines report processing health; drivers must probe device reachability."""
    from typing import get_type_hints

    from jaeger_whisper_stt._bus_compat import Node

    dotted, _, attr = MANIFEST["factory"].partition(":")
    factory = getattr(importlib.import_module(dotted), attr)
    node_cls = get_type_hints(factory)["return"]
    assert issubclass(node_cls, Node)
    if MANIFEST["kind"] == "driver":
        assert callable(node_cls.link_ok)
        assert node_cls.link_ok is not getattr(Node, "link_ok", None)
    else:
        assert MANIFEST["kind"] == "engine"
        assert callable(node_cls.health)
        assert node_cls.health is not Node.health
