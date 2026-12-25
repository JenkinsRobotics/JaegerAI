"""Jenkins Robotics Marketplace Adapter — CNC, 3D Fabrication & Field Robots."""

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

SUITE_ID = "jenkins-fabrication"
SLOT_NAME = "jenkins-fabrication"
SLOT_DESCRIPTION = "Connector adapter for the 7 Jenkins Robotics CNC, 3D/SLA fabrication, rover, and UR robot repositories."

REPO_SPECS: tuple[Any, ...] = (
    RepoSpec(
        name="JenkinsCNC",
        suite=SUITE_ID,
        description="Custom CNC router mechanical design, controller configs, and machining profiles.",
        remote_url="https://github.com/JenkinsRobotics/JenkinsCNC.git",
        capabilities=("cnc_machining", "hardware_design", "motion_profiles"),
        entrypoint_hints=("README.md",),
    ),
    RepoSpec(
        name="JenkinsCNCPostProcessor",
        suite=SUITE_ID,
        description="CAM post-processor generating validated G-code for Jenkins CNC machines.",
        remote_url="https://github.com/JenkinsRobotics/JenkinsCNCPostProcessor.git",
        capabilities=("cam_postprocessor", "gcode_generation", "cnc_tooling"),
        entrypoint_hints=("README.md",),
    ),
    RepoSpec(
        name="Duet2CNC",
        suite=SUITE_ID,
        description="Duet2 WiFi/Ethernet RepRapFirmware configuration and macros for CNC routing.",
        remote_url="https://github.com/JenkinsRobotics/Duet2CNC.git",
        capabilities=("duet2_firmware", "cnc_macros", "reprap_config"),
        entrypoint_hints=("firmware", "README.md"),
    ),
    RepoSpec(
        name="Jenkins3D",
        suite=SUITE_ID,
        description="Custom FDM 3D printer hardware designs, slicer profiles, and calibration assets.",
        remote_url="https://github.com/JenkinsRobotics/Jenkins3D.git",
        capabilities=("fdm_3d_printing", "printer_hardware", "slicer_profiles"),
        entrypoint_hints=("README.md",),
    ),
    RepoSpec(
        name="JenkinsSLA",
        suite=SUITE_ID,
        description="SLA resin 3D printing hardware, resin exposure settings, and post-cure workflows.",
        remote_url="https://github.com/JenkinsRobotics/JenkinsSLA.git",
        capabilities=("sla_3d_printing", "resin_workflows", "hardware_design"),
        entrypoint_hints=("README.md",),
    ),
    RepoSpec(
        name="Autonomous_Rover",
        suite=SUITE_ID,
        description="Outdoor autonomous rover navigation, perception, and chassis control stack.",
        remote_url="https://github.com/JenkinsRobotics/Autonomous_Rover.git",
        capabilities=("autonomous_navigation", "field_robotics", "rover_control"),
        entrypoint_hints=("README.md",),
    ),
    RepoSpec(
        name="TicTacToe_UR_Robot",
        suite=SUITE_ID,
        description="Universal Robots cobot vision-guided manipulation and Tic-Tac-Toe game stack.",
        remote_url="https://github.com/JenkinsRobotics/TicTacToe_UR_Robot.git",
        capabilities=("ur_cobot", "vision_manipulation", "industrial_robotics"),
        entrypoint_hints=("README.md",),
    ),
)

_STATE: dict[str, Any] = {"adapter": None, "config": {}}


def build_adapter(
    *,
    repos_root: Path | str | None = None,
    runner: Any = None,
) -> Any:
    """Create a fresh RepoAdapterBase bound to the fabrication suite catalog."""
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
    """Register the fabrication connector slot and inspection tools."""
    config = dict(getattr(ctx, "config", {}) or {})
    _STATE["config"] = config
    adapter = build_adapter(repos_root=config.get("repos_root"))
    _STATE["adapter"] = adapter

    ctx.register_tool(
        "jenkins_fabrication_status",
        _handle_status,
        description="Probe all 7 Jenkins fabrication sibling repositories and report install status and git metadata.",
        parameters={"type": "object", "properties": {}},
        read_only=True,
    )
    ctx.register_tool(
        "jenkins_fabrication_probe_repo",
        _handle_probe_repo,
        description="Inspect a specific fabrication repository for local install state, git branch/commit, and markers.",
        parameters={
            "type": "object",
            "properties": {"repo": {"type": "string", "description": "Repository name in jenkins-fabrication."}},
            "required": ["repo"],
        },
        read_only=True,
    )
    ctx.register_tool(
        "jenkins_fabrication_plan_install",
        _handle_plan_install,
        description="Generate a fail-closed, dry-run install plan for a missing fabrication repository.",
        parameters={
            "type": "object",
            "properties": {"repo": {"type": "string", "description": "Repository name in jenkins-fabrication."}},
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
