"""Browser AXTree Grounding Compressor extension for JaegerAI.

Adapted from OpenJarvis (Apache-2.0) by OpenJarvis Contributors
(Stanford Hazy Research / Scaling Intelligence Lab).
Pure Python standard library implementation.
"""

from __future__ import annotations

import json
from typing import Any, Mapping

_INTERACTIVE_ROLES = frozenset(
    {
        "button",
        "link",
        "textbox",
        "searchbox",
        "combobox",
        "checkbox",
        "radio",
        "switch",
        "slider",
        "spinbutton",
        "tab",
        "menuitem",
        "menuitemcheckbox",
        "menuitemradio",
        "option",
        "treeitem",
        "listbox",
    }
)

_DECORATIVE_ROLES = frozenset(
    {
        "none",
        "presentation",
        "generic",
        "group",
        "section",
        "separator",
        "img",
        "image",
        "svg",
        "rootwebarea",
        "webarea",
        "document",
        "paragraph",
        "list",
        "listitem",
        "region",
    }
)


class AXTreeCompressor:
    """Converts verbose accessibility trees into numbered interactive ref lists."""

    def compress(
        self,
        tree: Mapping[str, Any] | None,
        *,
        max_depth: int = 16,
        max_refs: int = 200,
        include_headings: bool = False,
    ) -> dict[str, Any]:
        """Compress an accessibility tree dict into `[1] role "name" ...` lines."""
        if not isinstance(tree, Mapping) or not tree:
            return {
                "compressed_text": "",
                "refs": [],
                "raw_node_count": 0,
                "kept_node_count": 0,
                "raw_chars": 0,
                "compressed_chars": 0,
                "reduction_ratio": 0.0,
            }

        raw_chars = len(json.dumps(tree, ensure_ascii=False))
        lines: list[str] = []
        refs: list[dict[str, Any]] = []
        stats = {"raw_nodes": 0}
        depth_cap = max(1, int(max_depth or 16))
        ref_cap = max(1, int(max_refs or 200))

        def _walk(node: Any, depth: int) -> None:
            if not isinstance(node, Mapping):
                return
            stats["raw_nodes"] += 1
            if depth > depth_cap:
                return

            role_raw = str(node.get("role") or "").strip()
            role = role_raw.lower()
            name = " ".join(str(node.get("name") or "").split())
            value = node.get("value")
            focusable = bool(node.get("focusable", False))
            disabled = bool(node.get("disabled", False))
            checked = node.get("checked")
            expanded = node.get("expanded")

            is_interactive = (role in _INTERACTIVE_ROLES) or (focusable and role not in _DECORATIVE_ROLES)
            is_heading = include_headings and role == "heading" and bool(name)
            has_signal = bool(name) or (value is not None and str(value) != "") or focusable

            if (is_interactive and has_signal) or is_heading:
                if len(refs) < ref_cap:
                    ref_id = len(refs) + 1
                    line = self._format_ref_line(
                        ref_id=ref_id,
                        role=role_raw or "unknown",
                        name=name,
                        value=value,
                        disabled=disabled,
                        checked=checked,
                        expanded=expanded,
                    )
                    lines.append(line)
                    refs.append(
                        {
                            "ref": ref_id,
                            "role": role_raw or "unknown",
                            "name": name,
                            "value": "" if value is None else str(value),
                            "focusable": focusable,
                            "disabled": disabled,
                        }
                    )

            children = node.get("children")
            if isinstance(children, list):
                for child in children:
                    _walk(child, depth + 1)

        _walk(tree, 0)
        compressed_text = "\n".join(lines)
        compressed_chars = len(compressed_text)
        reduction_ratio = (
            round(max(0.0, 1.0 - (compressed_chars / raw_chars)), 4) if raw_chars > 0 else 0.0
        )

        return {
            "compressed_text": compressed_text,
            "refs": refs,
            "raw_node_count": stats["raw_nodes"],
            "kept_node_count": len(refs),
            "raw_chars": raw_chars,
            "compressed_chars": compressed_chars,
            "reduction_ratio": reduction_ratio,
        }

    @staticmethod
    def _format_ref_line(
        *,
        ref_id: int,
        role: str,
        name: str,
        value: Any,
        disabled: bool,
        checked: Any,
        expanded: Any,
    ) -> str:
        parts = [f"[{ref_id}] {role}"]
        if name:
            safe_name = name.replace('"', "'")
            parts.append(f'"{safe_name}"')
        if value is not None:
            safe_val = str(value).replace('"', "'")
            parts.append(f'value="{safe_val}"')
        if checked is not None:
            parts.append(f"checked={str(bool(checked)).lower()}")
        if expanded is not None:
            parts.append(f"expanded={str(bool(expanded)).lower()}")
        if disabled:
            parts.append("disabled")
        return " ".join(parts)


_COMPRESSOR = AXTreeCompressor()


def _handle_compress(arguments: Mapping[str, Any] | None) -> dict[str, Any]:
    args = arguments or {}
    tree = args.get("tree") or args.get("axtree")
    return _COMPRESSOR.compress(
        tree if isinstance(tree, Mapping) else {},
        max_depth=int(args.get("max_depth") or 16),
        max_refs=int(args.get("max_refs") or 200),
        include_headings=bool(args.get("include_headings", False)),
    )


def register(ctx: Any) -> None:
    """Register browser AXTree grounding tool and slot."""
    ctx.register_tool(
        "compress_axtree",
        _handle_compress,
        description="Compress a verbose browser accessibility tree into a compact numbered interactive reference list.",
        parameters={
            "type": "object",
            "properties": {
                "tree": {"type": "object", "description": "Accessibility tree root node dictionary."},
                "max_depth": {"type": "integer"},
                "max_refs": {"type": "integer"},
                "include_headings": {"type": "boolean"},
            },
            "required": ["tree"],
        },
        read_only=True,
    )
    if hasattr(ctx, "register_slot"):
        ctx.register_slot("browser_grounding", _COMPRESSOR)


def teardown() -> None:
    """No persistent state to release."""
    return None
