# Project Presence — Capability Audit, Reuse Assessment & Earliest Milestones

> **Baseline:** Clean isolated branch from `042e7ff76` (local `0.0.9-dev` following `db4c779ee` Hermes iOS fixes and `372c6b19d` 7-tier evidence governance).  
> **Safety Posture:** Strictly read-only forensic code/doc audit plus isolated P0 unit/Gateway-API implementation. Zero microphones, cameras, speakers, physical Droid actuators, Apple devices, HealthKit integrations, `~/.jaeger`, `:33418`, or `~/.hermes` were activated or mutated.

---

## 1. Executive Summary

JaegerAI already possesses the core architectural building blocks required for **Project Presence** ("One workout, one Jaeger" across iPhone, Nexus WebUI, and desk Droid): an authenticated single-process Gateway on SQLite WAL, Hermes iOS wire compatibility, native Apple `AVAudioEngine` full-duplex audio (`jaeger-droid`), local STT/TTS/wake packages, fail-closed perception privacy gates, and request-aware IDF skill retrieval (`042e7ff76`).

What was missing for **P0** was a single owner/profile-scoped workout authority (`WorkoutSessionService`, `/v1/presence/workouts*`, `workout_manage`/`workout_status`, and `skills/workout-companion/SKILL.md`) wired onto the existing Gateway SQLite WAL database. That P0 authority is implemented and verified in isolation on this branch.

What still prevents **physical desk Droid** voice coaching today (Phase P1) is a concrete set of **audio-routing, production-deployment, default-flag, and duplex-wiring gaps** documented in Section 4 below, followed by the **earliest achievable demonstration milestones (M1–M4)** in Section 5.

---

## 2. Forensic Inventory: What Jaeger Already Has (Reuse — Do Not Duplicate)

| Project Presence Need | Existing Jaeger Module(s) | Current Maturity | Reuse Decision |
|---|---|---|---|
| **Canonical Auth & Single Gateway Authority** | `packages/jaeger-gateway/src/jaeger_gateway/{server,auth,routes_helpers}.py` | Production-wired (`A-01`) | **Reuse directly.** Mount `/v1/presence/workouts*` behind `auth_middleware`, `is_owner_actor`, and `has_owner_access`. |
| **Durable SQLite WAL Persistence** | `packages/jaeger-gateway/src/jaeger_gateway/{store,store_db}.py` | Production-wired (`A-01`) | **Reuse directly.** `WorkoutSessionService` creates `workout_sessions`, `workout_actions`, and `workout_events` idempotently on `GatewayStore._db` using `GatewayStore._lock` (zero separate DB). |
| **Hermes iOS Phone Compatibility** | `packages/jaeger-gateway/src/jaeger_gateway/compat/hermes/{phone_api_cron,phone_catalog,phone_protocol,phone_ws_rpc_sessions,routes_hermes_iphone_bridge}.py` | Updated in `db4c779ee` (series collapsing, `billing_base_url`, thinking slider + slash model switch); Pilot 01 pending (`B-01`, `B-02`) | **Reuse directly.** Keep server-side Codable parity tested; physical iPhone Pilot 01 remains owner-gated. |
| **Request-Aware Skill Selection** | `packages/jaeger-skills/src/jaeger_skills/{retrieval,references}.py`, `runtime_modules/skill_activation_service.py` | Landed in `042e7ff76` (`A-09`, `B-05`) | **Reuse directly.** Add `skills/workout-companion/SKILL.md` for guidance only; never enforce permissions or timers in prose. |
| **Fail-Closed Sensor Privacy Gate** | `packages/jaeger-gateway/src/jaeger_gateway/routes_perception_controls.py` (`/v1/perception/policy`) | Defaults `camera_enabled=False`, `microphone_enabled=False`, `raw_media_local_only=True`, `allow_cloud_media_upload=False` | **Reuse directly.** Workout creation/updates check `capture_enabled(request, "camera")` before allowing `camera_enabled=True`. |
| **Headless Voice & Full-Duplex Audio** | `packages/jaeger-droid/src/jaeger_droid/{avaudio_duplex,voice_service,real_duplex_adapter}.py`, `packages/jaeger-gateway/src/jaeger_gateway/{real_duplex_adapter,droid_voice,routes_droid_os}.py` | Implemented & unit-tested; real duplex opt-in via env (`E-01`) | **Reuse and fix P1 wiring gaps** (barge-in hook, AEC split-route awareness, `"stop listening"` intent, non-blocking playback). |
| **Local TTS, STT & Wake-Word Packages** | `packages/jaeger-kokoro-tts/`, `packages/jaeger-whisper-stt/`, `packages/jaeger-wake/` | Present as standalone packages; `RealDuplexAdapter` supports opt-in Kokoro + `jaeger-wake` | **Reuse in P1.** Keep push-to-talk / explicit talk mode first; wake-word and Kokoro opt-in with graceful fallback. |
| **Local Vision & Bounded Frame Buffers** | `packages/jaeger-vision/src/jaeger_vision/{camera,camera_hub,live,sentry}.py`, `RollingFrameBuffer` | Bounded 6-frame / 24 MB buffer; fail-closed on E-Stop & `camera_enabled=False` (`E-04`) | **Reuse in P3.** Add ephemeral local pose landmarks only in P3; never persist raw workout frames or upload media. |
| **Memory & Transparency** | `packages/jaeger-memory/src/jaeger_memory/{store,learning,transparency}.py` | Implemented (`D-01`, `D-03`) | **Reuse for opt-in preferences.** Keep unauthorized workout coaching data strictly non-retained inside `WorkoutSessionService`. |
| **Objective 7-Tier Readiness Scoring** | `scripts/score_readiness.py`, `scripts/readiness_receipts.py`, `docs/requirements/master_registry.json` | Enforced in `372c6b19d` | **Reuse & extend additively.** Track all 27 `PRES-*` checks in `docs/project-presence/presence_checks.json` without inflating A–E/M scores. |

---

## 3. Phase-by-Phase Gap Matrix (P0–P4)

| Phase | Scope | Already in Jaeger | Disconnected or Missing |
|---|---|---|---|
| **P0 — Single Conversation Authority** | `phone_contract`, `skill_turn`, `one_timer`, `surface_handoff` | Gateway SQLite WAL, Hermes iOS compat (`db4c779ee`), IDF skill retrieval (`042e7ff76`), perception policy | **Closed in isolated P0 on this branch:** `workout_session.py`, `routes_presence_workout.py`, `tools_workout.py`, `skills/workout-companion/SKILL.md`, `tests/test_presence_workout.py`. Still pending: live model turn receipt & clean candidate promotion. |
| **P1 — Desk Voice & Room Soak** | `duplex_stop`, 5-min Bluebird rehearsal, 30-min soak (10 barge-ins) | `NativeFullDuplexAudio`, `HeadlessVoiceService`, `RealDuplexAdapter`, `OwnVoiceGuard`, `SpeechActivityClassifier`, `/v1/droid/voice/*` | Production `:33418` stale (`670e6c66d`), `JAEGER_VOICE_REAL_DUPLEX` defaults OFF (`SimulatedAudioDuplex`), macOS Default Output on `Jump Desktop Audio` disables Apple AEC in split mode, `RealDuplexAdapter` omits `on_barge_in` callback and blocks `_busy` during TTS playback, `droid_voice.py` lacks `"stop listening"` / `"pause"` local intents and relies on `whisper-cli` + `speaker_gate`. |
| **P2 — Apple Fitness+ & Watch** | Assisted TV/Watch baseline, separate playback vs coaching, optional HealthKit feasibility | `external_playback` field separated from local coaching in P0 schema; `jaeger-macos` Apple PIM tools | **Feasibility-gated (missing):** Apple TV / Fitness+ state readback adapter (no blind remote-key scripting), Watch confirmation check, optional native iOS HealthKit read-only bridge (Hermes iOS does NOT export HealthKit data today). |
| **P3 — Optional Local Form Feedback** | Fixed-camera local pose landmarks, rep counting, invalid-frame abstention, `"stop watching"` / `"stop everything"` | `SharedCameraHub`, `RollingFrameBuffer`, `/v1/perception/policy` revoke-on-disable | **Missing / research-gated:** Local on-device pose-landmark estimator (ephemeral landmarks only, zero raw-frame persistence), abstention classifier (occlusion/extra person/poor angle/low light), independent human-counted rep validation, qualified clinical/coaching cue review. |
| **P4 — Integrated Repeatability** | Owner-supervised Fitness+ workout + voice-only TV-unavailable fallback day | Pilot 01/04/06 frameworks | Requires completed P1 + P2 (+ optional P3) and explicit owner sign-off; separate from blanket Hermes parity. |

---

## 4. What Is Preventing Matthew From Using Jaeger Conversationally Through His Physical Desk Droid Today

The blockers below combine **observed host/production state** (read-only) with **line-verified code/wiring gaps**:

### A. Host Audio Routing & Consent Boundary
1. **System Output Is Remote Virtual Audio (`Jump Desktop Audio`), Not Physical Desk Speakers:**
   - Observed macOS Default Input is `Insta360 Link 2` (USB), while Default Output is currently `Jump Desktop Audio` (Virtual) instead of `Mac Studio Speakers` (Built-in).
   - Jaeger must **never** auto-redirect or unmute macOS system audio without Matthew's explicit consent.
2. **Split-Engine Routing Disables Apple Hardware AEC (`avaudio_duplex.py:422–496`):**
   - When system Default Output (`Jump Desktop Audio`) differs from `Mac Studio Speakers` (`prefer_internal_speakers=True`), `NativeFullDuplexAudio.start()` enters `use_split=True` and spawns two independent `AVAudioEngine` instances (`eng_in` + `eng_out`), explicitly setting `self._vp_active = False` (**no Apple VoiceProcessingIO hardware AEC**).
   - Without hardware AEC, full-duplex barge-in degrades to software-only `OwnVoiceGuard` + `no_aec_cooldown_s=0.75`, increasing the risk of self-echo or missed mid-sentence interruptions during a workout. Conversely, if split routing falls back to single-engine system default, audio would target `Jump Desktop Audio` instead of the physical desk speakers.

### B. Stale Production Process & Dirty Editable Venv
3. **Production Gateway `:33418` (`pid=72366`) Is Behind `0.0.9-dev`:**
   - The running `:33418` instance (`pid=72366`) is still on revision `670e6c66d` — predating `db4c779ee` (Hermes iOS routines collapsing, `billing_base_url` parity, thinking slider & slash model switching), `042e7ff76` (request-aware IDF skill retrieval), and this branch's P0 workout authority.
4. **Cannot Safely Restart Production From the Current Main Working Tree:**
   - `~/.jaeger/venv` is editable-installed against `/Users/matthewjenkins/GitHub/JaegerAI`, which currently holds concurrent uncommitted multiuser/prompt WIP (`standard_*`, `prompt_composer.py`, `turn_runner.py`, Nexus chat components). Restarting `:33418` from that dirty tree would load untested concurrent WIP. A clean, isolated candidate build + explicit owner reload approval + rollback SHA are required first.
5. **Unauthenticated Voice/Droid Diagnostics Return `401`:**
   - `/v1/droid/*` and `/v1/perception/policy` require authenticated owner/client credentials (`Authorization: Bearer` / `X-Jaeger-Local-Key` from `~/.jaeger/run/gateway-client.key`); unauthenticated probes rightly fail closed with `401`.

### C. Concrete Code & Wiring Gaps in the Voice/Droid Stack
6. **Real Duplex Audio Defaults to Simulated Capture (`runtime_embodiment_bootstrap.py:163–185`):**
   - Unless `JAEGER_VOICE_REAL_DUPLEX=1` is set in Gateway's launch environment, `rt.headless_voice` boots with `HeadlessVoiceService(duplex=SimulatedAudioDuplex())` — zero real microphone capture or speaker output.
   - `JAEGER_VOICE_TTS_BACKEND` also defaults to macOS `say` (Kokoro TTS requires explicit `JAEGER_VOICE_TTS_BACKEND=kokoro`), and `JAEGER_VOICE_WAKE_ENABLED` defaults to `False`.
7. **Microphone Permission Defaults Fail-Closed (`routes_perception_controls.py:19–33`):**
   - `DEFAULT_PERCEPTION_POLICY` sets `microphone_enabled: False` and `experimental_features.duplex_voice.enabled: False`. `POST /v1/droid/voice/start` returns `403 microphone_disabled` until the owner explicitly authorizes `microphone_enabled: true`.
8. **Missing Hardware Barge-In Callback & Blocking TTS Worker (`real_duplex_adapter.py:521, 570–590`):**
   - `RealDuplexAdapter.__init__` constructs `NativeFullDuplexAudio(on_utterance=self._on_utterance)` **without** wiring `on_barge_in` to `cancel_playback` / `HeadlessVoiceService.interrupt()`. Mid-sentence interruption (`"Pause. Give me a minute."`) therefore waits for full VAD hangover + `whisper-cli` transcription instead of cutting playback within `<250 ms`.
   - `RealDuplexAdapter.enqueue_playback()` calls `self._speak_worker()` synchronously on the utterance thread while holding `self._busy` (`threading.Semaphore(1)`), which drops incoming speech utterances (including barge-in utterances) while Jaeger is synthesizing/speaking!
9. **Local STT Pipeline & Voice Intent Coverage (`droid_voice.py:92–190`, `real_duplex_adapter.py:678`):**
   - `room_service()` calls `droid_voice.transcribe_clip(wav_bytes, require_speaker_gate=True)`, which depends on external binaries (`ffmpeg`, `whisper-cli`) + `~/.whisper/ggml-base.en.bin` rather than auto-wiring `jaeger-whisper-stt`, and holds audio locally unless owner speaker enrollment is complete (or `JAEGER_DROID_SPEAKER_GATE=0`).
   - `detect_voice_intent()` only handles sleep/park phrases (`"go to sleep"`, `"stop droid mode"`), not offline local workout/privacy stops (`"stop listening"`, `"stop watching"`, `"stop everything"`).
10. **Voice Service Hard-Pinned to `sess_jaeger_chat` Without Cue-Emitter Lease (`runtime_embodiment_bootstrap.py:153`):**
    - `HeadlessVoiceService` submits transcripts directly to `sess_jaeger_chat` without claiming the P0 `WorkoutSessionService` single cue-emitter lease or honoring `cue_mode="quiet"` during room coaching.

---

## 5. Earliest Achievable Demonstration Milestones

These milestones intentionally separate the **first useful, safe live demo** from later Apple ecosystem and computer-vision feasibility work:

### Milestone M1 — 5-Minute Seated Bluebird Rehearsal (Earliest Useful Demo — P0 + Scoped P1)
- **Experience:** Matthew texts Jaeger on iPhone (*"set up a five-minute workout. Call it Bluebird. Give me quiet cues and keep the camera off"*), verifies the proposed plan in Nexus, switches to explicit desk talk mode on `Insta360 Link 2` + `Mac Studio Speakers` (*"Pick up Bluebird"*, *"Start now"*, mid-sentence *"Pause. Give me a minute."*), changes next rest to `45s` on WebUI, verifies Droid reads `45s` from saved state, resumes (with duplicate delivery retry), reconnects phone across Wi-Fi → cellular, finishes with one honest summary (`apple_workout_recorded: false`), and confirms opt-in preference recall + cross-profile isolation.
- **No dependencies on:** Camera, Apple TV, Apple Watch, HealthKit, or physical Droid servo motion.
- **Prerequisites to reach M1 from this branch:**
  1. Merge/cleanly stage P0 on a clean candidate tree (free of dirty concurrent WIP) and obtain scoped owner approval for an idle Gateway reload.
  2. Fix the 3 narrow P1 duplex gaps: wire `on_barge_in` + async playback thread in `RealDuplexAdapter`, add offline `"stop listening"` local intent closing mic input, and wire `HeadlessVoiceService` to respect the active workout emitter lease.
  3. Owner-authorized audio preflight confirming `Insta360 Link 2` input and `Mac Studio Speakers` output (with single-engine Apple AEC active, no remote virtual audio).

### Milestone M2 — 30-Minute Physical Voice Companion Soak (P1 Hardening)
- **Experience:** Continuous 30-minute room workout session with 10 deliberate mid-sentence barge-in interruptions, movement away from the desk, ambient TV dialogue, silence periods, a device disconnect/reconnect, and offline local stop verification.
- **Gate:** 10/10 interruptions honored, zero self-echo loops, zero speech after `"stop listening"`, quiet mode stays quiet, zero lost workout state, hardware motion kept disabled.

### Milestone M3 — Assisted Apple TV Fitness+ & Apple Watch Baseline (P2 Feasibility)
- **Experience:** Owner-assisted Fitness+ class on Apple TV + unlocked Apple Watch. Jaeger tracks only its local coaching state alongside separately labeled `external_playback` status, reconciles manual TV pauses honestly (*"My timer is paused; I can't confirm the TV."*), guarantees exactly **one** Apple Watch workout recording (never launching a second), and never invents heart-rate or calorie metrics.
- **Feasibility decision gate:** Evaluate platform-supported Apple TV playback observation and whether an optional native iOS HealthKit read-only client is warranted (Hermes iOS does not export HealthKit).

### Milestone M4 — Optional Local Form Feedback With Abstention (P3 Feasibility)
- **Experience:** Per-session camera consent for one fixed-camera movement (e.g., chair sit-to-stand) using local ephemeral pose landmarks only (zero raw frame persistence, zero cloud upload, zero motorized tracking).
- **Gate:** Within ±1 rep across three independently human-counted sets, 100% abstention on occlusion / extra person / poor angle / low light, independent qualified review before any corrective form cues, and verified immediate `"stop watching"` (camera off + buffers cleared, voice preserved) and `"stop everything"` (all cues/timers/sensors halted).
