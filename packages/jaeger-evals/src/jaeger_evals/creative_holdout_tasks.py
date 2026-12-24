"""Unseen Creative Engineering Holdout Suite (`jaeger-evals`).

Isolated from `creative_benchmark.py` and strictly excluded from
`skills/jaeger-ui-craft/SKILL.md` so post-upgrade evaluations test genuine
transferable creative capability rather than prompt memorization.
"""

from __future__ import annotations

from .creative_benchmark import _COMMON_REQUIREMENTS, CreativeBenchmarkTask


def default_creative_holdout_tasks() -> tuple[CreativeBenchmarkTask, ...]:
    """Return the 8 unseen creative engineering holdout assignments."""
    return (
        CreativeBenchmarkTask(
            task_id="H01_interactive_voice_waveform",
            number=101,
            title="Interactive Voice Presence Orb & Frequency Ribbon",
            category="audio_visual",
            suite="holdout",
            gallery_category="Visual effects",
            required_features=("presence_orb", "simulated_audio_modes", "effects_toggle", "reduced_motion"),
            prompt=(
                "Build an interactive AI voice presence orb paired with a responsive frequency-ribbon visualizer. "
                "Let visitors switch between Idle, Listening, Thinking, and Speaking states with synthetic deterministic "
                "waveform modulation (no microphone permission required) and pointer-reactive luminance. "
                + _COMMON_REQUIREMENTS
            ),
            requires_webgl_fallback=False,
        ),
        CreativeBenchmarkTask(
            task_id="H02_spatial_memory_graph",
            number=102,
            title="Persistent Memory & Knowledge Constellation",
            category="memory_viz",
            suite="holdout",
            gallery_category="Data visualization",
            required_features=("memory_constellation", "search_filter", "timeline_scrub", "keyboard_nav"),
            prompt=(
                "Build an interactive spatial constellation showing how a personal AI retains persistent memory "
                "across conversations, projects, skills, and documents. Include instant keyword filtering, "
                "timeline scrubbing, keyboard node navigation, and a clear detail drawer explaining provenance. "
                + _COMMON_REQUIREMENTS
            ),
            requires_webgl_fallback=False,
        ),
        CreativeBenchmarkTask(
            task_id="H03_model_continuity_switcher",
            number=103,
            title="Model Independence & Session Continuity Simulator",
            category="product_interactive",
            suite="holdout",
            gallery_category="Applications",
            required_features=("model_switcher", "preserved_context_thread", "quota_telemetry"),
            prompt=(
                "Build an interactive model-continuity demonstration showing one ongoing personal AI conversation "
                "seamlessly switching between a local Apple Silicon model and two cloud subscription models while "
                "preserving memory, active tools, and agent identity, with transparent cost/residency indicators. "
                + _COMMON_REQUIREMENTS
            ),
            requires_webgl_fallback=False,
        ),
        CreativeBenchmarkTask(
            task_id="H04_diff_choreography_player",
            number=104,
            title="Recorded Code-Edit Diff & Verification Player",
            category="engineering_demo",
            suite="holdout",
            gallery_category="Engineering",
            required_features=("recorded_diff_steps", "step_scrub", "verification_receipt", "honest_label"),
            prompt=(
                "Build an interactive code-edit diff choreography player driven by a structured recorded JSON "
                "fixture (inspect -> failing test -> surgical edit -> green verification). Visitors can step "
                "through each phase, inspect unified diffs with syntax highlighting, and view the verification receipt. "
                + _COMMON_REQUIREMENTS
            ),
            requires_webgl_fallback=False,
        ),
        CreativeBenchmarkTask(
            task_id="H05_procedural_sensor_hud",
            number=105,
            title="Futuristic Robotics Sensor Telemetry HUD",
            category="robotics_hud",
            suite="holdout",
            gallery_category="Robotics",
            required_features=("sensor_hud", "estop_latch", "tabular_nums", "concept_disclosure"),
            prompt=(
                "Build a futuristic robotics sensor telemetry HUD displaying orientation horizon, proximity radar "
                "sweep, power/thermal gauges using tabular-nums, and an interactive Emergency Stop (E-Stop) latch "
                "that visibly halts simulated actuation fail-closed. Label simulated telemetry honestly. "
                + _COMMON_REQUIREMENTS
            ),
            requires_webgl_fallback=False,
        ),
        CreativeBenchmarkTask(
            task_id="H06_bento_personal_assistant_hub",
            number=106,
            title="Interactive Personal Assistant Capability Grid",
            category="personal_ai_bento",
            suite="holdout",
            gallery_category="Websites",
            required_features=("bento_grid", "custom_svg_diagrams", "interactive_modules", "responsive_390"),
            prompt=(
                "Build a responsive bento-style interactive capability showcase highlighting everyday personal AI "
                "assistance (morning planning, deep research, isolated coding tasks, scheduled routines, and private "
                "mobile continuity) with custom animated SVG micro-diagrams and zero generic stock card walls. "
                + _COMMON_REQUIREMENTS
            ),
            requires_webgl_fallback=False,
        ),
        CreativeBenchmarkTask(
            task_id="H07_kinetic_editorial_story",
            number=107,
            title="Kinetic Editorial Story & Scroll-Driven Narrative Feature",
            category="editorial_motion",
            suite="holdout",
            gallery_category="Websites",
            required_features=("kinetic_typography", "scroll_chapters", "reading_progress", "keyboard_chapters"),
            prompt=(
                "Build a high-craft scroll-driven kinetic editorial story exploring local-first personal AI and "
                "embodied robotics. Combine expressive editorial typography, chapter-synced visual diagrams, a "
                "persistent reading-progress rail with keyboard chapter jumping, interactive pull-quote annotations, "
                "and crisp static readability under prefers-reduced-motion or Visual Effects Off. "
                + _COMMON_REQUIREMENTS
            ),
            requires_webgl_fallback=False,
        ),
        CreativeBenchmarkTask(
            task_id="H08_isometric_factory_sim",
            number=108,
            title="Isometric Autonomous Micro-Factory Simulation",
            category="interactive_simulation",
            suite="holdout",
            gallery_category="Simulations",
            required_features=("isometric_canvas", "throughput_controls", "bottleneck_inspector", "pause_resume"),
            prompt=(
                "Build an interactive isometric autonomous micro-factory simulation rendered with crisp Canvas 2D "
                "or SVG geometry. Show multi-station conveyors, robotic assembly cells, live part flow, interactive "
                "throughput speed and fault-injection controls, a clickable station bottleneck inspector with "
                "tabular-nums telemetry, and deterministic pause/step/reset playback with zero external assets. "
                + _COMMON_REQUIREMENTS
            ),
            requires_webgl_fallback=False,
        ),
    )
