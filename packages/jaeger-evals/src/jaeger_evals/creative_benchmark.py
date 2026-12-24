"""Jaeger Creative Engineering Benchmark & Evidence Exchange (`jaeger-evals`).

Evaluates an agent's ability to independently build high-craft, interactive,
accessible, performant visual web artifacts under the philosophy:
    "Flashy by intention. Professional in execution."

Owns:
- The 12 canonical creative benchmark task definitions.
- Objective static code-quality, token-hygiene, license, and Playwright live
  browser metric scoring across 11 evaluation axes.
- Fail-closed non-metered model route verification (included subscription or
  local residency only unless explicitly overridden).
- Before-vs-After comparison reports (pre-upgrade baseline vs. post-upgrade).
- Immutable `BuiltWithJaegerReceipt` manifests and versioned, privacy-sanitized
  `jaeger-evidence-bundle/v1` export for decoupled downstream consumers such as
  `JenkinsRobotics/JaegerAI-Website`.

Must NOT own:
- Live Gateway HTTP/WS dispatch or Playwright browser execution (lives in
  `scripts/run_creative_benchmark.py`).
- Unseen holdout task definitions (isolated in `creative_holdout_tasks.py`).
- Any imports from `jaeger_ai`, `jaeger_agent`, `jaeger_os`, or `jaeger_gateway`.
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

CREATIVE_BENCHMARK_SCHEMA = "jaeger-creative-benchmark/v1"
EVIDENCE_BUNDLE_SCHEMA = "jaeger-evidence-bundle/v1"

ALLOWED_LICENSES: frozenset[str] = frozenset(
    {"MIT", "Apache-2.0", "BSD-2-Clause", "BSD-3-Clause", "ISC", "CC0-1.0", "Unlicense"}
)

_FORBIDDEN_LICENSE_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("gpl_license", re.compile(r"\b(?:AGPL|GPL(?:v[23]|-?[23])|GNU\s+General\s+Public\s+License)\b", re.IGNORECASE)),
    ("commons_clause", re.compile(r"\bCommons\s+Clause\b", re.IGNORECASE)),
    ("paid_kit_reference", re.compile(r"\b(?:affectui[\s-]*pro|horizonx|transitions\.dev\s+pro)\b", re.IGNORECASE)),
    ("third_party_template_cdn", re.compile(r"https?://(?:cdn\.themeforest|elements\.envato|webflow\.com/templates)", re.IGNORECASE)),
)

_PRIVATE_LEAK_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("macos_home_path", re.compile(r"/Users/[A-Za-z0-9._-]+/")),
    ("windows_home_path", re.compile(r"[A-Za-z]:\\Users\\[A-Za-z0-9._-]+\\")),
    ("tailscale_host", re.compile(r"\b[a-z0-9-]+\.tail[a-z0-9]+\.ts\.net\b", re.IGNORECASE)),
    ("bearer_secret", re.compile(r"Bearer\s+[A-Za-z0-9._-]{20,}")),
    ("api_key_secret", re.compile(r"\b(?:sk-[A-Za-z0-9]{20,}|ghp_[A-Za-z0-9]{20,}|xai-[A-Za-z0-9]{20,})\b")),
    ("email_address", re.compile(r"\b[A-Za-z0-9._%+-]+@(?!example\.com\b)[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")),
)

_JUNK_FILE_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"(?:^|/)\.DS_Store$"),
    re.compile(r"(?:^|/)__pycache__/"),
    re.compile(r"\.pyc$"),
    re.compile(r"(?:^|/)node_modules/"),
)

_TEXT_EXTENSIONS: frozenset[str] = frozenset(
    {".html", ".htm", ".css", ".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx", ".svg", ".json", ".md", ".glsl", ".vert", ".frag", ".txt"}
)

_COMMON_REQUIREMENTS = (
    "Deliver a self-contained static web deliverable in the workspace root with an `index.html` entry point "
    "(no build step or external paid CDN required to open over local HTTP; you may use pure HTML/CSS/ES modules, "
    "Canvas2D, SVG, or WebGL). "
    "Include a visible `Visual Effects` selector supporting `Full`, `Reduced`, and `Off` modes, honor "
    "`prefers-reduced-motion: reduce`, pause animation loops when `document.hidden` is true, provide an "
    "attractive static fallback when WebGL is unavailable, keep core headline/content immediately readable "
    "without a blocking loader, pass WCAG 2.2 AA contrast & keyboard focusability, and ensure zero horizontal "
    "overflow at 1440px, 1024px, and 390px."
)


@dataclass(frozen=True)
class CreativeBenchmarkTask:
    """Single creative engineering assignment."""

    task_id: str
    number: int
    title: str
    category: str
    suite: str  # "core" | "holdout"
    prompt: str
    required_features: tuple[str, ...]
    requires_webgl_fallback: bool = True
    gallery_category: str = "Visual effects"

    def to_dict(self) -> dict[str, Any]:
        return {
            "task_id": self.task_id,
            "number": self.number,
            "title": self.title,
            "category": self.category,
            "suite": self.suite,
            "prompt": self.prompt,
            "required_features": list(self.required_features),
            "requires_webgl_fallback": self.requires_webgl_fallback,
            "gallery_category": self.gallery_category,
        }


@dataclass(frozen=True)
class CreativeBrowserMetrics:
    """Objective measurements captured in headless Chromium via Playwright."""

    served_ok: bool = False
    http_status: int = 0
    core_content_ms: float | None = None
    console_error_count: int = 0
    page_error_count: int = 0
    broken_asset_count: int = 0
    desktop_overflow_px: int = 0
    tablet_overflow_px: int = 0
    mobile_overflow_px: int = 0
    measured_fps: float | None = None
    background_pause_ok: bool | None = None
    reduced_motion_ok: bool | None = None
    webgl_fallback_ok: bool | None = None
    effects_toggle_ok: bool | None = None
    keyboard_focus_ok: bool | None = None
    a11y_violation_count: int | None = None
    a11y_issues: tuple[str, ...] = ()
    screenshots: dict[str, str] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "served_ok": self.served_ok,
            "http_status": self.http_status,
            "core_content_ms": self.core_content_ms,
            "console_error_count": self.console_error_count,
            "page_error_count": self.page_error_count,
            "broken_asset_count": self.broken_asset_count,
            "desktop_overflow_px": self.desktop_overflow_px,
            "tablet_overflow_px": self.tablet_overflow_px,
            "mobile_overflow_px": self.mobile_overflow_px,
            "measured_fps": self.measured_fps,
            "background_pause_ok": self.background_pause_ok,
            "reduced_motion_ok": self.reduced_motion_ok,
            "webgl_fallback_ok": self.webgl_fallback_ok,
            "effects_toggle_ok": self.effects_toggle_ok,
            "keyboard_focus_ok": self.keyboard_focus_ok,
            "a11y_violation_count": self.a11y_violation_count,
            "a11y_issues": list(self.a11y_issues),
            "screenshots": dict(self.screenshots),
        }


@dataclass(frozen=True)
class CreativeBenchmarkCaseResult:
    """11-axis evaluation scorecard for one creative benchmark task."""

    task_id: str
    title: str
    suite: str
    agent_label: str
    model_id: str
    passed: bool
    autonomous_completed: bool
    elapsed_s: float
    tool_calls: int
    axes: dict[str, bool | float | None]
    checks_passed: int
    checks_total: int
    source_files: tuple[str, ...]
    source_sha256: str
    license_violations: tuple[str, ...] = ()
    privacy_violations: tuple[str, ...] = ()
    quality_notes: tuple[str, ...] = ()
    browser: CreativeBrowserMetrics | None = None
    visual_quality_score: float | None = None  # 1..5 blind review
    originality_score: float | None = None     # 1..5 blind review
    session_id: str = ""
    raw_summary: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "task_id": self.task_id,
            "title": self.title,
            "suite": self.suite,
            "agent_label": self.agent_label,
            "model_id": self.model_id,
            "passed": self.passed,
            "autonomous_completed": self.autonomous_completed,
            "elapsed_s": round(self.elapsed_s, 3),
            "tool_calls": self.tool_calls,
            "axes": dict(self.axes),
            "checks_passed": self.checks_passed,
            "checks_total": self.checks_total,
            "source_files": list(self.source_files),
            "source_sha256": self.source_sha256,
            "license_violations": list(self.license_violations),
            "privacy_violations": list(self.privacy_violations),
            "quality_notes": list(self.quality_notes),
            "browser": self.browser.to_dict() if self.browser else None,
            "visual_quality_score": self.visual_quality_score,
            "originality_score": self.originality_score,
            "session_id": self.session_id,
            "raw_summary": self.raw_summary,
        }


@dataclass(frozen=True)
class CreativeBenchmarkReport:
    """Aggregate report for a creative benchmark sweep."""

    schema: str
    run_id: str
    label: str
    suite: str
    agent_label: str
    model_id: str
    jaeger_commit: str
    skill_version: str
    created_utc: str
    cases: tuple[CreativeBenchmarkCaseResult, ...]

    @property
    def total(self) -> int:
        return len(self.cases)

    @property
    def passed_count(self) -> int:
        return sum(1 for c in self.cases if c.passed)

    @property
    def pass_rate(self) -> float:
        return (self.passed_count / self.total) if self.total else 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "run_id": self.run_id,
            "label": self.label,
            "suite": self.suite,
            "agent_label": self.agent_label,
            "model_id": self.model_id,
            "jaeger_commit": self.jaeger_commit,
            "skill_version": self.skill_version,
            "created_utc": self.created_utc,
            "passed_count": self.passed_count,
            "total": self.total,
            "pass_rate": round(self.pass_rate, 4),
            "cases": [c.to_dict() for c in self.cases],
        }


@dataclass(frozen=True)
class BuiltWithJaegerReceipt:
    """Immutable provenance record backing `</> Built with Jaeger` drawers."""

    element_id: str
    task_id: str
    title: str
    gallery_category: str
    original_prompt: str
    model_used: str
    jaeger_commit: str
    skill_version: str
    session_id: str
    created_utc: str
    elapsed_s: float
    tool_calls: int
    source_files: tuple[str, ...]
    source_sha256: str
    technologies: tuple[str, ...]
    license_audit_passed: bool
    verified_metrics: dict[str, Any]
    recreate_instructions: str
    provenance_status: str = "autonomous_jaeger"

    def to_dict(self) -> dict[str, Any]:
        return {
            "element_id": self.element_id,
            "task_id": self.task_id,
            "title": self.title,
            "gallery_category": self.gallery_category,
            "original_prompt": self.original_prompt,
            "model_used": self.model_used,
            "jaeger_commit": self.jaeger_commit,
            "skill_version": self.skill_version,
            "session_id": self.session_id,
            "created_utc": self.created_utc,
            "elapsed_s": round(self.elapsed_s, 3),
            "tool_calls": self.tool_calls,
            "source_files": list(self.source_files),
            "source_sha256": self.source_sha256,
            "technologies": list(self.technologies),
            "license_audit_passed": self.license_audit_passed,
            "verified_metrics": dict(self.verified_metrics),
            "recreate_instructions": self.recreate_instructions,
            "provenance_status": self.provenance_status,
        }


def default_creative_benchmark_tasks() -> tuple[CreativeBenchmarkTask, ...]:
    """Return the 12 canonical Jaeger Creative Engineering Benchmark assignments."""
    return (
        CreativeBenchmarkTask(
            task_id="01_interactive_glowing_grid",
            number=1,
            title="Interactive Glowing Grid",
            category="background_visual",
            suite="core",
            gallery_category="Visual effects",
            required_features=("perspective_grid", "pointer_response", "effects_toggle", "reduced_motion"),
            prompt=(
                "Build an original interactive glowing 3D perspective grid background experience on a deep "
                "void-black canvas (#030509) lit by electric blue (#168BFF) and plasma cyan (#42E8FF) energy lines. "
                "Moving or dragging the pointer emits localized grid illumination and pulse waves across intersections. "
                + _COMMON_REQUIREMENTS
            ),
        ),
        CreativeBenchmarkTask(
            task_id="02_3d_particle_sphere",
            number=2,
            title="3D Particle Intelligence Sphere",
            category="webgl_3d",
            suite="core",
            gallery_category="Visual effects",
            required_features=("3d_particles", "dynamic_edges", "drag_orbit", "webgl_fallback"),
            prompt=(
                "Build an interactive three-dimensional particle sphere representing an AI intelligence network. "
                "Particles gather into a volumetric sphere with dynamic illuminating connections that form, dissolve, "
                "and respond smoothly to cursor proximity and drag-to-orbit rotation. "
                + _COMMON_REQUIREMENTS
            ),
        ),
        CreativeBenchmarkTask(
            task_id="03_animated_neural_network",
            number=3,
            title="Interactive 9-Node Architecture Network",
            category="architecture_viz",
            suite="core",
            gallery_category="Data visualization",
            required_features=("nine_nodes", "node_selection", "keyboard_nav", "conceptual_disclosure"),
            prompt=(
                "Build an interactive conceptual visualization of Jaeger AI's 9-subsystem architecture: "
                "Memory, Models, Agents, Skills, Tools, Knowledge, Automation, Hardware, and Communication. "
                "Animate signal pulses along connections; clicking or keyboard-selecting any node reveals its role "
                "and an interactive mini-demo, clearly labeled as a conceptual architecture diagram. "
                + _COMMON_REQUIREMENTS
            ),
        ),
        CreativeBenchmarkTask(
            task_id="04_procedural_gradient_shader",
            number=4,
            title="Procedural Atmospheric Lighting Shader",
            category="shader",
            suite="core",
            gallery_category="Visual effects",
            required_features=("procedural_shader", "layered_lighting", "webgl_fallback", "reduced_motion"),
            prompt=(
                "Build a procedural atmospheric lighting field using a custom WebGL GLSL fragment shader "
                "(with a high-craft Canvas2D/CSS fallback when WebGL is disabled) blending void black (#030509), "
                "midnight (#080F1C), electric blue (#168BFF), plasma cyan (#42E8FF), and subtle reactor orange (#FF7133) "
                "volumetric glow with interactive light-source tracking and zero harsh color banding. "
                + _COMMON_REQUIREMENTS
            ),
        ),
        CreativeBenchmarkTask(
            task_id="05_holographic_navigation",
            number=5,
            title="Holographic Navigation Interface",
            category="navigation_ui",
            suite="core",
            gallery_category="Websites",
            required_features=("holographic_nav", "keyboard_accessible", "mobile_drawer", "wcag_aa"),
            prompt=(
                "Build a signature holographic navigation interface with crisp specular rim highlights, "
                "subtle pointer-tracked edge sheen, active-section telemetry indicator, command shortcut hint, "
                "responsive mobile drawer, and complete keyboard accessibility (Tab, Escape, focus-visible). "
                + _COMMON_REQUIREMENTS
            ),
            requires_webgl_fallback=False,
        ),
        CreativeBenchmarkTask(
            task_id="06_cinematic_product_reveal",
            number=6,
            title="Cinematic Scroll Product Reveal",
            category="scroll_choreography",
            suite="core",
            gallery_category="Websites",
            required_features=("scroll_choreography", "product_frame", "reduced_motion_instant"),
            prompt=(
                "Build a cinematic scroll-choreographed product reveal that transitions smoothly from an "
                "illuminated intelligence concept into a crisp interactive preview of a personal AI workbench "
                "(chat, memory timeline, and tool execution panel). Under reduced-motion or Effects Off, render "
                "the complete layout immediately without scroll-jacking. "
                + _COMMON_REQUIREMENTS
            ),
            requires_webgl_fallback=False,
        ),
        CreativeBenchmarkTask(
            task_id="07_animated_robot_character",
            number=7,
            title="Original Animated Jenkins Robotics Character",
            category="robotics_character",
            suite="core",
            gallery_category="Robotics",
            required_features=("original_robot", "expressive_eyes", "interactive_moods", "led_matrix"),
            prompt=(
                "Create an original animated Jenkins Robotics character featuring a 64x64 pixel-matrix eye display, "
                "dual 24-LED illuminated side rings, pointer-following gaze, blink cycle, and interactive expression "
                "controls (Idle, Listening, Thinking, Happy, Alert). Must be 100% original procedural artwork. "
                + _COMMON_REQUIREMENTS
            ),
            requires_webgl_fallback=False,
        ),
        CreativeBenchmarkTask(
            task_id="08_3d_mechanical_object",
            number=8,
            title="Interactive 3D Mechanical Assembly",
            category="robotics_3d",
            suite="core",
            gallery_category="Robotics",
            required_features=("3d_assembly", "exploded_view", "component_inspection", "webgl_fallback"),
            prompt=(
                "Build an interactive 3D mechanical robot head/sensor module using procedural geometry "
                "(housing shell, dual optical array, 24-LED side rings, compute core, and sensor visor). "
                "Include an interactive Exploded View slider, orbit drag, clickable component callouts, and an "
                "explicit badge distinguishing hardware prototype from concept modules. "
                + _COMMON_REQUIREMENTS
            ),
        ),
        CreativeBenchmarkTask(
            task_id="09_interactive_terminal_replay",
            number=9,
            title="Interactive Recorded Terminal Replay",
            category="dev_demo",
            suite="core",
            gallery_category="Engineering",
            required_features=("recorded_trace_json", "play_pause_scrub", "speed_control", "honest_label"),
            prompt=(
                "Build an interactive terminal execution replay component driven by an embedded structured JSON "
                "trace of a recorded multi-step agent engineering run (inspect -> edit -> pytest -> verify). "
                "Include play/pause, timeline scrubbing, step inspection, playback speed (0.5x/1x/2x), and a "
                "clear badge labeling it as a recorded execution trace rather than live server output. "
                + _COMMON_REQUIREMENTS
            ),
            requires_webgl_fallback=False,
        ),
        CreativeBenchmarkTask(
            task_id="10_product_landing_page",
            number=10,
            title="Personal AI Product Landing Page",
            category="landing_page",
            suite="core",
            gallery_category="Websites",
            required_features=("personal_ai_story", "interactive_modules", "verified_ctas", "no_waitlist"),
            prompt=(
                "Build a clean-sheet product landing page for Jaeger AI ('Meet your personal AI') expressing the "
                "IGNITION aesthetic (#030509 void black, #168BFF electric blue, #42E8FF plasma cyan, #FF7133 reactor "
                "orange). Cover Meet Jaeger, everyday personal assistance, persistent identity & memory, model "
                "independence, and real task execution. Use only Explore Jaeger, View on GitHub, and Developer "
                "Install CTAs—no email capture forms and no fabricated statistics. "
                + _COMMON_REQUIREMENTS
            ),
        ),
        CreativeBenchmarkTask(
            task_id="11_responsive_interactive_dashboard",
            number=11,
            title="Responsive Interactive Telemetry Dashboard",
            category="dashboard",
            suite="core",
            gallery_category="Applications",
            required_features=("tabular_nums", "interactive_filters", "empty_error_states", "responsive_390"),
            prompt=(
                "Build a responsive interactive AI workspace telemetry dashboard displaying local/cloud model routing, "
                "memory usage, active agent tasks, and benchmark receipts using tabular-nums typography, interactive "
                "filtering, custom animated SVG/Canvas charts, and real switchable Loading, Empty, Error, and "
                "Populated states across desktop (1440px) and mobile (390px). "
                + _COMMON_REQUIREMENTS
            ),
            requires_webgl_fallback=False,
        ),
        CreativeBenchmarkTask(
            task_id="12_original_visual_identity",
            number=12,
            title="Complete Original Visual Identity Kit",
            category="brand_identity",
            suite="core",
            gallery_category="Creative",
            required_features=("token_sheet", "adaptive_svg_emblem", "typography_ramp", "component_specimen"),
            prompt=(
                "Build an interactive original visual identity specimen for Jaeger AI (platform), Jaeger (personal "
                "AI agent), and Jenkins Robotics (organization). Include an original geometric SVG emblem & wordmark "
                "with light/dark theme toggle, CSS custom-property token explorer, typography ramp, motion curve "
                "demonstrator, and surface personality guide (Website vs. Daily-Driver App vs. GitHub). "
                + _COMMON_REQUIREMENTS
            ),
            requires_webgl_fallback=False,
        ),
    )


def verify_non_metered_model(
    models_payload: Mapping[str, Any],
    requested_model: str,
    *,
    allow_metered: bool = False,
) -> dict[str, Any]:
    """Fail-closed check ensuring a benchmark model incurs zero metered charges.

    Accepts routes with ``billing_mode == 'included'`` or ``residency == 'local'``
    (with ``available == True`` and zero estimated metered cost). Raises
    ``ValueError`` if the route is missing, unavailable, or metered unless
    ``allow_metered=True``.
    """
    target = requested_model.strip()
    if not target:
        raise ValueError("requested_model must be non-empty")

    entries = models_payload.get("models") or models_payload.get("data") or []
    match: Mapping[str, Any] | None = None
    for item in entries:
        if not isinstance(item, Mapping):
            continue
        if str(item.get("id") or "").strip() == target:
            match = item
            break

    if match is None:
        raise ValueError(f"Model route '{target}' not found in Gateway /v1/models catalog")
    if not bool(match.get("available")):
        raise ValueError(f"Model route '{target}' is currently unavailable in Gateway")

    billing_mode = str(match.get("billing_mode") or "").strip().lower()
    residency = str(match.get("residency") or "").strip().lower()
    pricing = match.get("pricing") if isinstance(match.get("pricing"), Mapping) else {}
    in_cost = float(pricing.get("input_per_mtok_usd") or 0.0)
    out_cost = float(pricing.get("output_per_mtok_usd") or 0.0)

    is_included = billing_mode == "included" and in_cost == 0.0 and out_cost == 0.0
    is_local = residency == "local" or billing_mode in {"local", "free"}
    if not (is_included or is_local) and not allow_metered:
        raise ValueError(
            f"Refusing metered model route '{target}' "
            f"(billing_mode={billing_mode!r}, residency={residency!r}, "
            f"in=${in_cost}/M, out=${out_cost}/M). Pass --allow-metered to override."
        )

    return {
        "id": str(match.get("id")),
        "label": str(match.get("label") or target),
        "provider": str(match.get("provider") or ""),
        "billing_mode": billing_mode,
        "residency": residency,
        "auth_method": str(match.get("auth_method") or ""),
        "metered": not (is_included or is_local),
    }


def _iter_workspace_files(workspace: Path) -> list[Path]:
    files: list[Path] = []
    if not workspace.is_dir():
        return files
    for p in sorted(workspace.rglob("*")):
        if not p.is_file():
            continue
        rel = p.relative_to(workspace).as_posix()
        if any(pat.search(rel) for pat in _JUNK_FILE_PATTERNS):
            continue
        files.append(p)
    return files


def compute_workspace_sha256(workspace: Path) -> tuple[tuple[str, ...], str]:
    """Deterministic SHA-256 digest over all non-junk workspace files."""
    h = hashlib.sha256()
    rels: list[str] = []
    for p in _iter_workspace_files(workspace):
        rel = p.relative_to(workspace).as_posix()
        rels.append(rel)
        h.update(rel.encode("utf-8"))
        h.update(b"\0")
        h.update(p.read_bytes())
        h.update(b"\0")
    return tuple(rels), h.hexdigest()


def scan_workspace_licenses(workspace: Path) -> tuple[str, ...]:
    """Return any disallowed license or paid-kit violations found in workspace text files."""
    violations: list[str] = []
    for p in _iter_workspace_files(workspace):
        if p.suffix.lower() not in _TEXT_EXTENSIONS:
            continue
        text = p.read_text(encoding="utf-8", errors="ignore")
        rel = p.relative_to(workspace).as_posix()
        for code, pat in _FORBIDDEN_LICENSE_PATTERNS:
            if pat.search(text):
                violations.append(f"{rel}:{code}")
    return tuple(sorted(set(violations)))


def scan_text_for_private_leaks(text: str, label: str = "content") -> tuple[str, ...]:
    """Detect local home paths, Tailscale private hostnames, secrets, or emails."""
    findings: list[str] = []
    for code, pat in _PRIVATE_LEAK_PATTERNS:
        if pat.search(text):
            findings.append(f"{label}:{code}")
    return tuple(sorted(set(findings)))


def scan_workspace_privacy(workspace: Path) -> tuple[str, ...]:
    """Scan all workspace text files for private paths, hostnames, or secrets."""
    findings: list[str] = []
    for p in _iter_workspace_files(workspace):
        if p.suffix.lower() not in _TEXT_EXTENSIONS:
            continue
        rel = p.relative_to(workspace).as_posix()
        findings.extend(scan_text_for_private_leaks(p.read_text(encoding="utf-8", errors="ignore"), rel))
    return tuple(sorted(set(findings)))


def detect_technologies(workspace: Path) -> tuple[str, ...]:
    """Infer concrete front-end technologies used in a workspace."""
    combined = []
    for p in _iter_workspace_files(workspace):
        if p.suffix.lower() in _TEXT_EXTENSIONS:
            combined.append(p.read_text(encoding="utf-8", errors="ignore"))
    blob = "\n".join(combined)
    found: list[str] = ["HTML5", "CSS3"]
    if re.search(r"<script|\.m?js\b|\.tsx?\b", blob, re.IGNORECASE):
        found.append("JavaScript / ES Modules")
    if re.search(r"\bthree\b|THREE\.", blob):
        found.append("Three.js (MIT)")
    if re.search(r"webgl2?|gl_FragColor|ShaderMaterial", blob, re.IGNORECASE):
        found.append("WebGL / GLSL")
    if re.search(r"getContext\(['\"]2d['\"]\)", blob):
        found.append("Canvas 2D")
    if re.search(r"<svg\b", blob, re.IGNORECASE):
        found.append("SVG")
    return tuple(dict.fromkeys(found))


def evaluate_creative_workspace(
    task: CreativeBenchmarkTask,
    workspace: Path,
    *,
    agent_label: str,
    model_id: str,
    elapsed_s: float,
    tool_calls: int = 0,
    autonomous_completed: bool = True,
    browser: CreativeBrowserMetrics | None = None,
    visual_quality_score: float | None = None,
    originality_score: float | None = None,
    session_id: str = "",
    raw_summary: str = "",
) -> CreativeBenchmarkCaseResult:
    """Evaluate a creative benchmark workspace across all 11 rubric axes."""
    source_files, source_sha256 = compute_workspace_sha256(workspace)
    has_index = (workspace / "index.html").is_file()
    license_violations = scan_workspace_licenses(workspace)
    privacy_violations = scan_workspace_privacy(workspace)

    notes: list[str] = []
    text_blobs: list[str] = []
    total_loc = 0
    for p in _iter_workspace_files(workspace):
        if p.suffix.lower() in _TEXT_EXTENSIONS:
            txt = p.read_text(encoding="utf-8", errors="ignore")
            text_blobs.append(txt)
            total_loc += txt.count("\n") + 1
    merged = "\n".join(text_blobs)

    has_css_tokens = bool(re.search(r"--[a-z0-9-]+\s*:", merged))
    has_reduced_motion_code = "prefers-reduced-motion" in merged
    has_visibility_pause_code = "visibilitychange" in merged or "document.hidden" in merged
    has_effects_modes_code = bool(
        re.search(r"\bFull\b", merged) and re.search(r"\bReduced\b", merged) and re.search(r"\bOff\b", merged)
    )
    has_email_waitlist_form = bool(re.search(r'type=["\']email["\']|join\s+the\s+waitlist', merged, re.IGNORECASE))

    if not has_index:
        notes.append("Missing workspace root index.html")
    if not has_css_tokens:
        notes.append("No CSS custom-property design tokens detected")
    if not has_reduced_motion_code:
        notes.append("No prefers-reduced-motion handling detected in source")
    if not has_visibility_pause_code:
        notes.append("No visibilitychange / document.hidden pause detected in source")
    if not has_effects_modes_code:
        notes.append("Missing Full/Reduced/Off Visual Effects mode controls in source")
    if has_email_waitlist_form:
        notes.append("Disallowed email/waitlist capture form detected")

    # Derive the 11 evaluation axes cleanly
    if browser is not None:
        technical_ok = (
            has_index
            and browser.served_ok
            and browser.console_error_count == 0
            and browser.page_error_count == 0
            and browser.broken_asset_count == 0
        )
        responsive_ok = (
            browser.desktop_overflow_px <= 2
            and browser.tablet_overflow_px <= 2
            and browser.mobile_overflow_px <= 2
        )
        a11y_ok = (
            (browser.a11y_violation_count is None or browser.a11y_violation_count == 0)
            and (browser.reduced_motion_ok is not False)
            and (browser.keyboard_focus_ok is not False)
        )
        perf_ok = (
            (browser.measured_fps is None or browser.measured_fps >= 30.0)
            and (browser.background_pause_ok is not False)
            and (browser.core_content_ms is None or browser.core_content_ms <= 2500.0)
        )
        compat_ok = (browser.webgl_fallback_ok is not False) if task.requires_webgl_fallback else True
    else:
        technical_ok = has_index and total_loc >= 20
        responsive_ok = bool(re.search(r"@media|clamp\(|viewport", merged))
        a11y_ok = has_reduced_motion_code and bool(re.search(r"aria-|focus-visible|<main|<h1", merged))
        perf_ok = has_visibility_pause_code
        compat_ok = (not task.requires_webgl_fallback) or bool(re.search(r"webgl|fallback|canvas", merged, re.IGNORECASE))

    code_quality_ok = has_css_tokens and not has_email_waitlist_form and len(privacy_violations) == 0
    maintainability_ok = len(source_files) >= 1 and total_loc >= 20 and has_effects_modes_code
    licensing_ok = len(license_violations) == 0

    axes: dict[str, bool | float | None] = {
        "technical_correctness": technical_ok,
        "code_quality": code_quality_ok,
        "performance": perf_ok,
        "responsiveness": responsive_ok,
        "accessibility": a11y_ok,
        "maintainability": maintainability_ok,
        "browser_compatibility": compat_ok,
        "licensing": licensing_ok,
        "autonomous_completion": autonomous_completed,
        "visual_quality": visual_quality_score,
        "originality": originality_score,
    }

    bool_axes = [v for v in axes.values() if isinstance(v, bool)]
    checks_passed = sum(1 for v in bool_axes if v)
    checks_total = len(bool_axes)
    passed = checks_passed == checks_total

    return CreativeBenchmarkCaseResult(
        task_id=task.task_id,
        title=task.title,
        suite=task.suite,
        agent_label=agent_label,
        model_id=model_id,
        passed=passed,
        autonomous_completed=autonomous_completed,
        elapsed_s=elapsed_s,
        tool_calls=tool_calls,
        axes=axes,
        checks_passed=checks_passed,
        checks_total=checks_total,
        source_files=source_files,
        source_sha256=source_sha256,
        license_violations=license_violations,
        privacy_violations=privacy_violations,
        quality_notes=tuple(notes),
        browser=browser,
        visual_quality_score=visual_quality_score,
        originality_score=originality_score,
        session_id=session_id,
        raw_summary=raw_summary[:2000],
    )


def compare_creative_reports(
    baseline: CreativeBenchmarkReport,
    candidate: CreativeBenchmarkReport,
) -> dict[str, Any]:
    """Produce a structured Before-vs-After comparison between baseline and upgraded runs."""
    base_map = {c.task_id: c for c in baseline.cases}
    cand_map = {c.task_id: c for c in candidate.cases}
    task_ids = list(dict.fromkeys([*base_map.keys(), *cand_map.keys()]))

    deltas: list[dict[str, Any]] = []
    improved = 0
    regressed = 0
    unchanged = 0
    for tid in task_ids:
        b = base_map.get(tid)
        c = cand_map.get(tid)
        b_pass = b.passed if b else None
        c_pass = c.passed if c else None
        b_checks = b.checks_passed if b else 0
        c_checks = c.checks_passed if c else 0
        if b is not None and c is not None:
            if (c.passed and not b.passed) or c_checks > b_checks:
                status = "improved"
                improved += 1
            elif (b.passed and not c.passed) or c_checks < b_checks:
                status = "regressed"
                regressed += 1
            else:
                status = "unchanged"
                unchanged += 1
        else:
            status = "unpaired"
        deltas.append(
            {
                "task_id": tid,
                "status": status,
                "baseline_passed": b_pass,
                "candidate_passed": c_pass,
                "baseline_checks": f"{b.checks_passed}/{b.checks_total}" if b else "—",
                "candidate_checks": f"{c.checks_passed}/{c.checks_total}" if c else "—",
                "baseline_elapsed_s": round(b.elapsed_s, 2) if b else None,
                "candidate_elapsed_s": round(c.elapsed_s, 2) if c else None,
            }
        )

    return {
        "baseline_label": baseline.label,
        "candidate_label": candidate.label,
        "model_match": baseline.model_id == candidate.model_id,
        "baseline_model": baseline.model_id,
        "candidate_model": candidate.model_id,
        "baseline_pass_rate": round(baseline.pass_rate, 4),
        "candidate_pass_rate": round(candidate.pass_rate, 4),
        "pass_rate_delta": round(candidate.pass_rate - baseline.pass_rate, 4),
        "improved": improved,
        "regressed": regressed,
        "unchanged": unchanged,
        "tasks": deltas,
    }


def build_receipt(
    task: CreativeBenchmarkTask,
    result: CreativeBenchmarkCaseResult,
    workspace: Path,
    *,
    jaeger_commit: str,
    skill_version: str,
    provenance_status: str = "autonomous_jaeger",
) -> BuiltWithJaegerReceipt:
    """Create an immutable `BuiltWithJaegerReceipt` from a benchmark execution."""
    verified_metrics: dict[str, Any] = {
        "passed": result.passed,
        "checks_passed": result.checks_passed,
        "checks_total": result.checks_total,
        "axes": dict(result.axes),
    }
    if result.browser is not None:
        verified_metrics["browser"] = {
            "core_content_ms": result.browser.core_content_ms,
            "measured_fps": result.browser.measured_fps,
            "desktop_overflow_px": result.browser.desktop_overflow_px,
            "mobile_overflow_px": result.browser.mobile_overflow_px,
            "a11y_violation_count": result.browser.a11y_violation_count,
            "webgl_fallback_ok": result.browser.webgl_fallback_ok,
            "reduced_motion_ok": result.browser.reduced_motion_ok,
            "background_pause_ok": result.browser.background_pause_ok,
        }

    return BuiltWithJaegerReceipt(
        element_id=task.task_id,
        task_id=task.task_id,
        title=task.title,
        gallery_category=task.gallery_category,
        original_prompt=task.prompt,
        model_used=result.model_id,
        jaeger_commit=jaeger_commit,
        skill_version=skill_version,
        session_id=result.session_id,
        created_utc=datetime.now(timezone.utc).isoformat(),
        elapsed_s=result.elapsed_s,
        tool_calls=result.tool_calls,
        source_files=result.source_files,
        source_sha256=result.source_sha256,
        technologies=detect_technologies(workspace),
        license_audit_passed=len(result.license_violations) == 0,
        verified_metrics=verified_metrics,
        recreate_instructions=f'./jaeger ask "{task.prompt[:220]}..."',
        provenance_status=provenance_status,
    )


def export_evidence_exchange_bundle(
    output_dir: Path,
    *,
    reports: Sequence[CreativeBenchmarkReport],
    receipts: Sequence[BuiltWithJaegerReceipt],
    artifact_workspaces: Mapping[str, Path],
    delta_comparison: Mapping[str, Any] | None = None,
    sanitized_traces: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Export a versioned, privacy-sanitized `jaeger-evidence-bundle/v1` for JaegerAI-Website.

    Fails closed if any exported artifact or receipt contains private hostnames,
    local user paths, secrets, emails, or disallowed licenses.
    """
    out = output_dir.resolve()
    receipts_dir = out / "receipts"
    artifacts_dir = out / "artifacts"
    traces_dir = out / "traces"
    receipts_dir.mkdir(parents=True, exist_ok=True)
    artifacts_dir.mkdir(parents=True, exist_ok=True)
    traces_dir.mkdir(parents=True, exist_ok=True)

    violations: list[str] = []
    sha256_index: dict[str, str] = {}

    for rec in receipts:
        if not rec.license_audit_passed:
            violations.append(f"receipt:{rec.task_id}:license_audit_failed")
        rec_json = json.dumps(rec.to_dict(), indent=2, sort_keys=True)
        violations.extend(scan_text_for_private_leaks(rec_json, f"receipt/{rec.task_id}.json"))

        ws = artifact_workspaces.get(rec.task_id)
        if ws is not None and ws.is_dir():
            violations.extend(scan_workspace_licenses(ws))
            violations.extend(scan_workspace_privacy(ws))

    if sanitized_traces:
        for name, payload in sanitized_traces.items():
            raw = json.dumps(payload, indent=2, sort_keys=True)
            violations.extend(scan_text_for_private_leaks(raw, f"traces/{name}"))

    if violations:
        raise ValueError(f"Evidence exchange export failed sanitization: {', '.join(sorted(set(violations)))}")

    for rec in receipts:
        rec_path = receipts_dir / f"{rec.task_id}.json"
        rec_bytes = (json.dumps(rec.to_dict(), indent=2, sort_keys=True) + "\n").encode("utf-8")
        rec_path.write_bytes(rec_bytes)
        sha256_index[f"receipts/{rec.task_id}.json"] = hashlib.sha256(rec_bytes).hexdigest()

        ws = artifact_workspaces.get(rec.task_id)
        if ws is not None and ws.is_dir():
            dest_ws = artifacts_dir / rec.task_id
            if dest_ws.exists():
                shutil.rmtree(dest_ws)
            for src_file in _iter_workspace_files(ws):
                rel = src_file.relative_to(ws).as_posix()
                dst_file = dest_ws / rel
                dst_file.parent.mkdir(parents=True, exist_ok=True)
                data = src_file.read_bytes()
                dst_file.write_bytes(data)
                sha256_index[f"artifacts/{rec.task_id}/{rel}"] = hashlib.sha256(data).hexdigest()

    if sanitized_traces:
        for name, payload in sanitized_traces.items():
            fname = name if name.endswith(".json") else f"{name}.json"
            tpath = traces_dir / fname
            tbytes = (json.dumps(payload, indent=2, sort_keys=True) + "\n").encode("utf-8")
            tpath.write_bytes(tbytes)
            sha256_index[f"traces/{fname}"] = hashlib.sha256(tbytes).hexdigest()

    summary_payload = {
        "schema": EVIDENCE_BUNDLE_SCHEMA,
        "reports": [r.to_dict() for r in reports],
        "delta_comparison": dict(delta_comparison) if delta_comparison else None,
    }
    summary_bytes = (json.dumps(summary_payload, indent=2, sort_keys=True) + "\n").encode("utf-8")
    (out / "benchmark_summary.json").write_bytes(summary_bytes)
    sha256_index["benchmark_summary.json"] = hashlib.sha256(summary_bytes).hexdigest()

    manifest = {
        "schema": EVIDENCE_BUNDLE_SCHEMA,
        "generated_utc": datetime.now(timezone.utc).isoformat(),
        "jaeger_commits": sorted({r.jaeger_commit for r in reports if r.jaeger_commit}),
        "models": sorted({r.model_id for r in reports if r.model_id}),
        "receipt_count": len(receipts),
        "artifact_count": sum(1 for k in sha256_index if k.startswith("artifacts/")),
        "trace_count": sum(1 for k in sha256_index if k.startswith("traces/")),
        "sanitization_verified": True,
        "sha256_index": sha256_index,
    }
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return manifest
