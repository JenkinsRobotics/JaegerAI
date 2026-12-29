"""Curated documentation links and repository paths must resolve."""

from __future__ import annotations

import re
from pathlib import Path
from urllib.parse import unquote

ROOT = Path(__file__).resolve().parents[2]

# Intentional historical names, keyed by (document relative to the repo, target).
# Historical names are currently written as plain text, so no exemption is needed.
HISTORICAL_ALLOWLIST: frozenset[tuple[str, str]] = frozenset()

_FENCE = re.compile(r"^\s*(~{3,}|\x60{3,})")
_CODE = re.compile(r"(?<!\x60)(\x60+)(?!\x60)(.+?)(?<!\x60)\1(?!\x60)")
_LINK = re.compile(
    r"!?\[(?:[^\[\]]|\[[^\]]*\])*\]\(\s*(<[^>]+>|[^\s)]+)(?:\s+\"[^\"]*\")?\s*\)"
)
_REF = re.compile(r"^\s{0,3}\[[^\]]+\]:\s*(<[^>]+>|\S+)")
_SCHEME = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*:")
_PATH_CHARS = re.compile(r"^[A-Za-z0-9_./-]+$")
_LINE_SUFFIX = re.compile(r":\d+(?:-\d+)?$")

_REPO_DIRS = frozenset(
    {
        "apps",
        "clients",
        "dev",
        "docs",
        "examples",
        "extensions",
        "frontend",
        "jaeger_ai",
        "licenses",
        "packages",
        "scripts",
        "skills",
    }
)
_ROOT_FILES = frozenset(
    {
        "AGENTS.md",
        "ARCHITECTURE.md",
        "CHANGELOG.md",
        "CLAUDE.md",
        "CONTRIBUTING.md",
        "DESIGN.md",
        "KNOWN-LIMITATIONS.md",
        "README.md",
        "RELEASE-NOTES.md",
        "SECURITY.md",
        "THIRD_PARTY_NOTICES.md",
        "install.sh",
    }
)


def scoped_docs(root: Path) -> list[Path]:
    docs = [
        root / "docs/getting-started.md",
        root / "docs/README.md",
        root / "docs/architecture/METHODS-ADOPTED.md",
    ]
    docs += sorted((root / "docs/modules").rglob("*.md"))
    docs += sorted((root / "docs/adr").rglob("*.md"))
    return docs


def _inside(root: Path, path: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
    except ValueError:
        return False
    return True


def _link_target(raw: str) -> str | None:
    target = raw[1:-1] if raw.startswith("<") and raw.endswith(">") else raw
    if not target or target.startswith(("#", "/", "//")) or _SCHEME.match(target):
        return None
    target = target.split("#", 1)[0].split("?", 1)[0]
    return unquote(target) or None


def _repo_path(code: str) -> str | None:
    """Return a conservative repository path, or None for commands and other text."""
    value = _LINE_SUFFIX.sub("", code.strip())
    value = value.removeprefix("./")
    if not value or not _PATH_CHARS.match(value):
        return None
    if value in _ROOT_FILES:
        return value
    first, sep, rest = value.partition("/")
    if sep and rest and first in _REPO_DIRS:
        return value
    return None


def collect_issues(root: Path, doc: Path, text: str) -> list[str]:
    name = doc.relative_to(root).as_posix()
    issues: list[str] = []
    fence: str | None = None

    def report(number: int, kind: str, target: str) -> None:
        if (name, target) not in HISTORICAL_ALLOWLIST:
            issues.append(f"{name}:{number}: missing {kind}: {target}")

    def check_link(number: int, raw: str) -> None:
        target = _link_target(raw)
        if target is None:
            return
        resolved = doc.parent / target
        if not _inside(root, resolved) or not resolved.exists():
            report(number, "link", target)

    for number, line in enumerate(text.splitlines(), 1):
        match = _FENCE.match(line)
        if fence is not None:
            if match and match.group(1).startswith(fence):
                fence = None
            continue
        if match:
            fence = match.group(1)
            continue

        # Replace code spans with plain labels so that code labels still form links.
        prose = _CODE.sub("code", line)
        for link in _LINK.finditer(prose):
            check_link(number, link.group(1))
        ref = _REF.match(line)
        if ref:
            check_link(number, ref.group(1))

        for code in _CODE.finditer(line):
            path = _repo_path(code.group(2))
            if path is None:
                continue
            candidates = [root / path, doc.parent / path]
            if not any(_inside(root, c) and c.exists() for c in candidates):
                report(number, "path", path)
    return issues


def test_curated_docs_links_and_paths_resolve() -> None:
    issues: list[str] = []
    for doc in scoped_docs(ROOT):
        assert doc.is_file(), f"Missing documentation file: {doc}"
        issues.extend(collect_issues(ROOT, doc, doc.read_text(encoding="utf-8")))
    assert issues == [], "\n".join(issues)


def test_docs_link_checker_detects_broken_references(tmp_path: Path) -> None:
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs/real.md").write_text("# Real\n", encoding="utf-8")
    doc = tmp_path / "docs/README.md"
    tick = chr(96)
    text = "\n".join(
        [
            "[good](real.md#real)",
            f"[{tick}docs/real.md{tick}](real.md)",
            "[web](https://example.com/docs/missing.md)",
            "[broken](gone.md)",
            "[outside](../../outside.md)",
            f"{tick}docs/real.md{tick} {tick}docs/gone.md{tick} {tick}docs/*.md{tick}",
            tick * 3 + "bash",
            "[ignored](ignored.md)",
            tick * 3,
        ]
    )
    issues = collect_issues(tmp_path, doc, text)
    assert len(issues) == 3, issues
    assert any("missing link: gone.md" in i for i in issues)
    assert any("outside.md" in i for i in issues)
    assert any("missing path: docs/gone.md" in i for i in issues)
