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
