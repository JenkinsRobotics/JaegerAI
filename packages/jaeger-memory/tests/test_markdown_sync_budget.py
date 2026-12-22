"""Tests for bounded markdown memory export without blocking SQLite durability."""

from __future__ import annotations

from pathlib import Path

from jaeger_memory.markdown_sync import export_memory_markdown
from jaeger_memory.store import SqliteStateMemory


def test_export_memory_markdown_compacts_cleanly_within_char_budget(tmp_path: Path) -> None:
    mem = SqliteStateMemory(tmp_path / "mem.sqlite3")
    for i in range(40):
        mem.remember(f"fact_{i:02d}", f"Detailed durable preference number {i} with context", subject="owner")

    res = export_memory_markdown(mem, tmp_path, max_chars=600)
    rendered = Path(res["memory_md"]).read_text(encoding="utf-8")
    assert res["compacted"] is True
    assert res["omitted_lines"] > 0
    assert len(rendered) <= 600
    assert "full facts remain in SQLite" in rendered
    # SQLite still retains 100% of facts and accepts new writes!
    mem.remember("fact_new", "still writable", subject="owner")
    assert mem.recall("fact_new", subject="owner") == "still writable"
