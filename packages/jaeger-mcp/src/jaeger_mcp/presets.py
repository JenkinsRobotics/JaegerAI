"""First-class ecosystem MCP server presets (Aether Studio, REA, and extensible local tools)."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Mapping

from .client import MCPServerConfig


@dataclass(frozen=True)
class MCPServerPreset:
    preset_id: str
    name: str
    title: str
    description: str
    transport: str  # "streamable_http" | "stdio" | "sse"
    default_url: str = ""
    default_command: str = ""
    default_args: tuple[str, ...] = ()
    requires_token: bool = False
    token_label: str = "Bearer Token (optional)"
    category: str = "ecosystem"
    instructions: str = ""
    tags: tuple[str, ...] = ()
    supports_multi_account: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "preset_id": self.preset_id,
            "name": self.name,
            "title": self.title,
            "description": self.description,
            "transport": self.transport,
            "default_url": self.default_url,
            "default_command": self.default_command,
            "default_args": list(self.default_args),
            "requires_token": self.requires_token,
            "token_label": self.token_label,
            "category": self.category,
            "instructions": self.instructions,
            "tags": list(self.tags),
            "supports_multi_account": self.supports_multi_account,
        }


BUILTIN_MCP_PRESETS: tuple[MCPServerPreset, ...] = (
    MCPServerPreset(
        preset_id="aether_studio",
        name="aether_studio",
        title="Aether Studio & Aether-CAD",
        description="Connects Jaeger to your local Aether Studio host (:8780) for parametric CAD parts, assemblies, verification, and viewport PNG inspection.",
        transport="streamable_http",
        default_url="http://127.0.0.1:8780/mcp",
        requires_token=False,
        token_label="Studio Agent Connection Bearer Token",
        category="jenkins_robotics",
        tags=("cad", "3d", "aether", "parametric", "viewport"),
        supports_multi_account=True,
    ),
    MCPServerPreset(
        preset_id="jaeger_arena",
        name="jaeger_arena",
        title="Jaeger Arena (Training & Challenges)",
        description="Connects Jaeger to your local Jaeger Arena server (:8792) for skill-tree worlds, practice challenges, and verified XP progression.",
        transport="streamable_http",
        default_url="http://127.0.0.1:8792/mcp/",
        requires_token=True,
        token_label="Arena Participant Bearer Token",
        category="jenkins_robotics",
        tags=("arena", "training", "challenges", "xp"),
        supports_multi_account=True,
    ),
    MCPServerPreset(
        preset_id="rea",
        name="rea",
        title="REA (Reverse Engineer Anything)",
        description="Bridges Jaeger to Ghidra, Hopper, JADX, Electron, and APK binary analysis via the MIT REA MCP server.",
        transport="stdio",
        default_command="npx",
        default_args=("-y", "rea-agents", "mcp"),
        requires_token=False,
        category="reverse_engineering",
        tags=("ghidra", "hopper", "jadx", "binary", "decompile", "apk"),
    ),
    MCPServerPreset(
        preset_id="homeclaw",
        name="homeclaw",
        title="Apple Home (HomeClaw)",
        description="Deep Apple HomeKit control and management — devices, live states, rooms, zones, groups, renaming accessories/services/rooms, scenes, and automations locally via the HomeClaw Mac app.",
        transport="stdio",
        default_command="node",
        default_args=("/Applications/HomeClaw.app/Contents/Resources/mcp-server.js",),
        default_url="http://127.0.0.1:9090/mcp",
        requires_token=False,
        category="apple_home",
        tags=("homekit", "smart-home", "scenes", "accessories", "apple"),
        supports_multi_account=True,
    ),
    MCPServerPreset(
        preset_id="chrome_devtools",
        name="chrome_devtools",
        title="Chrome DevTools MCP",
        description="Official Google Chrome DevTools MCP server — inspect live DOMs, console errors, network requests, screenshots, CSS styles, and performance traces in real Chrome.",
        transport="stdio",
        default_command="npx",
        default_args=("-y", "chrome-devtools-mcp@latest"),
        requires_token=False,
        category="qa_browser",
        tags=("chrome", "browser", "dom", "devtools", "network", "qa"),
    ),
    MCPServerPreset(
        preset_id="playwright",
        name="playwright",
        title="Playwright MCP",
        description="Official Microsoft Playwright MCP server — deterministic accessibility-tree snapshots, clicks, form fills, console/network capture, and end-to-end web app QA.",
        transport="stdio",
        default_command="npx",
        default_args=("-y", "@playwright/mcp@latest", "--headless", "--browser", "chrome", "--isolated"),
        requires_token=False,
        category="qa_browser",
        tags=("playwright", "browser", "e2e", "automation", "qa"),
    ),
    MCPServerPreset(
        preset_id="ui_ux_suite",
        name="ui_ux_suite",
        title="UI/UX Suite Design Linter MCP",
        description="Automated 12-dimension UI/UX design, WCAG 2.2 / APCA contrast, typography, and layout linter returning exact file:line fixes for React/CSS/Tailwind codebases.",
        transport="stdio",
        default_command="npx",
        default_args=("-y", "ui-ux-suite@latest", "--mcp"),
        requires_token=False,
        category="qa_design",
        tags=("design", "wcag", "accessibility", "contrast", "css", "linter"),
    ),
)

_PRESETS_BY_ID: dict[str, MCPServerPreset] = {p.preset_id: p for p in BUILTIN_MCP_PRESETS}


_ACCOUNT_SLUG_RE = re.compile(r"[^a-z0-9_-]+")


def account_server_name(base_name: str, account_label: str = "") -> str:
    """Build a deterministic multi-account server name (e.g. aether_studio__work)."""
    clean_base = str(base_name or "").strip()
    clean_label = str(account_label or "").strip()
    if not clean_label:
        return clean_base
    slug = _ACCOUNT_SLUG_RE.sub("_", clean_label.lower()).strip("_-")
    if not slug:
        return clean_base
    return f"{clean_base}__{slug}"


def list_mcp_presets() -> list[dict[str, Any]]:
    return [p.to_dict() for p in BUILTIN_MCP_PRESETS]


def search_mcp_presets(query: str = "", *, category: str = "") -> list[dict[str, Any]]:
    """Filter built-in MCP catalog presets by free-text tokens and/or category."""
    clean_cat = str(category or "").strip().lower()
    tokens = [t for t in re.split(r"\s+", str(query or "").strip().lower()) if t]
    out: list[dict[str, Any]] = []
    for preset in BUILTIN_MCP_PRESETS:
        if clean_cat and preset.category.lower() != clean_cat:
            continue
        if tokens:
            haystack = " ".join(
                (
                    preset.preset_id,
                    preset.name,
                    preset.title,
                    preset.description,
                    preset.category,
                    preset.instructions,
                    " ".join(preset.tags),
                )
            ).lower()
            if not all(tok in haystack for tok in tokens):
                continue
        out.append(preset.to_dict())
    return out


def build_preset_config(
    preset_id: str,
    *,
    url: str | None = None,
    bearer_token: str | None = None,
    command: str | None = None,
    args: list[str] | tuple[str, ...] | None = None,
    headers: Mapping[str, str] | None = None,
    name: str | None = None,
    transport: str | None = None,
    timeout_s: float = 30.0,
    account_label: str | None = None,
    instructions: str | None = None,
) -> MCPServerConfig:
    """Build a ready-to-save MCPServerConfig from a built-in ecosystem preset."""
    pid = str(preset_id or "").strip().lower()
    preset = _PRESETS_BY_ID.get(pid)
    if preset is None:
        raise KeyError(f"Unknown MCP preset: {preset_id!r}. Available: {', '.join(_PRESETS_BY_ID)}")

    merged_headers: dict[str, str] = {str(k): str(v) for k, v in (headers or {}).items()}
    tok = str(bearer_token or "").strip()
    if tok:
        merged_headers["Authorization"] = tok if tok.lower().startswith("bearer ") else f"Bearer {tok}"

    clean_account = str(account_label or "").strip()
    explicit_name = str(name or "").strip()
    resolved_name = explicit_name or account_server_name(preset.name, clean_account)
    resolved_instructions = (
        preset.instructions if instructions is None else str(instructions).strip()
    )

    return MCPServerConfig(
        name=resolved_name or preset.name,
        transport=str(transport or preset.transport).strip() or preset.transport,
        url=str(url if url is not None else preset.default_url).strip(),
        command=str(command if command is not None else preset.default_command).strip(),
        args=tuple(str(a) for a in (args if args is not None else preset.default_args)),
        headers=merged_headers,
        timeout_s=float(timeout_s or 30.0),
        enabled=True,
        account_label=clean_account,
        instructions=resolved_instructions,
        preset_id=preset.preset_id,
    )


__all__ = [
    "BUILTIN_MCP_PRESETS",
    "MCPServerPreset",
    "account_server_name",
    "build_preset_config",
    "list_mcp_presets",
    "search_mcp_presets",
]
