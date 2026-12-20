# JaegerAI 0.0.9 — Local Model Benchmark & Hardware Policy Report

**Test Machine:** Apple Silicon Mac Studio (`arm64`), macOS 27.2.1 (Build `26B131`), 32 GB Unified Memory
**Local Inference Server:** `oMLX` (`127.0.0.1:8000/v1`, managed via Homebrew LaunchAgent `sh.brew.omlx.plist`)
**Policy:** Use **MLX / oMLX only** for local Apple Silicon inference. Local Ollama models were removed (~31 GB freed) after causing 20–25 GB swap pressure and Mac freezes.

---

## 1. December 19, 2026 Practical Local-Model Benchmark (32 GB Mac Studio)

| Model | Practical Score | Reported Model Load | Median Latency | Assigned Role in JaegerAI 0.0.9 |
|---|---:|---:|---:|---|
| **MiniCPM-o 4.5** | 7 / 16 | 6.14 GB | 1.31 s | Not recommended for main reasoning |
| **Qwen 4 35B A3B (`Qwen4-35B-A3B-oQ3e-mtp`)** | 11 / 16 | 10.23 GB | 6.23 s | On-demand heavy local slot only (50% MoE SSD offload + PLE SSD offload; auto-unloads after 300s idle; `max_heavy_resident_models = 1`) |
| **Gemma 4 E4B (`gemma-4-e4b-it-4bit`)** | 9 / 16 | 5.32 GB | 1.34 s | Pinned lightweight local vision / audio-clip / context helper |
| **LFM3 Omni (`LFM3-Omni-2B-MLX-4bit`)** | 4/4 isolated speech/image/tool checks (temporal ordering unreliable) | ~2.0 GB | Fast (pinned) | Pinned lightweight local perception & audio/image preprocessing |

> **Co-residency measurement:** Running `gemma-4-e4b-it-4bit` + `LFM3-Omni-2B-MLX-4bit` pinned together uses **~6.2 GB total unified memory**, leaving >20 GB headroom on a 32 GB Mac Studio for macOS, Xcode/browser workloads, and Gateway operations.

---

## 2. Role Boundaries & Non-Promotion Rule

- **Do NOT promote any tested local model to the primary reasoning role** based on current evidence. Cloud subscriptions remain the default for conversation, planning, coding, research, and complex tool workflows.
- **One heavy resident model cap:** `routes_perception_controls.py` and `omlx.py` enforce `max_heavy_resident_models: 1` on 32 GB Apple Silicon hosts so swapping between two heavy models cannot exhaust unified memory.
- **Full-duplex voice:** None of the tested models established reliable full-duplex live voice on the tested `oMLX` server. Full-duplex voice remains **Experimental**.

---

## 3. Experimental Feature Labels

Per Phase 4 of the Master Release Plan, the following features carry explicit **Experimental** labels in `/v1/perception/policy`, `KNOWN-LIMITATIONS.md`, and the UI until a 60-minute live accuracy & resource stability test passes:

1. `continuous_perception` (always-on webcam/mic scene monitoring)
2. `watch_along` (continuous screen/media co-viewing)
3. `speaker_and_person_id` (enrolled speaker/face identification; always returns `unknown`/`uncertain` when below threshold and can **never** authorize sensitive actions)
4. `full_duplex_voice` (real-time interruptible voice loop)

---

## 4. Hardware Tier Recommendations (Auto-Detected by Installer & `/v1/local-models/hardware`)

| Mac Unified Memory | Recommended Local Configuration |
|---|---|
| **16 GB** | Cloud reasoning + single lightweight local model (`LFM3-Omni-2B-MLX-4bit` or `gemma-4-e4b-it-4bit`) on demand |
| **24–32 GB** | Cloud reasoning + pinned pair (`gemma-4-e4b-it-4bit` + `LFM3-Omni-2B-MLX-4bit`, ~6.2 GB) + 1 on-demand heavy model (`Qwen4-35B-A3B-oQ3e-mtp` with SSD offload, 300s idle unload) |
| **64 GB+** | Cloud reasoning + pinned local pair + larger local model headroom without aggressive SSD offload |
