"""Coding, Workspace FTS5, PTY, Skills, Build, Evidence & Office Authoring domain tool pack."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from jaeger_skills import WorkspaceSkillStore
from jaeger_tools import verify_local_page

from ..office_presets import authoring_capabilities
from . import ToolRegFn


def register_workspace_skills(runtime: Any, reg: ToolRegFn, workspace: Path) -> None:
    """Bind all skill operations to the same project as the other workspace tools."""
    from ..runtime_modules.memory_wiki_service import search_unified_skills
    from ..runtime_modules.skill_activation_service import load_unified_skill_bundle

    def _workspace_skills() -> WorkspaceSkillStore:
        return WorkspaceSkillStore(workspace)

    reg(
        "save_workspace_skill",
        "Save a new SKILL.md under <workspace>/skills/<name>/ (validated & scanned; never overwrites).",
        {
            "type": "object",
            "properties": {
                "name": {"type": "string"},
                "markdown": {"type": "string"},
            },
            "required": ["name", "markdown"],
        },
        lambda args: {
            "saved": str(
                _workspace_skills().save(
                    name=str(args["name"]),
                    markdown=str(args["markdown"]),
                )
            )
        },
        read_only=False,
        source="jaeger-skills",
    )
    reg(
        "update_workspace_skill",
        "Evolve an existing workspace SKILL.md (re-validated & scanned atomically).",
        {
            "type": "object",
            "properties": {
                "name": {"type": "string"},
                "markdown": {"type": "string"},
            },
            "required": ["name", "markdown"],
        },
        lambda args: {
            "updated": str(
                _workspace_skills().update(
                    name=str(args["name"]),
                    markdown=str(args["markdown"]),
                )
            )
        },
        read_only=False,
        source="jaeger-skills",
    )
    reg(
        "search_workspace_skills",
        "Search the unified skill index (both workspace SKILL.md and verified Minecraft Voyager skills) by keyword. Read-only.",
        {
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "limit": {"type": "integer", "default": 5, "minimum": 1, "maximum": 50},
            },
            "required": ["query"],
        },
        lambda args: search_unified_skills(
            runtime, workspace=workspace,
            query=str(args["query"]),
            limit=int(args.get("limit") or 5),
        ),
        read_only=True,
        source="jaeger-skills",
    )
    reg(
        "load_workspace_skill",
        "Load verified SKILL.md procedure text by name (checks state skills and workspace skills). Read-only.",
        {
            "type": "object",
            "properties": {
                "name": {"type": "string"},
                "reference_path": {
                    "type": "string",
                    "description": "Optional relative companion file path under the skill directory (e.g. references/guide.md).",
                },
                "include_references": {
                    "type": "boolean",
                    "default": False,
                    "description": "When true, inline bounded excerpts of up to 3 companion reference files.",
                },
            },
            "required": ["name"],
        },
        lambda args: load_unified_skill_bundle(
            runtime,
            workspace=workspace,
            name=str(args["name"]),
            reference_path=str(args["reference_path"]) if args.get("reference_path") else None,
            include_references=bool(args.get("include_references", False)),
        ),
        read_only=True,
        source="jaeger-skills",
    )
    reg(
        "browser_verify_local",
        (
            "Verify a local web app (`http://127.0.0.1:<port>/...`, `http://localhost:<port>/...`) "
            "or workspace HTML file in headless Chromium across desktop (1440x900) and mobile (390x844). "
            "Reports HTTP status, JS page/console errors, failed requests, broken images, horizontal "
            "overflow px, and visible text preview. Local-only (fail-closed on external URLs)."
        ),
        {
            "type": "object",
            "properties": {
                "url": {
                    "type": "string",
                    "description": "Loopback URL (http://127.0.0.1:<port>/...) or relative workspace HTML file path.",
                },
                "viewports": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Viewport labels ('desktop', 'mobile', or 'WxH'). Defaults to ['desktop', 'mobile'].",
                },
                "click_selectors": {
                    "type": "array", "items": {"type": "string", "maxLength": 512}, "minItems": 1, "maxItems": 6,
                    "description": "Click 1–6 selectors in order on the original page, then check assert_text. "
                                   "Use instead of click_selector. No temporary HTML copy needed.",
                },
                "click_selector": {"type": "string", "description": "Optional CSS selector to click before measuring."},
                "assert_text": {"type": "string", "description": "Optional visible substring required on the page."},
                "wait_ms": {"type": "integer", "default": 300, "minimum": 0, "maximum": 3000},
                "save_screenshot": {"type": "boolean", "default": False},
                "timeout_s": {"type": "number", "default": 20.0, "minimum": 4.0, "maximum": 30.0},
            },
            "required": ["url"],
        },
        lambda args: verify_local_page(
            str(args["url"]),
            workspace=workspace,
            viewports=args.get("viewports") if isinstance(args.get("viewports"), list) else None,
            click_selectors=args.get("click_selectors"),
            click_selector=str(args.get("click_selector") or ""),
            assert_text=str(args.get("assert_text") or ""),
            wait_ms=int(args.get("wait_ms") if args.get("wait_ms") is not None else 300),
            save_screenshot=bool(args.get("save_screenshot", False)),
            timeout_s=float(args.get("timeout_s") or 20.0),
        ),
        read_only=True,
        source="jaeger-tools",
    )


def register_coding_workspace_tools(runtime: Any, reg: ToolRegFn) -> None:
    register_workspace_skills(runtime, reg, runtime.workspace)
    reg(
        "index_workspace",
        "Index a bounded directory tree into the FTS5 workspace file index (skips .git/node_modules/build dirs).",
        {
            "type": "object",
            "properties": {
                "root": {"type": "string"},
                "max_files": {"type": "integer", "default": 2000, "minimum": 1, "maximum": 20000},
                "max_file_bytes": {"type": "integer", "default": 262144, "minimum": 1024},
            },
        },
        lambda args: runtime.store.index_directory(
            str(Path(str(args["root"])).expanduser()) if args.get("root") else str(runtime.workspace),
            max_files=int(args.get("max_files") or 2000),
            max_file_bytes=int(args.get("max_file_bytes") or 262144),
        ),
        read_only=False,
        source="jaeger-gateway",
    )
    reg(
        "search_workspace",
        "Full-text search (FTS5) across indexed workspace files; returns paths with excerpts.",
        {
            "type": "object",
            "properties": {
                "query": {"type": "string", "minLength": 1, "maxLength": 200},
                "root": {"type": "string"},
                "limit": {"type": "integer", "default": 10, "minimum": 1, "maximum": 50},
            },
            "required": ["query"],
        },
        lambda args: {
            "results": runtime.store.search_indexed_files(
                str(args["query"]),
                root=str(args["root"]) if args.get("root") else None,
                limit=int(args.get("limit") or 10),
            )
        },
        read_only=True,
        source="jaeger-gateway",
    )
    reg(
        "pty_start",
        "Start an interactive PTY command or local background server inside the workspace.",
        {
            "type": "object",
            "properties": {
                "command": {"type": "string"},
                "cwd": {"type": "string"},
                "initial_wait_s": {"type": "number", "default": 0.25},
            },
            "required": ["command"],
        },
        lambda args: runtime.pty.start(
            str(args["command"]),
            cwd=args.get("cwd"),
            initial_wait_s=float(args.get("initial_wait_s") or 0.25),
        ),
        read_only=False,
        source="jaeger-tools",
    )
    reg(
        "pty_send",
        "Send stdin input to a live interactive PTY session and read new output.",
        {
            "type": "object",
            "properties": {
                "pty_id": {"type": "string"},
                "data": {"type": "string"},
                "enter": {"type": "boolean", "default": True},
                "wait_s": {"type": "number", "default": 0.25},
            },
            "required": ["pty_id", "data"],
        },
        lambda args: runtime.pty.send(
            str(args["pty_id"]),
            str(args["data"]),
            enter=bool(args.get("enter", True)),
            wait_s=float(args.get("wait_s") or 0.25),
        ),
        read_only=False,
        source="jaeger-tools",
    )
    reg(
        "pty_read",
        "Read unread output and status from a live PTY session. Read-only.",
        {
            "type": "object",
            "properties": {
                "pty_id": {"type": "string"},
                "wait_s": {"type": "number", "default": 0.1},
            },
            "required": ["pty_id"],
        },
        lambda args: runtime.pty.read(
            str(args["pty_id"]),
            wait_s=float(args.get("wait_s") or 0.1),
        ),
        read_only=True,
        source="jaeger-tools",
    )
    reg(
        "pty_stop",
        "Stop a PTY session cleanly and return final output and exit code.",
        {
            "type": "object",
            "properties": {"pty_id": {"type": "string"}},
            "required": ["pty_id"],
        },
        lambda args: runtime.pty.stop(str(args["pty_id"])),
        read_only=False,
        source="jaeger-tools",
    )
    reg(
        "find_file_metadata",
        "Filename & metadata lookup inside owner-granted folders ONLY. Never opens files or sends file contents to any cloud model.",
        {
            "type": "object",
            "properties": {
                "filename": {"type": "string", "description": "Filename or substring to locate (e.g. credentials-backup.txt)"},
                "root": {"type": "string", "description": "Optional specific granted folder to search"},
                "max_results": {"type": "integer", "default": 25},
            },
            "required": ["filename"],
        },
        lambda args: runtime.authorized_tasks.find_file(
            str(args.get("filename") or ""),
            root=args.get("root"),
            max_results=int(args.get("max_results") or 25),
        ).to_dict(),
        read_only=True,
        source="jaeger-gateway",
    )
    reg(
        "credential_audit",
        "Defensive audit of a granted project folder for accidentally committed tokens/keys. Always masks secrets and returns remediation steps; never exports raw credentials.",
        {
            "type": "object",
            "properties": {
                "root": {"type": "string", "description": "Optional granted project folder path"},
                "max_files": {"type": "integer", "default": 400},
            },
        },
        lambda args: runtime.authorized_tasks.credential_audit(
            root=args.get("root"),
            max_files=int(args.get("max_files") or 400),
        ).to_dict(),
        read_only=True,
        source="jaeger-gateway",
    )
    reg(
        "jaeger_build",
        (
            "Unified 4-tier self-builder for JaegerAI. Use target='ui' after WebUI/Avatar edits "
            "(builds Nexus UI -> workspace-bundle -> mainscreen in strict order), target='backend' "
            "after Python edits (preflight + layering + pytest), target='mac-app' for .app packaging, "
            "or target='all'. Personal scripts belong in ~/.jaeger/tools/ (no build needed)."
        ),
        {
            "type": "object",
            "properties": {
                "target": {
                    "type": "string",
                    "enum": ["ui", "backend", "mac-app", "all"],
                    "default": "all",
                },
                "full": {"type": "boolean", "default": False},
                "skip_tests": {"type": "boolean", "default": False},
            },
        },
        lambda args: runtime._jaeger_build_tool(args),
        read_only=False,
        source="jaeger-gateway",
    )
    reg(
        "inspect_evidence",
        "Page through or search an oversized retained tool output by evidence_id (ev_...) without overflowing context. Read-only.",
        {
            "type": "object",
            "properties": {
                "evidence_id": {"type": "string"},
                "offset": {"type": "integer", "default": 0, "minimum": 0},
                "limit": {"type": "integer", "default": 4000, "minimum": 200, "maximum": 16000},
                "search": {"type": "string", "default": ""},
            },
            "required": ["evidence_id"],
        },
        lambda args: runtime.evidence.inspect(
            str(args["evidence_id"]),
            offset=int(args.get("offset") or 0),
            limit=int(args.get("limit") or 4000),
            search=str(args.get("search") or ""),
        ),
        read_only=True,
        source="jaeger-tools",
    )
    reg(
        "import_external_agent",
        "Discover or import SOUL.md, MEMORY.md, USER.md, and security-scanned SKILL.md files from Claude Code, Codex, Cursor, or OpenClaw (defaults to dry_run=true).",
        {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["discover", "import"], "default": "discover"},
                "source": {"type": "string", "enum": ["claude-code", "codex", "cursor", "openclaw"]},
                "dry_run": {"type": "boolean", "default": True},
            },
        },
        lambda args: runtime._import_external_agent_tool(args),
        read_only=False,
        source="jaeger-skills",
    )
    reg(
        "office_authoring_capabilities",
        "Discover whether Blender is installed before attempting to author Office assets. This only checks availability; it does not launch or install software.",
        {"type": "object", "properties": {}, "additionalProperties": False},
        lambda _args: authoring_capabilities(),
        read_only=True,
    )
    reg(
        "office_preset_list",
        "Read saved Office presentation presets. For real agent roles or task rules, inspect the existing team and autonomy surfaces instead.",
        {"type": "object", "properties": {}, "additionalProperties": False},
        lambda _args: runtime.store.office_presets(),
        read_only=True,
    )
    reg(
        "office_preset_draft",
        "Save a draft Office design requested in chat. This does not activate it, render it, or change actual agent behavior, tools or permissions. "
        "Use version 1, name, default_view ('2d' or '3d'), and views. Put motion and agent_motion at the top level so both render styles share them. "
        "Each view can contain theme, layout and seats. The live render style does not select a layout or simulation. "
        "For 2d layout use cols/rows/tiles and furniture [{id, asset, col, row}]. For 3d use scene, optional camera {position,target}, "
        "and placements keyed by ID with asset, position and optional rotation (radians). Use asset IDs, not paths or URLs. "
        "Map idle, queued, working, reading, thinking, waiting, resting, dreaming or meeting to supported visual clips: "
        "type-at-desk, read-at-desk, read-at-shelf, think-at-desk, rest-at-desk, stay-seated, wait-at-front, slow-walk-to-front, stand-at-desk. "
        "Connected-floor clips also include read-in-library, break-in-lounge, sleep-in-quiet-room. "
        "Use agent_motion keyed by Office roster ID for individual overrides. Offline and stopped always freeze. "
        "If asked to make new artwork, check office_authoring_capabilities and use existing approved workspace tools to author assets, including Blender when available, "
        "and export a self-contained GLB for 3D or PNG for 2D under the Gateway workspace's office-assets directory. "
        "Add assets as an object mapping logical asset IDs to filenames without directories. Report the actual artifact path separately "
        "and do not claim a new asset or draft is wired into the live view until verified.",
        {
            "type": "object",
            "properties": {"id": {"type": "string"}, "preset": {"type": "object"}},
            "required": ["id", "preset"],
            "additionalProperties": False,
        },
        runtime._draft_office_preset,
    )
