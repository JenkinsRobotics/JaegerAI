# Removed Models & Dependencies (License Compliance Purge)

Inert architectural record of models and runtime dependencies removed from JaegerAI
on 2026-12-30 to satisfy the commercial-OK permissive SPDX license policy
(`scripts/license_policy.json`, `scripts/check_assets_licenses.py`,
`scripts/check_licenses.py`).

None of the removed entries below are imported, downloaded, or referenced by runtime
code.

| Removed Entry | Previous License | Reason Removed | Permissive Replacement |
| --- | --- | --- | --- |
| Parakeet TDT 0.6B v2 (`parakeet-tdt-0.6b-v2`) | CC-BY-4.0 | CC-BY-3.0 / CC-BY-4.0 weights are denied everywhere by JaegerAI policy | Whisper `base.en` (`openai/whisper-base.en`, MIT) for STT; Whisper `tiny.en` (`openai/whisper-tiny.en`, MIT) for wake word |
| Kyutai Moshiko MLX Q4 (`moshiko-mlx-q4`) | CC-BY-4.0 | CC-BY-3.0 / CC-BY-4.0 weights are denied everywhere by JaegerAI policy | Existing fast voice loop: Whisper (MIT) -> oMLX (Apache-2.0) -> Kokoro (Apache-2.0) |
| Llama 3.2 3B Instruct (`Llama-3.2-3B-Instruct-4bit`) | Llama 3.2 Community License | Custom commercial / MAU restrictions; not an approved permissive SPDX license | Ministral 3 3B Instruct 2512 (`mlx-community/Ministral-3-3B-Instruct-2512-4bit`, Apache-2.0) |
| Gemma 3 12B (`gemma-3-12b-it-qat-4bit`, `ollama/gemma3-12b`) | Gemma Terms of Use | Custom use restrictions (and mis-tagged conversion card); not an approved permissive SPDX license | Ministral 3 14B Instruct 2512 (`mlx-community/Ministral-3-14B-Instruct-2512-4bit`, Apache-2.0; multimodal default on 16 GB+ Macs) |
| eSpeak NG (`espeak-ng`, `espeakng-loader`, `phonemizer`, `phonemizer-fork`) | GPL-3.0-only / GPL-3.0-or-later | Copyleft GPL dependencies are explicitly denied by policy | Bare `misaki` (Apache-2.0) with `fallback=None` / OOV-skip callable and unmodified LGPL `num2words` |

## Explicitly Denied Families & Weights (Do Not Re-Introduce)

- `Ministral-8B-Instruct-2410` (Mistral Research License — non-commercial / restricted)
- Any `CC-BY-3.0` or `CC-BY-4.0` model weights (including Kyutai STT 1B and NVIDIA Parakeet)
- Unlicensed `mlx-community` Whisper conversions (`whisper-base.en`, `whisper-tiny.en` cards that omit a license): ship upstream `openai/whisper` MIT weights converted via JaegerAI's own MLX conversion path or `pywhispercpp` GGML weights.

## Phase 2 (2026-12-30)

| Removed / Disabled Model | Prior License / Risk | Replacement | Archive / Notes |
| --- | --- | --- | --- |
| FLUX.1 dev (dhairyashil/FLUX.1-dev-mflux-4bit) | FLUX.1 [dev] Non-Commercial | FLUX.1 Schnell (dhairyashil/FLUX.1-schnell-mflux-4bit, Apache-2.0) | Removed from jaeger_models/hwfit.py |
| SenseVoice Small (onnx/sensevoice-small, FunASR) | FunASR / Alibaba custom license | Multilingual Whisper base (openai/whisper-base, MIT) on MLX | Replaced in hwfit.py and model_catalog_service.py |
| Droid YOLO11n / YOLOv8n (yolo_objects*.onnx) | Ultralytics AGPL-3.0 | RT-DETRv2 r18vd (PekingU/rtdetr_v2_r18vd, Apache-2.0) | Replaced _YoloObjectDetector with RtDetrObjectDetector in person_overlay.py and tools/room_tv/focus.py |
| Kimi K2.7 Code (kimi-k2.7-code:cloud) | Modified MIT (attribution/commercial clause) | Qwen3.5 397B (qwen3.5:397b-cloud, Apache-2.0) / DeepSeek V4 Pro (deepseek-v4-pro:0813-cloud, MIT) | Removed from BUILTIN_CLOUD_MODELS, pricing, and defaults |
| GLM-5.3 (glm-5.3:cloud, glm-5.3-flash:cloud) | Zhipu / GLM custom license | DeepSeek V4 Pro (deepseek-v4-pro:0813-cloud, MIT) / Qwen3.5 397B (qwen3.5:397b-cloud, Apache-2.0) | Removed from BUILTIN_CLOUD_MODELS, pricing, and defaults |
| mistral-large-4:cloud (disabled) | Unverified commercial license | DeepSeek V4 Pro (deepseek-v4-pro:0813-cloud, MIT) | Disabled in BUILTIN_CLOUD_MODELS and defaults pending license verification |
| LiquidAI LFM3 Omni (LiquidAI/LFM3-Omni-2B-MLX-4bit) | LiquidAI custom license | Whisper + oMLX + Kokoro voice loop; Qwen3-VL-4B-Instruct-4bit (Apache-2.0) for light vision | Archived to ~/Desktop/Jaeger-removed-features-2026-11-16/license-purge-2026-12-30/lfm3_omni/; removed from jaeger_realtime and perception routes |
