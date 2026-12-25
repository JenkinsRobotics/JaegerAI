"""Jenkins Robotics Marketplace Adapter — Aether Creative & CAD Suite."""

from __future__ import annotations

from collections.abc import Mapping
import importlib.util
from pathlib import Path
import sys
from typing import Any


def _load_adapter_base() -> Any:
    mod_name = "jaeger_jenkins_robotics_adapter_base"
    existing = sys.modules.get(mod_name)
    if existing is not None:
        return existing
    base_path = Path(__file__).resolve().parent.parent / "_adapter_base.py"
    spec = importlib.util.spec_from_file_location(mod_name, str(base_path))
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Unable to load adapter base from {base_path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[mod_name] = module
    spec.loader.exec_module(module)
    return module


_BASE = _load_adapter_base()
RepoAdapterBase = _BASE.RepoAdapterBase
RepoSpec = _BASE.RepoSpec

SUITE_ID = "aether-suite"
SLOT_NAME = "jenkins-aether-suite"
SLOT_DESCRIPTION = "Connector adapter for the 8 Jenkins Robotics Aether creative, CAD, and I/O repositories."

REPO_SPECS: tuple[Any, ...] = (
    RepoSpec(
        name="AetherStudio",
        suite=SUITE_ID,
        description="Unified Aether creative workstation, workspace host, and firmware bridge.",
        remote_url="https://github.com/JenkinsRobotics/AetherStudio.git",
        capabilities=("studio_host", "workspace_management", "python_cli", "firmware_bridge"),
        entrypoint_hints=("pyproject.toml", "firmware", "README.md"),
    ),
    RepoSpec(
        name="Aether-CAD",
        suite=SUITE_ID,
        description="Parametric 3D CAD modeling studio with Python backend and web frontend.",
        remote_url="https://github.com/JenkinsRobotics/Aether-CAD.git",
        capabilities=("parametric_cad", "3d_modeling", "web_ui", "python_api"),
        entrypoint_hints=("pyproject.toml", "package.json", "index.html", "src", "scripts"),
    ),
    RepoSpec(
        name="Aether-Animation",
        suite=SUITE_ID,
        description="Keyframe, rigging, and motion animation suite in the Aether ecosystem.",
        remote_url="https://github.com/JenkinsRobotics/Aether-Animation.git",
        capabilities=("animation", "timeline_editing", "motion_export"),
        entrypoint_hints=("README.md",),
    ),
    RepoSpec(
        name="Aether-Video",
        suite=SUITE_ID,
        description="Local video editing, compositing, and rendering pipeline for Aether.",
        remote_url="",
        capabilities=("video_editing", "compositing", "render_pipeline"),
        entrypoint_hints=("scripts", "README.md"),
    ),
    RepoSpec(
        name="Aether-Vector",
        suite=SUITE_ID,
        description="Vector illustration, SVG authoring, and precision path design tool.",
        remote_url="https://github.com/JenkinsRobotics/Aether-Vector.git",
        capabilities=("vector_graphics", "svg_editing", "illustration"),
        entrypoint_hints=("README.md",),
    ),
    RepoSpec(
        name="Aether-Sketch",
        suite=SUITE_ID,
        description="Freehand digital sketching and concept ideation application.",
        remote_url="https://github.com/JenkinsRobotics/Aether-Sketch.git",
        capabilities=("digital_sketching", "concept_art", "stylus_input"),
        entrypoint_hints=("README.md",),
    ),
    RepoSpec(
        name="Aether-Map",
        suite=SUITE_ID,
        description="Spatial mapping, cartography, and visual node-map authoring tool.",
        remote_url="https://github.com/JenkinsRobotics/Aether-Map.git",
        capabilities=("spatial_mapping", "node_graphs", "cartography"),
        entrypoint_hints=("README.md",),
    ),
    RepoSpec(
        name="Aether-IO",
        suite=SUITE_ID,
        description="Interchange formats, asset import/export, and cross-app I/O bus for Aether.",
        remote_url="https://github.com/JenkinsRobotics/Aether-IO.git",
        capabilities=("asset_io", "format_conversion", "interchange_bus"),
        entrypoint_hints=("README.md",),
    ),
)

_STATE: dict[str, Any] = {"adapter": None, "config": {}}


def build_adapter(
    *,
    repos_root: Path | str | None = None,
    runner: Any = None,
) -> Any:
    """Create a fresh RepoAdapterBase bound to the Aether suite catalog."""
    return RepoAdapterBase(SUITE_ID, REPO_SPECS, repos_root=repos_root, runner=runner)


def _get_adapter() -> Any:
    adapter = _STATE.get("adapter")
    if adapter is None:
        cfg_root = _STATE.get("config", {}).get("repos_root")
        adapter = build_adapter(repos_root=cfg_root)
        _STATE["adapter"] = adapter
    return adapter


def _handle_status(arguments: Mapping[str, Any] | None = None) -> dict[str, Any]:
    _ = arguments
    return _get_adapter().probe_all()


def _handle_probe_repo(arguments: Mapping[str, Any] | None = None) -> dict[str, Any]:
    repo = str((arguments or {}).get("repo") or "").strip()
    return _get_adapter().probe(repo)


def _handle_plan_install(arguments: Mapping[str, Any] | None = None) -> dict[str, Any]:
    repo = str((arguments or {}).get("repo") or "").strip()
    return _get_adapter().plan_install(repo)


def register(ctx: Any) -> None:
    """Register the Aether suite connector slot and inspection tools."""
    config = dict(getattr(ctx, "config", {}) or {})
    _STATE["config"] = config
    adapter = build_adapter(repos_root=config.get("repos_root"))
    _STATE["adapter"] = adapter

    ctx.register_tool(
        "aether_suite_status",
        _handle_status,
        description="Probe all 8 Aether suite sibling repositories and report install status and git metadata.",
        parameters={"type": "object", "properties": {}},
        read_only=True,
    )
    ctx.register_tool(
        "aether_suite_probe_repo",
        _handle_probe_repo,
        description="Inspect a specific Aether suite repository for local install state, git branch/commit, and markers.",
        parameters={
            "type": "object",
            "properties": {"repo": {"type": "string", "description": "Repository name in aether-suite."}},
            "required": ["repo"],
        },
        read_only=True,
    )
    ctx.register_tool(
        "aether_suite_plan_install",
        _handle_plan_install,
        description="Generate a fail-closed, dry-run install plan for a missing Aether suite repository.",
        parameters={
            "type": "object",
            "properties": {"repo": {"type": "string", "description": "Repository name in aether-suite."}},
            "required": ["repo"],
        },
        read_only=True,
    )
    if hasattr(ctx, "register_slot"):
        ctx.register_slot(
            "connector",
            SLOT_NAME,
            adapter,
            priority=50,
            description=SLOT_DESCRIPTION,
            capabilities=adapter.all_capabilities(),
        )


def teardown() -> None:
    """Reset in-memory adapter state on unload."""
    _STATE["adapter"] = None
    _STATE["config"] = {}
