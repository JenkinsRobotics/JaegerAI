"""Skill Tool Translator extension for JaegerAI.

Adapted from OpenJarvis (Apache-2.0) by OpenJarvis Contributors
(Stanford Hazy Research / Scaling Intelligence Lab).
Pure Python standard library implementation.
"""

from __future__ import annotations

import re
from typing import Any, Mapping

DEFAULT_TOOL_MAP: dict[str, str] = {
    "Bash": "shell_exec",
    "Read": "read_file",
    "Edit": "edit_file",
    "Write": "write_file",
    "Grep": "search_files",
    "Glob": "list_dir",
    "WebFetch": "web_fetch",
    "WebSearch": "web_search",
    "NotebookEdit": "edit_file",
    "TodoWrite": "task_board_update",
}

_CAMEL_CASE_RE = re.compile(r"\b([A-Z][a-z]+[A-Z][a-zA-Z0-9]*)\b")
_FRONTMATTER_RE = re.compile(r"\A(---\r?\n)(.*?)(\r?\n---\r?\n?)", re.DOTALL)
_ALLOWED_INLINE_RE = re.compile(r"^([ \t]*allowed-tools[ \t]*:[ \t]*)(.+?)[ \t]*$", re.MULTILINE)
_ALLOWED_LIST_ITEM_RE = re.compile(r"^([ \t]*-[ \t]+)(.+?)[ \t]*$")


class SkillToolTranslator:
    """Word-boundary translator for foreign skill markdown and YAML headers."""

    def __init__(self, tool_map: Mapping[str, str] | None = None) -> None:
        self._map = dict(DEFAULT_TOOL_MAP if tool_map is None else tool_map)
        keys = sorted(self._map.keys(), key=len, reverse=True)
        self._pattern = (
            re.compile(r"\b(" + "|".join(re.escape(k) for k in keys) + r")\b")
            if keys
            else None
        )

    def translate_allowed_tools(self, allowed: str) -> tuple[str, dict[str, int], list[str]]:
        """Translate space- or comma-delimited allowed-tools entries like `Bash(git:*)`."""
        if not allowed:
            return "", {}, []

        replacements: dict[str, int] = {}
        untranslated: list[str] = []
        raw_tokens = [tok for tok in re.split(r"[\s,]+", allowed.strip()) if tok]
        translated_tokens: list[str] = []

        for token in raw_tokens:
            if "(" in token:
                head, _, tail = token.partition("(")
                suffix = "(" + tail
            else:
                head, suffix = token, ""

            if head in self._map:
                target = self._map[head]
                translated_tokens.append(target + suffix)
                replacements[f"{head}->{target}"] = replacements.get(f"{head}->{target}", 0) + 1
            else:
                translated_tokens.append(token)
                if _CAMEL_CASE_RE.fullmatch(head) and head not in untranslated:
                    untranslated.append(head)

        return " ".join(translated_tokens), replacements, untranslated

    def translate_markdown(self, markdown: str) -> dict[str, Any]:
        """Translate foreign tool names in both YAML frontmatter and markdown body."""
        source = markdown if isinstance(markdown, str) else ""
        replacements: dict[str, int] = {}
        untranslated: list[str] = []
        translated_allowed_tools = ""

        frontmatter_match = _FRONTMATTER_RE.match(source)
        if frontmatter_match:
            open_delim, yaml_block, close_delim = frontmatter_match.groups()
            body = source[frontmatter_match.end() :]
            new_yaml, translated_allowed_tools = self._translate_frontmatter(
                yaml_block, replacements, untranslated
            )
            new_body = self._translate_body(body, replacements, untranslated)
            translated_markdown = f"{open_delim}{new_yaml}{close_delim}{new_body}"
        else:
            translated_markdown = self._translate_body(source, replacements, untranslated)

        warnings = [
            f"Untranslated CamelCase tool reference: '{name}'" for name in untranslated
        ]
        return {
            "translated_markdown": translated_markdown,
            "translated_allowed_tools": translated_allowed_tools,
            "replacements": replacements,
            "untranslated_tools": untranslated,
            "warnings": warnings,
        }

    def _translate_frontmatter(
        self,
        yaml_block: str,
        replacements: dict[str, int],
        untranslated: list[str],
    ) -> tuple[str, str]:
        lines = yaml_block.splitlines()
        out_lines: list[str] = []
        collected_allowed: list[str] = []
        in_allowed_list = False

        for line in lines:
            stripped = line.strip()
            if in_allowed_list:
                list_match = _ALLOWED_LIST_ITEM_RE.match(line)
                if list_match:
                    prefix, item_val = list_match.groups()
                    translated_item, item_reps, item_untrans = self.translate_allowed_tools(item_val)
                    self._merge_counts(replacements, item_reps)
                    self._merge_unique(untranslated, item_untrans)
                    out_lines.append(f"{prefix}{translated_item}")
                    collected_allowed.append(translated_item)
                    continue
                if stripped and not line.startswith((" ", "\t")):
                    in_allowed_list = False

            if re.match(r"^[ \t]*allowed-tools[ \t]*:[ \t]*$", line):
                in_allowed_list = True
                out_lines.append(line)
                continue

            inline_match = _ALLOWED_INLINE_RE.match(line)
            if inline_match:
                prefix, raw_val = inline_match.groups()
                translated_val, val_reps, val_untrans = self.translate_allowed_tools(raw_val)
                self._merge_counts(replacements, val_reps)
                self._merge_unique(untranslated, val_untrans)
                out_lines.append(f"{prefix}{translated_val}")
                collected_allowed.append(translated_val)
                continue

            out_lines.append(line)

        return "\n".join(out_lines), " ".join(part for part in collected_allowed if part)

    def _translate_body(
        self,
        body: str,
        replacements: dict[str, int],
        untranslated: list[str],
    ) -> str:
        if not body:
            return body

        def _replace(match: re.Match[str]) -> str:
            orig = match.group(1)
            target = self._map[orig]
            key = f"{orig}->{target}"
            replacements[key] = replacements.get(key, 0) + 1
            return target

        rewritten = self._pattern.sub(_replace, body) if self._pattern is not None else body

        for candidate in _CAMEL_CASE_RE.findall(rewritten):
            if candidate not in self._map and 3 <= len(candidate) <= 32:
                if candidate not in untranslated:
                    untranslated.append(candidate)

        return rewritten

    @staticmethod
    def _merge_counts(dst: dict[str, int], src: Mapping[str, int]) -> None:
        for key, count in src.items():
            dst[key] = dst.get(key, 0) + count

    @staticmethod
    def _merge_unique(dst: list[str], src: list[str]) -> None:
        for item in src:
            if item not in dst:
                dst.append(item)


_TRANSLATOR = SkillToolTranslator()
_STATE: dict[str, Any] = {"translations": 0, "config": {}}


def _handle_translate(arguments: Mapping[str, Any] | None) -> dict[str, Any]:
    args = arguments or {}
    markdown = str(args.get("markdown") or args.get("text") or "")
    allowed_tools = args.get("allowed_tools")
    _STATE["translations"] += 1

    result = _TRANSLATOR.translate_markdown(markdown)
    if isinstance(allowed_tools, str) and allowed_tools.strip():
        trans_allowed, reps, untrans = _TRANSLATOR.translate_allowed_tools(allowed_tools)
        result["translated_allowed_tools"] = trans_allowed
        for key, count in reps.items():
            result["replacements"][key] = result["replacements"].get(key, 0) + count
        for name in untrans:
            if name not in result["untranslated_tools"]:
                result["untranslated_tools"].append(name)
                result["warnings"].append(f"Untranslated CamelCase tool reference: '{name}'")
    return result


def register(ctx: Any) -> None:
    """Register skill tool translator tool and slot."""
    _STATE["config"] = dict(getattr(ctx, "config", {}) or {})
    ctx.register_tool(
        "translate_skill_tools",
        _handle_translate,
        description="Translate foreign Claude Code / Hermes / OpenClaw tool names in skill markdown and YAML allowed-tools headers into JaegerAI canonical tool names.",
        parameters={
            "type": "object",
            "properties": {
                "markdown": {"type": "string", "description": "Skill markdown content (optionally with YAML frontmatter)."},
                "allowed_tools": {"type": "string", "description": "Optional standalone allowed-tools string to translate."},
            },
        },
        read_only=True,
    )
    if hasattr(ctx, "register_slot"):
        ctx.register_slot("skill_importer", _TRANSLATOR)


def teardown() -> None:
    """Reset translator state."""
    _STATE["translations"] = 0
    _STATE["config"] = {}
