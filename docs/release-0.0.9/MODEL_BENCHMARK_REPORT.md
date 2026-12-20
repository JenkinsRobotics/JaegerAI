# Local model decisions · 0.0.9

**Default reasoning** — Use the user's verified cloud plan. Neither local candidate has passed the installed agent battery for this release.

The following results were reported in the original handoff for a 32 GB Apple Silicon Mac running oMLX. The underlying prompts, per-case receipts and current installed rerun are missing here. Treat these as historical observations. Do not quote them as release benchmarks.

| Candidate | Reported practical score | Reported load | Median latency | Next test |
|---|---:|---:|---:|---|
| MiniCPM-o 4.5 | 7/16 | 6.14 GB | 1.31 s | Opt-in camera, audio and temporal interpretation |
| Qwen4 35B A3B oQ3e MTP | 11/16 | 10.23 GB | 6.23 s | On-demand local reasoning and tool use |
| Gemma 4 E4B 4-bit | 9/16 | 5.32 GB | 1.34 s | Smaller image, clip and context helper |
| LFM3 Omni 2B 4-bit | Different four-case check | About 2 GB | Unrecorded | Speech and image preprocessing |

Qwen led MiniCPM by four tasks in the reported comparison. That test cannot establish who handles live media better. No score here justifies a bundled local default or download.

On the release build record model and quantization, server settings, memory pressure, token budget, ordered tool results, first response, end-to-end time and actual saved artifacts. Compare identical inputs, cold and warm runs, then test mixed audio and video with intentional interruptions. Include a denied permission and an unknown identity. Require no use of identity as authority. Limit heavy-model residency to one on the 32 GB target. Shed local work first when it threatens interactive work. Follow [the installed test protocol](../plans/2026-12-19-jaeger-009-beta.md).
