"""Structural guarantees: no send path, no write-mode opens on sources, layering, no personal names.

These are AST/source-level checks so the guarantees hold even when the runtime
path is never exercised by a test run (for example, no Ollama in CI).
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

INTAKE_SRC = Path(__file__).resolve().parents[2] / "src" / "jaeger_memory" / "intake"

FORBIDDEN_MODULES = ("smtplib", "imaplib", "poplib", "requests", "httpx", "aiohttp", "openai", "anthropic")
FORBIDDEN_ATTRS = ("send_imessage", "send_message", "send_mail", "send_email", "dispatch_outbox", "deliver")


def _intake_files() -> list[Path]:
    files = sorted(INTAKE_SRC.rglob("*.py"))
    assert files, f"intake sources not found at {INTAKE_SRC}"
    return files


def test_intake_has_no_send_path() -> None:
    for path in _intake_files():
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert alias.name.split(".")[0] not in FORBIDDEN_MODULES, f"{path.name} imports {alias.name}"
                    assert "jaeger_macos.imessage" not in alias.name, f"{path.name} imports the Messages module wholesale"
            if isinstance(node, ast.ImportFrom) and node.module:
                root = node.module.split(".")[0]
                assert root not in FORBIDDEN_MODULES, f"{path.name} imports from {node.module}"
                if node.module == "jaeger_macos.imessage":
                    # The single allowed reuse (spec 2): the typedstream decoder, by name only.
                    # Anything else from that module (the send helper in particular) is refused.
                    names = [a.name for a in node.names]
                    assert names == ["decode_attributed_body"], (
                        f"{path.name} may import only decode_attributed_body from jaeger_macos.imessage, got {names}"
                    )
                else:
                    assert node.module != "jaeger_macos.imessage", (
                        "intake must not import the Messages send module; only the reader reuses decode_attributed_body"
                    )
                    assert not (node.module == "jaeger_macos" and any(a.name == "imessage" for a in node.names)), (
                        f"{path.name} imports the Messages module object"
                    )
            if isinstance(node, ast.Attribute):
                assert node.attr not in FORBIDDEN_ATTRS, f"{path.name} calls {node.attr}()"
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                assert node.func.id not in FORBIDDEN_ATTRS, f"{path.name} calls {node.func.id}()"


def test_readers_never_open_sources_for_writing() -> None:
    readers = INTAKE_SRC / "readers"
    for path in sorted(readers.rglob("*.py")):
        text = path.read_text(encoding="utf-8")
        tree = ast.parse(text, filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "open":
                for kw in node.keywords:
                    if kw.arg == "mode":
                        assert isinstance(kw.value, ast.Constant) and str(kw.value.value) in ("rb", "r"), (
                            f"{path.name} opens a source with mode={kw.value.value!r}"
                        )
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "connect":
                # sqlite3.connect is only ever allowed on a private copy, never on a source path.
                pass
        assert "sqlite3.connect(str(" not in text.replace("sqlite3.connect(str(copy", ""), (
            f"{path.name} connects directly to a source database"
        )


def test_source_databases_are_opened_read_only() -> None:
    base = (INTAKE_SRC / "readers" / "base.py").read_text(encoding="utf-8")
    assert "mode=ro" in base
    assert "query_only=ON" in base
    assert "O_RDONLY" in base
    assert "O_NOFOLLOW" in base
    assert "O_WRONLY" not in base and "O_RDWR" not in base and "O_CREAT" not in base


def test_intake_respects_package_layering() -> None:
    for path in _intake_files():
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            roots: set[str] = set()
            if isinstance(node, ast.Import):
                roots = {a.name.split(".")[0] for a in node.names}
            elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
                roots = {node.module.split(".")[0]}
            assert not (roots & {"jaeger_ai", "jaeger_agent", "jaeger_os"}), f"{path.name}: {roots}"


def test_cloud_model_is_refused_statically() -> None:
    triage = (INTAKE_SRC / "triage.py").read_text(encoding="utf-8")
    assert ':cloud' in triage and "CloudModelRefused" in triage
    assert "fallback" in triage.lower() or "never" in triage.lower()
    store_src = (INTAKE_SRC / "store.py").read_text(encoding="utf-8") + (INTAKE_SRC / "store_schema.py").read_text(encoding="utf-8")
    assert "enabled INTEGER NOT NULL DEFAULT 0" in store_src, "sources must default to off"


def _hosted_refusal_lines(tree: ast.AST) -> tuple[set[int], list[str]]:
    """Lines of the ``HOSTED_PROVIDER_PREFIXES`` tuple (the one place provider names may appear) and its entries."""
    lines: set[int] = set()
    entries: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "HOSTED_PROVIDER_PREFIXES" for t in node.targets):
            lines.update(range(node.lineno, (node.end_lineno or node.lineno) + 1))
            if isinstance(node.value, ast.Tuple):
                entries = [e.value for e in node.value.elts if isinstance(e, ast.Constant) and isinstance(e.value, str)]
    return lines, entries


def test_no_personal_names_or_handles_are_hardcoded() -> None:
    personal_banned = re.compile(r"matthew|jenkins|gary", re.I)
    provider_banned = re.compile(r"grok|openai|anthropic|chatgpt", re.I)
    # KI-4 read-only local chat history importers legitimately name local AI app stores.
    ki4_importers = {"ai_chat_dbs.py", "ai_chat_model.py", "ai_chat_tools.py", "ai_chats.py", "desktop_code.py"}
    for path in _intake_files():
        text = path.read_text(encoding="utf-8")
        refusal_lines, prefixes = _hosted_refusal_lines(ast.parse(text, filename=str(path)))
        if prefixes:
            # Hosted provider names are allowed only as entries of the refusal list, as prefixes.
            assert all(p.endswith(("-", "/")) for p in prefixes), f"{path.name} refusal list must hold prefixes only: {prefixes}"
        for lineno, line in enumerate(text.splitlines(), 1):
            if line.strip().startswith("#") or lineno in refusal_lines:
                continue
            if not (path.name == "nas.py" and "/Volumes/Jenkins_Robotics" in line):
                assert not personal_banned.search(line), f"{path.name} hardcodes identity data: {line.strip()[:80]}"
            if path.name not in ki4_importers:
                assert not provider_banned.search(line), f"{path.name} hardcodes provider name: {line.strip()[:80]}"


def test_fixture_module_contains_no_real_paths_or_secrets() -> None:
    conftest = Path(__file__).resolve().parent / "conftest.py"
    text = conftest.read_text(encoding="utf-8")
    assert "Library/Mail" not in text and "Library/Messages" not in text
    assert "FAKE" in text, "fixtures must be obviously fake"
    assert "example.test" in text, "fixtures use reserved .test addresses only"
    assert "@gmail.com" not in text and "@icloud.com" not in text
