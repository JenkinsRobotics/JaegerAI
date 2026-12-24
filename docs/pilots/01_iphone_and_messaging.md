# Wave 4 Pilot 01 — Physical iPhone (Wi-Fi ↔ Cellular) & Messaging Channels

- **Priority:** 1 (Wave 4 Owner-Gated Pilot — Software Hermes Track)
- **Registry IDs Covered:** `B-02` (Physical unmodified App Store Hermes iOS Wi-Fi ↔ cellular daily-driver parity), `B-09` (Messaging channels live delivery ledger — `>=2` configured channels verified), `C-09` (Cross-device continuity)
- **Qualification Track:** `software_hermes`
- **Evidence Directory (outside repo):** `~/.jaeger/pilots/01_iphone_and_messaging/`
- **Safety Posture:** Preparation and preflight scripts below are **strictly read-only (zero live mutations, zero external messages sent)**. Live phone pairing, cellular sends, and real channel test sends happen **only** during the owner-executed pilot window.

---

## 1. Preconditions & Owner Gate

Before starting the live pilot window, confirm:
1. Live Jaeger Gateway is healthy on `http://127.0.0.1:33418` and isolated Hermes phone listener is reachable over your private Tailscale HTTPS route (see [HERMES_MOBILE.md](../release-0.0.9/HERMES_MOBILE.md)).
2. Unmodified App Store **Hermes Agent by Nous Research** (`id6807440627`) is installed on your physical iPhone with Tailscale active.
3. At least **two** messaging channel adapters (for example: Telegram + Signal/Discord/iMessage/Slack, whichever you have authorized) are configured in Jaeger Gateway with fail-closed pairing policy enabled.
4. Hermes itself remains intact and untouched as fallback.

---

## 2. Read-Only Preflight Verification Script (Zero Live Mutations)

Run this read-only preflight before picking up the iPhone. It inspects Gateway health, channel pairing overview, phone contract tests, and generates a timestamped preflight receipt under `~/.jaeger/pilots/01_iphone_and_messaging/`.

```bash
set -euo pipefail
OUT="$HOME/.jaeger/pilots/01_iphone_and_messaging"
mkdir -p "$OUT"
KEY="$(cat "$HOME/.jaeger/run/gateway-client.key")"
TS="$(date -u +%Y%m%dT%H%M%SZ)"

# 1. Read-only Gateway health & status
curl -fsS -H "Authorization: Bearer $KEY" -H "X-Jaeger-Local-Key: $KEY" \
  http://127.0.0.1:33418/v1/health | tee "$OUT/preflight_health_${TS}.json"

# 2. Read-only channel pairing overview (does NOT approve, deny, or send messages)
curl -fsS -H "Authorization: Bearer $KEY" -H "X-Jaeger-Local-Key: $KEY" \
  http://127.0.0.1:33418/v1/channels/pairing | tee "$OUT/preflight_channels_${TS}.json"

# 3. Read-only automated phone-parity & channel-contract regression tests (in-process, zero live writes)
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH="$(printf '%s:' packages/*/src)$PWD" \
  "$HOME/.jaeger/venv/bin/python" -B -m pytest -p no:cacheprovider -q \
  packages/jaeger-gateway/tests/test_phone_parity_and_kanban.py \
  packages/jaeger-gateway/tests/test_phone_model_selector_and_thinking.py \
  packages/jaeger-gateway/tests/test_channel_install_contract.py \
  | tee "$OUT/preflight_pytest_${TS}.log"
```

**Preflight Gate:** Do not proceed to live iPhone/channel testing if any read-only check above fails.

---

## 3. Owner-Executed Live Pilot Protocol

### Part A — Physical iPhone Wi-Fi ↔ Cellular Continuity (`B-02`, `C-09`)

1. **Home Wi-Fi Sign-In & Fresh Send:**
   - Open Hermes iOS in **Direct** mode pointing at the exact Jaeger private HTTPS port.
   - Authenticate (`GET /api/status` → `POST /auth/password-login` → `WS /api/ws`).
   - Open the canonical `JaegerAI` session, send a short diagnostic prompt (e.g., *"Summarize our active top priority in one sentence"*), and confirm streamed tokens (`message.delta` → `message.complete`) render cleanly.
2. **Close, Reopen & History Continuity:**
   - Force-close the iOS app, reopen it on Wi-Fi, verify `session.resume` / `session.history` loads the exact same message without duplicate sessions or 4003/404 errors.
3. **Live Wi-Fi → Cellular Handoff:**
   - Turn off Wi-Fi on the iPhone so Tailscale roams to cellular.
   - Wait 5–10 seconds for socket reconnect (`session.resume`, `session.events.since`).
   - Send a follow-up prompt in the **same** session; confirm streamed response completes cleanly on cellular.
4. **Cellular → Wi-Fi Return & Mac Cross-Device Check:**
   - Re-enable Wi-Fi on the iPhone.
   - Open Nexus WebUI on the Mac and verify both the Wi-Fi and cellular turns appear in the exact same canonical session with matching order and timestamps.
5. **Model & Thinking Selector Check:**
   - Switch model or thinking level from the iPhone chat panel (`model.options`), send a 1-line prompt, and verify the response reflects the chosen route with zero silent metered spillover.

### Part B — Messaging Channels Live Delivery Ledger (`B-09`, `>=2` Channels)

Execute for **at least two** distinct configured channels (Channel 1 and Channel 2):
1. **Inbound Unpaired Fail-Closed Check:** Confirm unknown sender policy is fail-closed (`/v1/channels/pairing` policy verified in preflight).
2. **Inbound Approved Owner Message:** Send a benign owner message from your approved account on Channel 1 (e.g., *"Ping Jaeger status check"*). Confirm Gateway receives it, replies in-thread, and records an audit entry in the delivery ledger.
3. **Outbound Approval-Gated Delivery:** Trigger one owner-approved reply/notification on Channel 1 and confirm delivery receipt + latency.
4. **Repeat on Channel 2:** Perform steps 2–3 on a second distinct messaging channel (e.g., Telegram + Signal or Discord + Telegram).
5. **Cross-Surface Continuity:** Confirm both channel exchanges are inspectable in Nexus without leaking local Mac paths or secrets.

---

## 4. Objective Pass / Fail Acceptance Checklist

| # | Criterion | Target | Pass / Fail | Evidence Path / Notes |
|---:|---|---|---|---|
| 1 | Read-only preflight (`health`, `pairing`, `pytest`) clean | 0 errors | `[ ]` | `preflight_*` |
| 2 | iPhone Direct sign-in + WS ticket over private Tailscale HTTPS | Connects in <5s, 0 errors | `[ ]` | Screenshot + timestamp |
| 3 | Fresh Wi-Fi prompt streams smoothly (`delta` → `complete`) | Full reply visible | `[ ]` | Screenshot |
| 4 | Force-close + reopen preserves canonical session history | 0 duplicate sessions, 0 4003/404 | `[ ]` | Screenshot |
| 5 | Wi-Fi → Cellular roam reconnects and completes follow-up turn | Streamed reply succeeds | `[ ]` | Screenshot |
| 6 | Cellular → Wi-Fi return + Mac Nexus shows identical transcript | 100% turn parity | `[ ]` | Mac screenshot |
| 7 | Channel 1 inbound + owner-approved outbound verified in ledger | Delivered & logged | `[ ]` | Channel 1 receipt |
| 8 | Channel 2 inbound + owner-approved outbound verified in ledger | Delivered & logged | `[ ]` | Channel 2 receipt |
| 9 | Zero silent metered spillover & zero Mac path leaks to phone/channels | Verified | `[ ]` | Audit log |

---

## 5. Rollback & Registry Update

- **Rollback:** Revoke any temporary phone pairing or disable a channel adapter via `/v1/channels/pairing/approved/{channel}/{sender_id}`; Hermes iOS can be pointed back to your Hermes server URL at any time with zero data loss.
- **Registry Promotion (only after all 9 rows pass):**
  Update `B-02`, `B-09`, and `C-09` in `docs/requirements/master_registry.json` with concrete `runtime_verification` receipts (dates, iOS build, channel names, evidence paths) and re-run:
  ```bash
  "$HOME/.jaeger/venv/bin/python" -B scripts/score_readiness.py
  ```
