# Wave 4 Pilot 04 — Physical Droid, Stream Deck HID, JP01 UART+LEDs, 30-Min Full-Duplex Voice & <250 ms E-Stop

- **Priority:** 4 (Wave 4 Owner-Gated Pilot — Physical Droid & Embodiment Track)
- **Registry IDs Covered:** `E-01` (Full-duplex local voice, Kokoro TTS, wake-word & barge-in), `E-02` (JP01 hardware bus, SerialTransportPort, LEDRingDriver & servo/mobility wiring), `E-03` (Stream Deck USB HID cockpit & physical key/OLED verification), `E-04` (Camera perception, people/speaker recognition, vision-to-spatial & `<250 ms` E-Stop HIL proof), `E-05` (Avatar expressions, consistent personality & opt-in live Worldview)
- **Qualification Track:** `physical_droid`
- **Evidence Directory (outside repo):** `~/.jaeger/pilots/04_physical_droid_and_voice/`
- **Safety Posture:** **FAIL-CLOSED HARDWARE BENCH PROTOCOL.** Preflight commands below are **strictly read-only (zero servo motion, zero UART actuation, zero camera capture)**. Keep physical power cut-off within arm's reach and verify software + Stream Deck E-Stop BEFORE releasing the E-Stop latch for any motor motion.

---

## 1. Hardware Bench Preconditions & Owner Gate

1. **Physical Bench Safety:**
   - JP01 head/chassis is secured on a cleared bench with unobstructed pan/tilt travel.
   - Physical hardware power switch / E-Stop button is within immediate reach.
   - Software E-Stop starts **LATCHED**; motor motion MUST NOT occur until explicitly released by the owner.
2. **Connected Peripherals:**
   - Elgato Stream Deck connected directly via USB HID.
   - Webcam / PTZ camera connected (lens cover/privacy shutter available for privacy check).
   - JP01 Teensy/UART controller connected via USB serial (`/dev/cu.usbmodem*` or configured port) with 64×64 LED matrix + dual 24-LED side rings powered cleanly.
   - Room speaker + microphone configured for Apple AEC (Voice Processing / Echo Cancellation) verification.
3. **32 GB Apple Silicon Budget:** Confirm no unrelated heavy local model is pinned while running Kokoro TTS + STT + perception (`ResourceGovernor`: `OWNER_WORK > AWARENESS_SAFETY > IDLE_LIFE`).

---

## 2. Read-Only Preflight Verification Script (Zero Live Actuation)

```bash
set -euo pipefail
OUT="$HOME/.jaeger/pilots/04_physical_droid_and_voice"
mkdir -p "$OUT"
KEY="$(cat "$HOME/.jaeger/run/gateway-client.key")"
TS="$(date -u +%Y%m%dT%H%M%SZ)"

# 1. Read-only Gateway droid, hardware nexus & info snapshots (zero actuation)
for path in /v1/droid/status /v1/hardware/nexus/info /v1/hardware/nexus/jp01-channels /v1/droid/people; do
  echo "=== $path ===" | tee -a "$OUT/preflight_hardware_${TS}.log"
  curl -fsS -H "Authorization: Bearer $KEY" -H "X-Jaeger-Local-Key: $KEY" \
    "http://127.0.0.1:33418${path}" | tee -a "$OUT/preflight_hardware_${TS}.log"
  echo "" >> "$OUT/preflight_hardware_${TS}.log"
done

# 2. Read-only USB / serial device inventory (no writes to serial ports)
ls -la /dev/cu.usb* 2>&1 | tee "$OUT/preflight_serial_ports_${TS}.log" || true
ioreg -p IOUSB -l -w 0 | grep -iE "Stream Deck|Elgato|Teensy|Camera|Webcam" \
  | tee "$OUT/preflight_usb_devices_${TS}.log" || true

# 3. Read-only automated hardware, duplex voice, droid-OS & worldview tests
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH="$(printf '%s:' packages/*/src)$PWD" \
  "$HOME/.jaeger/venv/bin/python" -B -m pytest -p no:cacheprovider -q \
  packages/jaeger-droid/tests/test_duplex_kokoro_wake_wiring.py \
  packages/jaeger-gateway/tests/test_room_voice_pipeline.py \
  packages/jaeger-hardware/tests/test_led_ring.py \
  packages/jaeger-hardware/tests/test_serial_transport.py \
  packages/jaeger-hardware/tests/test_streamdeck_hid.py \
  packages/jaeger-worldview/tests/test_worldview_service.py \
  dev/tests/test_droid_os_acceptance.py \
  | tee "$OUT/preflight_pytest_${TS}.log"
```

---

## 3. Owner-Executed Bench Pilot Protocol

### Part A — Fail-Closed E-Stop Latency Proof (`< 250 ms` Target, `E-04`)

1. Engage E-Stop via Stream Deck physical key (and via Nexus/WS `{"op": "estop"}`).
2. Confirm `/v1/droid/status` reports `estop_active: true`.
3. Send a disallowed motion request (`POST /v1/droid/wake` and `POST /v1/droid/act` with `look_at`) and confirm HTTP `409 estop_active` with **zero** physical motion.
4. Measure wall-clock time from E-Stop trigger to UART/motor cutoff ack across **5 trials**; record min/median/max latency in milliseconds (must be `< 250 ms` on every trial).

### Part B — Stream Deck USB HID Cockpit (`E-03`)

1. Verify all configured OLED key labels/icons render sharply on the physical Stream Deck.
2. Press physical keys for: **Wake/Sleep**, **Camera Privacy Toggle**, **Tracking Toggle**, and **E-Stop**.
3. Verify each press reaches Gateway once (no bounce/double-fire) and updates the OLED key state immediately.

### Part C — JP01 UART Bus, 64×64 LED Matrix & Dual 24-LED Rings (`E-02`)

1. With E-Stop released under owner supervision, run the JP01 wake expression sequence.
2. Verify 64×64 LED matrix expressions (`awake`, `listening`, `thinking`, `happy`) and dual 24-LED ring speech-envelope glow respond smoothly over UART with zero framing/CRC drops.
3. Re-latch E-Stop and confirm LEDs immediately switch to the E-Stop safety state and servos park/halt.

### Part D — Webcam / PTZ Perception & Privacy Boundary (`E-04`, `E-05`)

1. Enable camera via owner action; confirm live feed, person detection, and bounded PTZ look/track stay within soft limits.
2. Trigger **Camera Off** (and verify privacy audit): confirm capture handle closes, camera hardware LED turns off, and zero frames are retained beyond the hard-pruned buffer.
3. Open Nexus avatar + opt-in Worldview panel: verify VRM expression/lip-sync reacts to Kokoro speech and Worldview renders cleanly when enabled (and stays silent/off when disabled).

### Part E — 30-Minute Full-Duplex Local Voice & Barge-In Soak (`E-01`)

1. Start a continuous 30-minute room conversation session using local STT + Kokoro TTS + Apple AEC.
2. Exercise at least **5 wake-word activations** and **10 mid-sentence barge-in interruptions** while Jaeger is actively speaking.
3. Monitor RSS memory (`ps -o rss,vsz,comm -p <gateway_pid>`), audio latency, echo leakage (AEC must prevent Jaeger from transcribing its own Kokoro voice), and dropped frames over the full 30 minutes.

---

## 4. Objective Pass / Fail Acceptance Checklist

| # | Criterion | Target | Pass / Fail | Evidence Path / Notes |
|---:|---|---|---|---|
| 1 | Read-only preflight (hardware endpoints, USB/serial, 7 pytest suites) | 0 errors | `[ ]` | `preflight_*` |
| 2 | E-Stop blocks `wake` / `act` / `look_at` with HTTP 409 & zero motion | 100% fail-closed | `[ ]` | API log |
| 3 | E-Stop trigger-to-cutoff latency across 5 HIL trials | Max `< 250 ms` | `[ ]` | Latency table (ms) |
| 4 | Stream Deck physical keys & OLED status sync verified | 0 missed/double fires | `[ ]` | Photo / log |
| 5 | JP01 UART + 64×64 LED matrix + dual 24-LED rings smooth & E-Stop reactive | 0 CRC drops | `[ ]` | Bench log / photo |
| 6 | Webcam/PTZ tracking + Camera-Off hardware LED & buffer prune verified | Hardware LED off | `[ ]` | Privacy check log |
| 7 | 30-min full-duplex local voice soak (Kokoro + AEC + 10 barge-ins) | 0 self-echo loops, stable RAM | `[ ]` | 30-min soak log |
| 8 | VRM avatar lip-sync & opt-in Worldview browser check verified | 0 console errors | `[ ]` | Screenshot |

---

## 5. Rollback & Registry Update

- **Immediate Hardware Safe-State:** Latch E-Stop (physical switch or Stream Deck E-Stop key), send `camera_off` + `park`, and disconnect JP01 servo power if any anomaly occurs.
- **Registry Promotion:** Update `E-01`..`E-05` in `docs/requirements/master_registry.json` with bench timestamps, measured E-Stop latency, and 30-min soak telemetry; re-run `"$HOME/.jaeger/venv/bin/python" -B scripts/score_readiness.py`.
