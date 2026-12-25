"""Jenkins Robotics Marketplace Adapter — Studio, Web & Project Templates."""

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

SUITE_ID = "jenkins-studio-templates"
SLOT_NAME = "jenkins-studio-templates"
SLOT_DESCRIPTION = "Connector adapter for the 8 Jenkins Robotics studio, web, and project template repositories."

REPO_SPECS: tuple[Any, ...] = (
    RepoSpec(
        name="JenkinsRoboticsStudio",
        suite=SUITE_ID,
        description="Local Jenkins Robotics studio workspace and web application hub.",
        remote_url="",
        capabilities=("studio_web", "workspace_hub", "node_frontend"),
        entrypoint_hints=("package.json", "README.md"),
    ),
    RepoSpec(
        name="JaegerAI-Website",
        suite=SUITE_ID,
        description="Official product website for Jaeger AI (IGNITION creative direction).",
        remote_url="",
        capabilities=("product_website", "static_site", "node_frontend"),
        entrypoint_hints=("package.json", "index.html", "src", "scripts"),
    ),
    RepoSpec(
        name="JenkinsRobotics.github.io",
        suite=SUITE_ID,
        description="Public Jenkins Robotics GitHub Pages portal and project showcase.",
        remote_url="https://github.com/JenkinsRobotics/JenkinsRobotics.github.io.git",
        capabilities=("github_pages", "public_portal", "static_site"),
        entrypoint_hints=("index.html", "README.md"),
    ),
    RepoSpec(
        name="JaegerTemplate",
        suite=SUITE_ID,
        description="Canonical Jaeger repository template, conventions, and starter scaffolding.",
        remote_url="https://github.com/JenkinsRobotics/JaegerTemplate.git",
        capabilities=("repo_template", "engineering_conventions", "scaffolding"),
        entrypoint_hints=("README.md",),
    ),
    RepoSpec(
        name="template-design-project",
        suite=SUITE_ID,
        description="Standard template for industrial, visual, and creative design projects.",
        remote_url="https://github.com/JenkinsRobotics/template-design-project.git",
        capabilities=("design_template", "scaffolding", "project_docs"),
        entrypoint_hints=("README.md",),
    ),
    RepoSpec(
        name="template-engineering-complex",
        suite=SUITE_ID,
        description="Multi-discipline engineering project template for complex hardware/software systems.",
        remote_url="https://github.com/JenkinsRobotics/template-engineering-complex.git",
        capabilities=("engineering_template", "systems_engineering", "scaffolding"),
        entrypoint_hints=("README.md",),
    ),
    RepoSpec(
        name="template-engineering-simple",
        suite=SUITE_ID,
        description="Lightweight engineering project template for focused hardware or prototype builds.",
        remote_url="https://github.com/JenkinsRobotics/template-engineering-simple.git",
        capabilities=("engineering_template", "prototyping", "scaffolding"),
        entrypoint_hints=("README.md",),
    ),
    RepoSpec(
        name="template-software-application",
        suite=SUITE_ID,
        description="Python/application software project template with packaging and CI conventions.",
        remote_url="https://github.com/JenkinsRobotics/template-software-application.git",
        capabilities=("software_template", "python_packaging", "scaffolding"),
        entrypoint_hints=("pyproject.toml", "README.md"),
    ),
)

_STATE: dict[str, Any] = {"adapter": None, "config": {}}


def build_adapter(
    *,
    repos_root: Path | str | None = None,
    runner: Any = None,
) -> Any:
    """Create a fresh RepoAdapterBase bound to the studio & templates catalog."""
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
    """Register the studio & templates connector slot and inspection tools."""
    config = dict(getattr(ctx, "config", {}) or {})
    _STATE["config"] = config
    adapter = build_adapter(repos_root=config.get("repos_root"))
    _STATE["adapter"] = adapter

    ctx.register_tool(
        "jenkins_studio_templates_status",
        _handle_status,
        description="Probe all 8 studio, web, and template sibling repositories and report install status.",
        parameters={"type": "object", "properties": {}},
        read_only=True,
    )
    ctx.register_tool(
        "jenkins_studio_templates_probe_repo",
        _handle_probe_repo,
        description="Inspect a specific studio or template repository for local install state and markers.",
        parameters={
            "type": "object",
            "properties": {
                "repo": {"type": "string", "description": "Repository name in jenkins-studio-templates."}
            },
            "required": ["repo"],
        },
        read_only=True,
    )
    ctx.register_tool(
        "jenkins_studio_templates_plan_install",
        _handle_plan_install,
        description="Generate a fail-closed, dry-run install plan for a missing studio or template repository.",
        parameters={
            "type": "object",
            "properties": {
                "repo": {"type": "string", "description": "Repository name in jenkins-studio-templates."}
            },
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
