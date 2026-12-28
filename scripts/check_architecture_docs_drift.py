#!/usr/bin/env python3
"""Check or refresh architecture docs against declared sibling jaeger-* dependencies."""

from __future__ import annotations

import argparse
import ast
import re
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PACKAGES = ROOT / "packages"
ARCH = ROOT / "docs" / "architecture" / "ARCHITECTURE.md"

DECLARED_RE = re.compile(r"^- Declared sibling packages \(`pyproject\.toml`\): (.+)$", re.MULTILINE)
OPTIONAL_RE = re.compile(
    r"^- Declared optional sibling packages \(`pyproject\.toml`\): (.+)$", re.MULTILINE
)
UNDECLARED_RE = re.compile(
    r"^- Imported but not declared in `pyproject\.toml`: (.+)$", re.MULTILINE
)
EXPORT_RE = re.compile(r"\(`__all__`, (\d+) names\)")
PKG_CELL_RE = re.compile(r"`packages/(jaeger-[a-z0-9-]+)`")
GENERATED_MARKER = "- Declared sibling packages (`pyproject.toml`):"


def package_dirs() -> list[Path]:
    return sorted(
        p for p in PACKAGES.iterdir() if p.is_dir() and p.name.startswith("jaeger-")
    )


def dep_name(spec: str) -> str | None:
    name = re.split(r"[<>=!~;\[\s]", spec.strip(), maxsplit=1)[0].strip()
    name = name.replace("_", "-").lower()
    return name if name.startswith("jaeger-") else None


def declared_siblings(pkg: Path) -> tuple[list[str], dict[str, list[str]]]:
    pyproject = pkg / "pyproject.toml"
    if not pyproject.is_file():
        return [], {}
    project = tomllib.loads(pyproject.read_text(encoding="utf-8")).get("project", {})
    required: list[str] = []
    for spec in project.get("dependencies", []) or []:
        name = dep_name(str(spec))
        if name and name != pkg.name and name not in required:
            required.append(name)
    optional: dict[str, list[str]] = {}
    for extra, specs in (project.get("optional-dependencies", {}) or {}).items():
        names: list[str] = []
        for spec in specs:
            name = dep_name(str(spec))
            if name and name != pkg.name and name not in names:
                names.append(name)
        if names:
            optional[str(extra)] = names
    return required, optional


def _literal_names(node: ast.AST, env: dict[str, ast.AST]) -> list[str]:
    if isinstance(node, ast.Starred):
        return _literal_names(node.value, env)
    if isinstance(node, ast.Name):
        if node.id not in env:
            raise ValueError(f"unresolved __all__ name {node.id}")
        return _literal_names(env[node.id], env)
    if isinstance(node, ast.Dict):
        names: list[str] = []
        for key in node.keys:
            if not isinstance(key, ast.Constant) or not isinstance(key.value, str):
                raise TypeError("non-string __all__ dict key")
            names.append(key.value)
        return names
    if isinstance(node, (ast.List, ast.Tuple)):
        names = []
        for elt in node.elts:
            names.extend(_literal_names(elt, env))
        return names
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return [node.value]
    raise ValueError(f"unsupported __all__ node {type(node).__name__}")


def export_count(pkg: Path) -> int | None:
    candidates: list[Path] = []
    src = pkg / "src"
    if src.is_dir():
        candidates.extend(sorted(src.glob("*/__init__.py")))
    candidates.extend(sorted(pkg.glob("*/__init__.py")))
    if (pkg / "__init__.py").is_file():
        candidates.append(pkg / "__init__.py")
    seen: set[Path] = set()
    for init in candidates:
        if init in seen:
            continue
        seen.add(init)
        tree = ast.parse(init.read_text(encoding="utf-8"))
        env: dict[str, ast.AST] = {}
        found: ast.AST | None = None
        for node in tree.body:
            if isinstance(node, ast.Assign):
                for target in node.targets:
                    if isinstance(target, ast.Name):
                        env[target.id] = node.value
                        if target.id == "__all__":
                            found = node.value
            elif (
                isinstance(node, ast.AnnAssign)
                and isinstance(node.target, ast.Name)
                and node.value is not None
            ):
                env[node.target.id] = node.value
                if node.target.id == "__all__":
                    found = node.value
        if found is None:
            continue
        return len(_literal_names(found, env))
    return None


def short(name: str) -> str:
    return name.removeprefix("jaeger-")


def format_names(names: list[str], *, prefixed: bool) -> str:
    if not names:
        return "none"
    shown = [f"`{n if prefixed else short(n)}`" for n in names]
    return ", ".join(shown)


def format_optional(optional: dict[str, list[str]], *, prefixed: bool) -> str:
    parts = []
    for extra, names in optional.items():
        parts.append(f"`{extra}`: {format_names(names, prefixed=prefixed)}")
    return "; ".join(parts)


def architecture_cell(required: list[str], optional: dict[str, list[str]]) -> str:
    if not required and not optional:
        return "None"
    bits = []
    if required:
        bits.append(format_names(required, prefixed=False))
    elif optional:
        bits.append("None required")
    if optional:
        bits.append("optional " + format_optional(optional, prefixed=False))
    return "; ".join(bits)


def parse_architecture_cell(cell: str) -> tuple[list[str], dict[str, list[str]]]:
    text = cell.strip()
    if text in {"None", "none", ""}:
        return [], {}
    required: list[str] = []
    optional: dict[str, list[str]] = {}
    chunks = [c.strip() for c in text.split(";")]
    in_optional = False
    for chunk in chunks:
        if not chunk or chunk == "None required":
            continue
        if chunk.startswith("optional "):
            in_optional = True
            body = chunk[len("optional ") :]
        elif in_optional:
            body = chunk
        else:
            for name in chunk.split(","):
                token = name.strip().strip("`")
                if not token or token == "None":
                    continue
                required.append(token if token.startswith("jaeger-") else "jaeger-" + token)
            continue
        if ":" not in body:
            raise ValueError(f"bad optional cell chunk: {chunk}")
        extra, names = body.split(":", 1)
        extra = extra.strip().strip("`")
        optional[extra] = [
            "jaeger-" + n.strip().strip("`")
            for n in names.split(",")
            if n.strip() and n.strip() != "none"
        ]
    return required, optional


def section8_rows(text: str) -> dict[str, tuple[int, list[str]]]:
    lines = text.splitlines()
    start = next(i for i, line in enumerate(lines) if line.startswith("## 8. "))
    end = next(i for i, line in enumerate(lines) if i > start and line.startswith("## 9. "))
    rows: dict[str, tuple[int, list[str]]] = {}
    for i in range(start, end):
        line = lines[i]
        if not line.startswith("| `packages/jaeger-"):
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        match = PKG_CELL_RE.search(cells[0])
        if not match:
            continue
        rows[match.group(1)] = (i, cells)
    return rows


def allowed_index(cells: list[str]) -> int:
    if len(cells) == 5:
        return 3
    if len(cells) == 4:
        return 2
    raise ValueError(f"unexpected section 8 column count {len(cells)}")


def readme_declared(text: str) -> list[str] | None:
    match = DECLARED_RE.search(text)
    if not match:
        return None
    body = match.group(1).strip().rstrip(".")
    if body == "none":
        return []
    return re.findall(r"`(jaeger-[a-z0-9-]+)`", body)


def readme_optional(text: str) -> dict[str, list[str]] | None:
    match = OPTIONAL_RE.search(text)
    if not match:
        return None
    body = match.group(1).strip().rstrip(".")
    if body == "none":
        return {}
    optional: dict[str, list[str]] = {}
    for part in body.split(";"):
        part = part.strip()
        if not part:
            continue
        extra, names = part.split(":", 1)
        optional[extra.strip().strip("`")] = re.findall(r"`(jaeger-[a-z0-9-]+)`", names)
    return optional


def collect_issues() -> list[str]:
    issues: list[str] = []
    pkgs = package_dirs()
    if len(pkgs) != 40:
        issues.append(f"expected 40 packages, found {len(pkgs)}")
    arch_text = ARCH.read_text(encoding="utf-8")
    rows = section8_rows(arch_text)
    expected = {p.name for p in pkgs}
    if set(rows) != expected:
        missing = sorted(expected - set(rows))
        extra = sorted(set(rows) - expected)
        if missing:
            issues.append(f"Section 8 missing packages: {missing}")
        if extra:
            issues.append(f"Section 8 lists unknown packages: {extra}")
    for pkg in pkgs:
        readme = pkg / "README.md"
        if not readme.is_file():
            issues.append(f"{pkg.name}: README.md missing")
            continue
        required, optional = declared_siblings(pkg)
        text = readme.read_text(encoding="utf-8")
        if GENERATED_MARKER in text:
            documented = readme_declared(text)
            if documented != required:
                issues.append(
                    f"{pkg.name}: README declared siblings {documented} != pyproject {required}"
                )
            documented_opt = readme_optional(text)
            if optional:
                if documented_opt != optional:
                    issues.append(
                        f"{pkg.name}: README optional siblings {documented_opt} != pyproject {optional}"
                    )
            elif documented_opt not in (None, {}):
                issues.append(
                    f"{pkg.name}: README lists optional siblings {documented_opt} but pyproject has none"
                )
            undeclared = UNDECLARED_RE.search(text)
            if undeclared:
                claimed = re.findall(r"`(jaeger-[a-z0-9-]+)`", undeclared.group(1))
                declared = set(required)
                for names in optional.values():
                    declared.update(names)
                stale = [n for n in claimed if n in declared]
                if stale:
                    issues.append(
                        f"{pkg.name}: README still says imported but not declared: {stale}"
                    )
            export_match = EXPORT_RE.search(text)
            live = export_count(pkg)
            if export_match is None:
                issues.append(f"{pkg.name}: generated README missing __all__ export count")
            elif live is None:
                issues.append(f"{pkg.name}: could not read live __all__")
            elif int(export_match.group(1)) != live:
                issues.append(
                    f"{pkg.name}: README __all__ count {export_match.group(1)} != live {live}"
                )
        else:
            documented = readme_declared(text)
            if documented is not None and documented != required:
                issues.append(
                    f"{pkg.name}: README declared siblings {documented} != pyproject {required}"
                )
            export_match = EXPORT_RE.search(text)
            live = export_count(pkg)
            if (
                export_match is not None
                and live is not None
                and int(export_match.group(1)) != live
            ):
                issues.append(
                    f"{pkg.name}: README __all__ count {export_match.group(1)} != live {live}"
                )
        if pkg.name not in rows:
            continue
        _idx, cells = rows[pkg.name]
        try:
            cell = cells[allowed_index(cells)]
            got_req, got_opt = parse_architecture_cell(cell)
        except (ValueError, IndexError) as exc:
            issues.append(f"{pkg.name}: cannot parse Section 8 allowed cell: {exc}")
            continue
        if got_req != required or got_opt != optional:
            issues.append(
                f"{pkg.name}: Section 8 allowed {got_req} optional {got_opt} "
                f"!= pyproject {required} optional {optional}"
            )
    return issues


def fix_readme(pkg: Path) -> bool:
    readme = pkg / "README.md"
    text = readme.read_text(encoding="utf-8")
    if GENERATED_MARKER not in text:
        return False
    required, optional = declared_siblings(pkg)
    original = text
    declared_line = (
        "- Declared sibling packages (`pyproject.toml`): "
        + format_names(required, prefixed=True)
        + "."
    )
    text = DECLARED_RE.sub(declared_line, text, count=1)
    opt_line = None
    if optional:
        opt_line = (
            "- Declared optional sibling packages (`pyproject.toml`): "
            + format_optional(optional, prefixed=True)
            + "."
        )
    if OPTIONAL_RE.search(text):
        if opt_line:
            text = OPTIONAL_RE.sub(opt_line, text, count=1)
        else:
            text = re.sub(OPTIONAL_RE.pattern + r"\n?", "", text, count=1)
    elif opt_line:
        text = DECLARED_RE.sub(lambda m: m.group(0) + "\n" + opt_line, text, count=1)
    declared = set(required)
    for names in optional.values():
        declared.update(names)
    match = UNDECLARED_RE.search(text)
    if match:
        claimed = re.findall(r"`(jaeger-[a-z0-9-]+)`", match.group(1))
        remaining = [n for n in claimed if n not in declared]
        if not remaining:
            text = UNDECLARED_RE.sub(
                "- Imported but not declared in `pyproject.toml`: none.", text, count=1
            )
        elif remaining != claimed:
            text = UNDECLARED_RE.sub(
                "- Imported but not declared in `pyproject.toml`: "
                + format_names(remaining, prefixed=True)
                + ".",
                text,
                count=1,
            )
    live = export_count(pkg)
    if live is not None:
        text = EXPORT_RE.sub(f"(`__all__`, {live} names)", text, count=1)
    if text != original:
        readme.write_text(text, encoding="utf-8")
        return True
    return False


def fix_architecture() -> bool:
    text = ARCH.read_text(encoding="utf-8")
    lines = text.splitlines()
    rows = section8_rows(text)
    changed = False
    for pkg in package_dirs():
        if pkg.name not in rows:
            continue
        idx, cells = rows[pkg.name]
        col = allowed_index(cells)
        required, optional = declared_siblings(pkg)
        new_cell = architecture_cell(required, optional)
        if cells[col] != new_cell:
            cells[col] = new_cell
            lines[idx] = "| " + " | ".join(cells) + " |"
            changed = True
    if changed:
        ending = "\n" if text.endswith("\n") else ""
        ARCH.write_text("\n".join(lines) + ending, encoding="utf-8")
    return changed


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="fail if docs drifted")
    mode.add_argument("--fix", action="store_true", help="rewrite drifted README and Section 8 cells")
    args = parser.parse_args(argv)
    if args.fix:
        fixed = [pkg.name for pkg in package_dirs() if fix_readme(pkg)]
        arch_changed = fix_architecture()
        print("fixed READMEs:", ", ".join(fixed) if fixed else "none")
        print("fixed Section 8:", "yes" if arch_changed else "no")
    issues = collect_issues()
    if issues:
        print("architecture docs drift:")
        for issue in issues:
            print(f"- {issue}")
        return 1
    print("architecture docs drift: none")
    return 0


if __name__ == "__main__":
    sys.exit(main())
