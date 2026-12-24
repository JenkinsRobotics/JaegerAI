---
name: jaeger-hermes-chat-audit
version: "1.0.0"
author: "JaegerAI"
license: "MIT"
description: "Audit Hermes and Jaeger groupchat, RoomLink, and bot relay."
metadata:
  hermes:
    tags: [hermes, groupchat, roomlink, bot-relay, a2a, peers, security, jaeger]
    related_skills: [jaeger-tool-forge, hermes-ui-parity, jaeger-package-hygiene]
---

# Jaeger ↔ Hermes GroupChat, RoomLink & Bot-Relay Auditor

Deterministic static & contract auditor for cross-gateway messaging between **Hermes Agent** and **Jaeger AI** (RoomLink v2 hosted group chats, Desktop `bot_relay.*` DMs, `groups.send`, H23 LAN peers, A2A interop, E-Stop safety gates, and Golden Rule #5 identity hygiene).

## When to Use

- Auditing or fixing group chats, peer invites, RoomLink v2 runs, `bot_relay.*` DMs, or LAN peer messaging between Hermes Agent and Jaeger AI.
- Verifying that external inter-agent ingress enforces E-Stop, idempotency, loop/hop caps, and `PromptSubmitParams` schema validity (`input_id` + `prompt`).
- Re-running after every fix slice to watch defect counts drop to zero.

---

## Quick-Start Command

```bash
~/.jaeger/venv/bin/python <SKILL_DIR>/scripts/audit_hermes_chat.py \
  --out /tmp/jaeger-hermes-chat-audit \
  --self-test
```

Pass `--fail-on-p0` in CI to fail if any P0 silent-drop or safety-bypass defect remains.

## Automated Checks Performed

1. **Silent `prompt.submit` Drop Detection:** Scans `phone_ws_rpc_groups_relay.py` and `routes_canonical_ws.py` for invalid `{"text": ...}` payloads or missing `input_id` on `authority.dispatch("prompt.submit", ...)`.
2. **`bot_relay.deliver` Terminal Receipt Check:** Flags non-terminal `"admitted"` returns that deadlock Hermes Desktop relay for 25 minutes.
3. **RoomLink v2 Safety & Protocol Checks:** Checks E-Stop + `ResourceGovernor` enforcement in `phone_roomlink_runtime.py`, duplicate `roomlink_history` writes before idempotency checks, wrong `409 admission_conflict` code, status-scope privilege escalation on `grants/refresh`, and non-idempotent `grants/revoke`.
4. **Golden Rule #5 Identity Hygiene:** Flags hardcoded personal names in interop code (`phone_roomlink_runtime.py`, `peer_links.py`, `routes_peers.py`).
5. **Loop / Echo & Peer-Link Checks:** Verifies hop-cap / loop-guard presence and `groups.peer.register` grant persistence.
