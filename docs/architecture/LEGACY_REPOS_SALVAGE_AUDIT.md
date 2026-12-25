# Legacy Jenkins Repos Salvage Audit

> **Scope:** Read-only audit of 21 legacy/superseded Jenkins Robotics repositories under `~/GitHub/` against JaegerAI (`0.0.9-dev`, commit `e8f922974`).
> **Policy:** Zero files were modified or deleted in `~/GitHub/`. Only verified, genuinely unported pure-Python capabilities were extracted into `extensions/salvaged/`.

## Summary

| Verdict | Count | Repositories |
| --- | ---: | --- |
| **`SALVAGED_NOW`** | 3 | `jaeger-module-animation`, `jaeger-module-omni`, `sketch-of-the-day` |
| **`SALVAGE_CANDIDATE`** | 4 | `NexusUI`, `hermes-webui`, `ares-minecraft`, `affinity-circuit-symbols-asset` |
| **`SAFE_TO_ARCHIVE`** | 14 | `ARES`, `JaegerOS`, `jaeger-chat`, `jaeger-ui-workbench`, `jaeger_app_framework`, `jaeger-0.0.9`, `Lilith-AI`, `jaeger-module-agent`, `jaeger-module-kokoro`, `jaeger-module-whisper`, `VoiceLLM`, `GradSchool-ESP32`, `Servo-Driver-with-ESP32`, `starshiprocket` |
| **Total Audited** | **21** | All 21 verified present in `~/GitHub/` |

---

## Complete Salvage Matrix

| # | Legacy Repo | Verdict | JaegerAI Replacement / Current Status | Unique Unported Files / Notes |
| ---: | --- | --- | --- | --- |
| 1 | `jaeger-module-animation` | **`SALVAGED_NOW`** | `packages/jaeger-avatar` & `packages/jaeger-choreography` cover avatar packs and timelines, but lack MochiScript (`.mscript`). | **Salvaged** `jaeger_animation/procedural/mscript_engine.py` + `jaeger_animation/docs/MSCRIPT.md` into `extensions/salvaged/mscript-choreography/`. Leave behind PIL/imageio/pygame media adapters (`adapters/video_adapter.py`, `adapters/gif_adapter.py`). |
| 2 | `jaeger-module-omni` | **`SALVAGED_NOW`** | `packages/jaeger-droid`, `packages/jaeger-realtime`, `packages/jaeger-models` replace the monolithic omni loop, but `jaeger-models` has no binary GGUF header reader. | **Salvaged** `jaeger_omni_v2/gguf_read.py` (pure-stdlib GGUF v2/v3 header, KV metadata, tensor quantization & 32 GB Apple Silicon RAM estimator) into `extensions/salvaged/gguf-model-inspector/`. Secondary future candidate: `jaeger_omni_v2/turn_taking/policy.py` (fuzzy wake-prefix rescue + dangling-word `looks_complete()`). Leave behind vendored `chatterbox_mlx/` and Tkinter `gui.py`. |
| 3 | `sketch-of-the-day` | **`SALVAGED_NOW`** | No parametric 1:1 mm dimensioned CAD SVG sketch generator exists anywhere in JaegerAI. | **Salvaged** `sketch_of_the_day.py` (7 parametric mechanical parts, 1:1 mm SVG canvas, red dimension lines, bolt circles, Fusion 360/Onshape export) into `extensions/salvaged/cad-svg-sketcher/`. Pre-rendered `all/*.svg` and `week1/*.svg` can stay archived. |
| 4 | `NexusUI` | `SALVAGE_CANDIDATE` | JaegerAI WebUI handles chat/control surfaces, but does not yet have a declarative Python-to-widget hardware telemetry/layout engine. | Worth future review: `framework/nexusui/engine.py`, `framework/nexusui/widget.py`, `framework/nexusui/diagram.py`, `apps/sync_benchmark/app.py`. Leave behind `apps/toolkit_comparison/` (Qt/Tk/Rust prototypes). |
| 5 | `hermes-webui` | `SALVAGE_CANDIDATE` | Core WebUI and Gateway API are superseded by JaegerAI `packages/jaeger-gateway` and WebUI. | Specific backend helpers worth checking before archiving: `api/compression_anchor.py`, `api/compression_recovery.py`, `api/crash_visibility.py`, `api/office_documents.py`. Leave behind duplicated auth/chat/session routes. |
| 6 | `ares-minecraft` | `SALVAGE_CANDIDATE` | Largely superseded by `packages/jaeger-embodiment-minecraft` (Mineflayer + Voyager primitives + LAN broadcaster). | Unported pieces: stdio MCP bridge (`tools/mcp_minecraft.py`, `tools/minecraft.py`) and autonomous village builder (`bot/village-builder.js`). Leave behind legacy `dashboard/` and `scripts/start-sidecar-rack.sh`. |
| 7 | `affinity-circuit-symbols-asset` | `SALVAGE_CANDIDATE` | Non-code hardware schematic asset pack (no Python/runtime overlap). | Keep/back up binary CAD & schematic templates: `Affinity Asset/JR Wire Schematic R1.0.afassets`, `Templates/WIRE DIAGRAM TEMPLATE 11X17.aftemplate`, `Templates/Autocad Assets and Template.dwg`. |
| 8 | `ARES` | `SAFE_TO_ARCHIVE` | Superseded by `packages/jaeger-authority`, `packages/jaeger-events`, `packages/jaeger-memory`, `packages/jaeger-gateway`. | `core/authority/os_automation_consent.py`, `core/events/run_journal.py`, `core/memory/context_store.py`, and `apps/macos/` are earlier iterations of JaegerAI's canonical runtime. |
| 9 | `JaegerOS` | `SAFE_TO_ARCHIVE` | Superseded by `packages/jaeger-gateway`, `packages/jaeger-orchestration`, `packages/jaeger-hardware`, `packages/jaeger-protocols`. | `jaeger_os/app/supervisor.py`, `jaeger_os/app/manifest.py`, `jaeger_os/app/surfaces.py`, and `devui/` represent the pre-0.0.9 bus/node framework. |
| 10 | `jaeger-chat` | `SAFE_TO_ARCHIVE` | Superseded by JaegerAI's unified WebUI and `packages/jaeger-gateway` SSE `/v1/sessions/{id}/stream`. | `jaeger-tab/` (VS Code webview) and `jaeger-native-tab/` are standalone legacy chat surfaces; archive once VS Code extension is no longer needed. |
| 11 | `jaeger-ui-workbench` | `SAFE_TO_ARCHIVE` | Explicitly a cleanroom archive of 25 historical UI prototypes (`archived-jaegerai-frontend/`, `isolated-ares-*`, `retired-20261214/*.zip`). | Contains no production backend code; already serves as a historical snapshot. |
| 12 | `jaeger_app_framework` | `SAFE_TO_ARCHIVE` | Superseded by `packages/jaeger-gateway`, `packages/jaeger-events`, `packages/jaeger-orchestration`. | `app/bus/inproc.py`, `app/bus/zmq.py`, `app/supervisor.py`, and `demos/*` were the precursor to `JaegerOS` and JaegerAI's in-process asyncio architecture (ZeroMQ is explicitly disallowed by Golden Rule #3). |
| 13 | `jaeger-0.0.9` | `SAFE_TO_ARCHIVE` | Superseded by the live `0.0.9-dev` branch in JaegerAI itself (`dev/tests/test_package_layering.py`, `scripts/check_health.py`). | `analysis/import_graph.py`, `analysis/layering_check.py`, `blueprint/board.py`, and `EXTRACTION_LOG.md` were the migration scaffolding for 0.0.9. |
| 14 | `Lilith-AI` | `SAFE_TO_ARCHIVE` | Already self-archived (`archive/lilith-0.2.2/ARCHIVED.md`); superseded by `packages/jaeger-loop`, `packages/jaeger-cognition`, `packages/jaeger-evals`. | Historical benchmarks (`archive/benchmarks/`), persona JSON, and early `com.jaeger-os.daemon.plist`. |
| 15 | `jaeger-module-agent` | `SAFE_TO_ARCHIVE` | Superseded by `packages/jaeger-loop`, `packages/jaeger-models`, `packages/jaeger-memory`, `packages/jaeger-skills`. | `jaeger_agent/adapters/*`, `jaeger_agent/background/deep_think.py`, and `benchmark_results/` were absorbed into JaegerAI core packages. |
| 16 | `jaeger-module-kokoro` | `SAFE_TO_ARCHIVE` | Directly superseded by in-repo `packages/jaeger-kokoro-tts/jaeger_kokoro_tts/`. | Identical package namespace (`jaeger_kokoro_tts`) now maintained inside the JaegerAI monorepo. |
| 17 | `jaeger-module-whisper` | `SAFE_TO_ARCHIVE` | Directly superseded by in-repo `packages/jaeger-whisper-stt/jaeger_whisper_stt/`. | Identical 6-mode Whisper STT package (`continuous`, `local_agreement`, `phrase_word`, `two_pass`, `window`, `offline`) now maintained inside JaegerAI. |
| 18 | `VoiceLLM` | `SAFE_TO_ARCHIVE` | Superseded by `packages/jaeger-realtime`, `packages/jaeger-droid`, `packages/jaeger-whisper-stt`, `packages/jaeger-kokoro-tts`. | README explicitly marks milestone complete with successor ideas moved into full-duplex JaegerAI (`core/state.py`, `agent/orchestrator.py`). |
| 19 | `GradSchool-ESP32` | `SAFE_TO_ARCHIVE` | Reference-only coursework repo (Freenove ESP32-S3 WROOM board docs, pinout, and `the-complete-esp32-projects-guide-ebook.pdf`). | Zero custom JaegerAI runtime code. |
| 20 | `Servo-Driver-with-ESP32` | `SAFE_TO_ARCHIVE` | Vendor Waveshare ESP32 web example (`SCServo/`, `ServoDriver/ServoDriver.ino`, `STSCTRL.h`). Serial servo control in JaegerAI is handled by `packages/jaeger-hardware/src/jaeger_hardware/servo_bus.py`. | Keep only if flashing a raw Waveshare ESP32 Servo Driver board directly. |
| 21 | `starshiprocket` | `SAFE_TO_ARCHIVE` | On-hold rocket TVC CAD/hardware project (`CAD/*.3mf`, `DIAGRAMS/JRSRWD1.dwg`, `CODE/Thrust stand/Thrust_Stand_V1/Thrust_Stand_V1.ino`, and Adafruit SSD1306 boilerplate in `CODE/starship/src/main.cpp`). | Non-JaegerAI hardware archive; preserve CAD/DWG files in cold backup before archiving. |

---

## Salvaged Extensions Implemented Now

All three extracted extensions live under `extensions/salvaged/`, use 100% pure Python stdlib, stay under 500 LOC per file, and register cleanly with `PluginRuntime` + `ExtensionSlotRegistry` + `teardown()`:

1. **`extensions/salvaged/mscript-choreography/`** (`slot_type: "orchestrator"`)
   - **Legacy Source:** `jaeger-module-animation` (`jaeger_animation/procedural/mscript_engine.py`, `jaeger_animation/docs/MSCRIPT.md`)
   - **Tools:** `parse_mscript`, `step_mscript_timeline`
   - **Value:** Restores the FANUC-style MochiScript v3.0 procedural choreography DSL with strict section validation (`Header`, `Resources`, `Main`, `Keyframes`, `Track_<channel>`), `K[id:comment]` resource resolution, RGB color normalization, and runaway-loop-guarded timeline simulation.

2. **`extensions/salvaged/gguf-model-inspector/`** (`slot_type: "engine"`)
   - **Legacy Source:** `jaeger-module-omni` (`jaeger_omni_v2/gguf_read.py`)
   - **Tools:** `inspect_gguf_file`, `estimate_gguf_memory`
   - **Value:** Pure-stdlib GGUF v2/v3 binary header, KV metadata, and tensor table inspector (zero `numpy` or `llama-cpp-python` dependency) plus Apple Silicon 32 GB unified memory budget & KV-cache fit estimation.

3. **`extensions/salvaged/cad-svg-sketcher/`** (`slot_type: "connector"`)
   - **Legacy Source:** `sketch-of-the-day` (`sketch_of_the_day.py`)
   - **Tools:** `generate_cad_sketch`, `list_cad_templates`
   - **Value:** Generates 1:1 mm dimensioned SVG engineering sketches (Fusion 360 / Onshape / FreeCAD ready) across 7 parametric mechanical part templates (`l_bracket`, `plate`, `spacer`, `channel`, `gusset`, `flange`, `step_block`) with dimension arrows, bolt circles, and title block.
