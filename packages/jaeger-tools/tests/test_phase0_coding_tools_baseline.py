"""Phase 0 red-baseline regressions for JaegerAI coding tool primitives."""

from __future__ import annotations

from pathlib import Path

from jaeger_tools.builtins import register_builtin_tools
from jaeger_tools.registry import ToolRegistry


def _make_registry(ws: Path) -> ToolRegistry:
    reg = ToolRegistry(workspace=ws)
    register_builtin_tools(reg, workspace=ws)
    return reg


def test_read_file_default_limit_exceeds_120_lines(tmp_path: Path) -> None:
    target = tmp_path / "big.py"
    target.write_text("\n".join(f"x_{i} = {i}" for i in range(1, 501)) + "\n", encoding="utf-8")
    reg = _make_registry(tmp_path)
    res = reg.execute("read_file", {"path": "big.py"})
    assert res.ok is True
    assert res.metadata["returned"] == 500


def test_search_files_respects_gitignore_and_supports_higher_limit(tmp_path: Path) -> None:
    (tmp_path / ".gitignore").write_text("ignored_dir/\n", encoding="utf-8")
    (tmp_path / "ignored_dir").mkdir()
    (tmp_path / "ignored_dir" / "noise.py").write_text("MATCH_TOKEN = 1\n", encoding="utf-8")
    src = tmp_path / "app.py"
    src.write_text("\n".join(f"MATCH_TOKEN_{i} = {i}" for i in range(80)) + "\n", encoding="utf-8")

    reg = _make_registry(tmp_path)
    res = reg.execute("search_files", {"pattern": "MATCH_TOKEN", "max_results": 80})
    assert res.ok is True
    lines = [ln for ln in res.output.splitlines() if ln.strip()]
    assert len(lines) == 80
    assert not any("ignored_dir" in ln for ln in lines)


def test_edit_file_supports_batched_edits_and_reports_non_syntax_diagnostics_without_rollback(tmp_path: Path) -> None:
    target = tmp_path / "mod.py"
    target.write_text("def a():\n    return 1\n\ndef b():\n    return 2\n", encoding="utf-8")
    reg = _make_registry(tmp_path)

    # Batched multi-hunk edits in one call.
    res = reg.execute(
        "edit_file",
        {
            "path": "mod.py",
            "edits": [
                {"target": "return 1", "replacement": "return 10"},
                {"target": "return 2", "replacement": "return 20"},
            ],
        },
    )
    assert res.ok is True
    text = target.read_text(encoding="utf-8")
    assert "return 10" in text and "return 20" in text

    # Multi-step refactor where step 1 references helper_fn before step 2 defines it must NOT roll back!
    res2 = reg.execute(
        "edit_file",
        {
            "path": "mod.py",
            "target": "return 10",
            "replacement": "return helper_fn(10)",
        },
    )
    assert res2.ok is True
    assert "return helper_fn(10)" in target.read_text(encoding="utf-8")
