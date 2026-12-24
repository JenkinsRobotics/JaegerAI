"""Canonical 12-task Jaeger Creative Engineering Benchmark catalog (`jaeger-evals`)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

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
