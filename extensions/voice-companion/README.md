# Voice & Robot Companion Extensions (`extensions/voice-companion/`)

Pure Python standard-library modular extensions wired into JaegerAI's typed `ExtensionSlotRegistry` (`slot:speech` and `slot:orchestrator`) for Project Presence P1 desk-Droid voice and embodiment capabilities.

## Extension & Slot Table

| Extension | Slot Type | Slot Name | Priority | Tools | Donor Inspiration |
|---|---|---|---|---|---|
| `duplex-bargein-pipeline` | `speech` | `voice-duplex-bargein` | `60` | `voice_duplex_state`, `voice_duplex_event`, `voice_check_stop_intent` | Pipecat (BSD-2-Clause), speech-to-speech (Apache-2.0) |
| `streaming-speech-queue` | `speech` | `voice-streaming-tts-queue` | `50` | `voice_chunk_text`, `voice_queue_status` | speech-to-speech (Apache-2.0) |
| `desk-companion-choreography` | `orchestrator` | `voice-desk-choreography` | `40` | `companion_compute_pose`, `companion_choreography_status` | reachy_mini_conversation_app (Apache-2.0) |

## Safety & Privacy Guarantees

- **Zero hardware activation:** None of these extensions touch serial ports, USB devices, microphones, speakers, or cameras.
- **Fail-closed robot motion:** `desk-companion-choreography` defaults to `motion_enabled=False` and `estop_latched=True`. Every pose is clamped to conservative angular/translation bounds (`yaw_deg`, `pitch_deg`, `roll_deg`, `z_mm`, `antenna_left_deg`, `antenna_right_deg`, `body_yaw_deg`). It returns `{"actuate": false, "blocked_reason": "estop_latched" | "motion_disabled", "preview_pose": ...}` unless the caller explicitly supplies `motion_enabled=True` **and** `estop_latched=False`.
- **Sub-5 ms barge-in invalidation:** `DuplexTurnStateMachine` and `InterruptibleUtteranceQueue` flush active TTS generation IDs in-process with deterministic clock injection for testing.
- **Offline stop-intent matching:** `LocalStopIntentMatcher` evaluates safety/privacy phrases (`stop listening`, `stop watching`, `stop everything`, `pause`, `mute`, `cancel`) completely offline with zero network calls.

## Donor Attributions

- **Pipecat** — BSD-2-Clause License, Copyright (c) 2024–2026, Daily (`https://github.com/pipecat-ai/pipecat`).
- **reachy_mini_conversation_app** — Apache License 2.0, Pollen Robotics (`https://github.com/pollen-robotics/reachy_mini_conversation_app`).
- **speech-to-speech** — Apache License 2.0, Hugging Face Contributors (`https://github.com/huggingface/speech-to-speech`).
