"""Isolated pytest suite for extensions/openjarvis/skill-tool-translator."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from typing import Any


class _StubContext:
    def __init__(self) -> None:
        self.config: dict[str, Any] = {}
        self.tools: dict[str, Any] = {}
        self.slots: dict[str, Any] = {}

    def register_tool(self, name: str, handler: Any = None, **_kwargs: Any) -> None:
        self.tools[name] = handler

    def register_slot(self, slot_type: str, impl: Any) -> None:
        self.slots[slot_type] = impl


def _load_module():
    entry = Path(__file__).parent / "extension.py"
    spec = importlib.util.spec_from_file_location("oj_skill_tool_translator_test", str(entry))
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_translates_all_ten_standard_tools_and_yaml_header() -> None:
    mod = _load_module()
    translator = mod.SkillToolTranslator()

    skill_doc = """---
name: sample-skill
allowed-tools: Bash(git:*) Read Edit Write Grep Glob WebFetch WebSearch NotebookEdit TodoWrite
---
Use `Bash` to run tests, `Read` to inspect files, `Edit` and `Write` to patch code.
Search with `Grep` or `Glob`. Lookup docs via `WebFetch` and `WebSearch`.
Update notebooks with `NotebookEdit` and track items via `TodoWrite`.
"""
    res = translator.translate_markdown(skill_doc)
    body = res["translated_markdown"]

    assert "allowed-tools: shell_exec(git:*) read_file edit_file write_file search_files list_dir web_fetch web_search edit_file task_board_update" in body
    assert "`shell_exec`" in body
    assert "`read_file`" in body
    assert "`edit_file`" in body
    assert "`write_file`" in body
    assert "`search_files`" in body
    assert "`list_dir`" in body
    assert "`web_fetch`" in body
    assert "`web_search`" in body
    assert "`task_board_update`" in body
    assert res["untranslated_tools"] == []
    assert res["warnings"] == []


def test_word_boundary_safety_and_untranslated_warnings() -> None:
    mod = _load_module()
    translator = mod.SkillToolTranslator()

    doc = "Reader and Global Writing Editorial notes stay intact, while `Bash` and `CustomBrowserTool` are checked."
    res = translator.translate_markdown(doc)
    out = res["translated_markdown"]
    assert "Reader and Global Writing Editorial" in out
    assert "`shell_exec`" in out
    assert "CustomBrowserTool" in res["untranslated_tools"]
    assert any("CustomBrowserTool" in w for w in res["warnings"])


def test_register_tool_and_teardown() -> None:
    mod = _load_module()
    ctx = _StubContext()
    mod.register(ctx)
    assert "translate_skill_tools" in ctx.tools
    assert "skill_importer" in ctx.slots

    res = ctx.tools["translate_skill_tools"](
        {"markdown": "Call `Grep` then `TodoWrite`.", "allowed_tools": "Bash(pytest:*) MysteryTool"}
    )
    assert "`search_files`" in res["translated_markdown"]
    assert "`task_board_update`" in res["translated_markdown"]
    assert res["translated_allowed_tools"] == "shell_exec(pytest:*) MysteryTool"
    assert "MysteryTool" in res["untranslated_tools"]
    mod.teardown()
