"""Jenkins Robotics Marketplace Adapter — JP01 Droid & Robotics Stack."""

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

SUITE_ID = "jp01-robotics"
SLOT_NAME = "jenkins-jp01-robotics"
SLOT_DESCRIPTION = "Connector adapter for the 10 JP01 robot, firmware, JROS, simulation, and driver repositories."

REPO_SPECS: tuple[Any, ...] = (
    RepoSpec(
        name="Jaeger-JP01",
        suite=SUITE_ID,
        description="JP01 physical companion droid CAD, BOM, assembly, and hardware platform repo.",
        remote_url="https://github.com/JenkinsRobotics/Jaeger-JP01.git",
        capabilities=("jp01_hardware", "mechanical_design", "droid_platform"),
        entrypoint_hints=("README.md",),
    ),
    RepoSpec(
        name="JP01_Firmware",
        suite=SUITE_ID,
        description="Embedded microcontroller firmware for JP01 actuators, sensors, and E-Stop safety.",
        remote_url="https://github.com/JenkinsRobotics/JP01_Firmware.git",
        capabilities=("embedded_firmware", "actuator_control", "estop_safety"),
        entrypoint_hints=("README.md",),
    ),
    RepoSpec(
        name="JROS",
        suite=SUITE_ID,
        description="Jaeger Robotics Operating System middleware, telemetry bus, and node runtime.",
        remote_url="https://github.com/JenkinsRobotics/JROS.git",
        capabilities=("robotics_middleware", "telemetry_bus", "python_cli"),
        entrypoint_hints=("pyproject.toml", "scripts", "README.md"),
    ),
    RepoSpec(
        name="JaegerArena",
        suite=SUITE_ID,
        description="Physics simulation arena and containerized benchmark environment for Jaeger droids.",
        remote_url="https://github.com/JenkinsRobotics/JaegerArena.git",
        capabilities=("physics_simulation", "robotics_benchmarks", "container_runtime"),
        entrypoint_hints=("pyproject.toml", "Dockerfile", "scripts", "README.md"),
    ),
    RepoSpec(
        name="JaegerAvatar",
        suite=SUITE_ID,
        description="Interactive 3D/web avatar renderer and expression engine for Jaeger.",
        remote_url="https://github.com/JenkinsRobotics/JaegerAvatar.git",
        capabilities=("avatar_rendering", "expression_engine", "web_ui"),
        entrypoint_hints=("package.json", "scripts", "README.md"),
    ),
    RepoSpec(
        name="JaegerMatrixAnimations",
        suite=SUITE_ID,
        description="LED matrix face animations, emotive frames, and hardware display patterns.",
        remote_url="https://github.com/JenkinsRobotics/JaegerMatrixAnimations.git",
        capabilities=("led_matrix", "face_animations", "emotive_display"),
        entrypoint_hints=("README.md",),
    ),
    RepoSpec(
        name="JaegerStudio",
        suite=SUITE_ID,
        description="Operator studio tools for calibrating, choreographing, and inspecting Jaeger robots.",
        remote_url="https://github.com/JenkinsRobotics/JaegerStudio.git",
        capabilities=("robot_studio", "calibration", "choreography"),
        entrypoint_hints=("README.md",),
    ),
    RepoSpec(
        name="Arduino-LD19",
        suite=SUITE_ID,
        description="Arduino driver library for the LD19 2D LiDAR distance scanner.",
        remote_url="https://github.com/JenkinsRobotics/Arduino-LD19.git",
        capabilities=("lidar_driver", "arduino_library", "range_sensing"),
        entrypoint_hints=("README.md",),
    ),
    RepoSpec(
        name="Arduino-STServo",
        suite=SUITE_ID,
        description="Arduino serial bus driver library for Feetech ST-series smart servos.",
        remote_url="https://github.com/JenkinsRobotics/Arduino-STServo.git",
        capabilities=("servo_driver", "arduino_library", "serial_bus"),
        entrypoint_hints=("README.md",),
    ),
    RepoSpec(
        name="SCServo_JR",
        suite=SUITE_ID,
        description="C/C++ CMake SDK for Jenkins Robotics smart serial bus servos.",
        remote_url="https://github.com/JenkinsRobotics/SCServo_JR.git",
        capabilities=("servo_sdk", "cpp_cmake", "serial_bus"),
        entrypoint_hints=("CMakeLists.txt", "Makefile", "README.md"),
    ),
)

_STATE: dict[str, Any] = {"adapter": None, "config": {}}


def build_adapter(
    *,
    repos_root: Path | str | None = None,
    runner: Any = None,
) -> Any:
    """Create a fresh RepoAdapterBase bound to the JP01 robotics catalog."""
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
    """Register the JP01 robotics connector slot and inspection tools."""
    config = dict(getattr(ctx, "config", {}) or {})
    _STATE["config"] = config
    adapter = build_adapter(repos_root=config.get("repos_root"))
    _STATE["adapter"] = adapter

    ctx.register_tool(
        "jp01_robotics_status",
        _handle_status,
        description="Probe all 10 JP01 robotics sibling repositories and report install status and git metadata.",
        parameters={"type": "object", "properties": {}},
        read_only=True,
    )
    ctx.register_tool(
        "jp01_robotics_probe_repo",
        _handle_probe_repo,
        description="Inspect a specific JP01 robotics repository for local install state, git branch/commit, and markers.",
        parameters={
            "type": "object",
            "properties": {"repo": {"type": "string", "description": "Repository name in jp01-robotics."}},
            "required": ["repo"],
        },
        read_only=True,
    )
    ctx.register_tool(
        "jp01_robotics_plan_install",
        _handle_plan_install,
        description="Generate a fail-closed, dry-run install plan for a missing JP01 robotics repository.",
        parameters={
            "type": "object",
            "properties": {"repo": {"type": "string", "description": "Repository name in jp01-robotics."}},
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
