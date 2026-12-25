# Multi-Device Sync & Client Architecture

**Status:** Active (Layer 1 + Layer 2 SSH Remote Node implemented; Layer 3 Offline Outbox designed for future phase)
**Principles:** `DEVICE != AGENT` · `CLIENT != AGENT` · `ONE FACT = ONE AUTHORITATIVE OWNER`

---

## 1. Architectural Goal

Jaeger AI is a **single persistent entity** accessible from every device the owner uses (Mac Studio, MacBook Pro, iPad, iPhone, and hardware satellites)—without splitting memory, duplicating background jobs, or forcing manual client reinstalls for every UI change.

We achieve this with a **3-layer Hub + Node + Edge Cache** model:

```mermaid
flowchart LR
    subgraph Hub["Primary Hub (Authoritative Owner)"]
        GW["Jaeger Gateway :33418\n(EntityIdentity, Sessions, Memory, EffectLedger, Cron)"]
        WEB["Nexus WebUI\n(~/.cache/jaeger/web/current)"]
        TS["Tailscale Serve :8445\n(Private HTTPS)"]
        GW --> WEB
        TS --> GW
    end

    subgraph Clients["Thin Clients (Layer 1)"]
        MAC["JaegerAI.app (macOS)\nSelf-Hosted Gateway Switcher"]
        IOS["JaegerIOS.app (iOS / iPadOS)\nSelf-Hosted Gateway Switcher"]
        PWA["WebUI / Safari PWA"]
    end

    subgraph Nodes["Paired Device Nodes (Layer 2)"]
        SSH["MacBook SSH Remote Node\n(remote_hosts.json)"]
        SAT["ESP32 / Hardware Satellites\n(jaeger-satellite)"]
    end

    MAC -->|"Tailscale HTTPS"| TS
    IOS -->|"Tailscale HTTPS"| TS
    PWA -->|"Tailscale HTTPS"| TS
    GW -->|"Scoped remote_exec (fail-closed)"| SSH
    GW -->|"CRC32 WS/Serial"| SAT
```

---

## 2. Layer Breakdown

### Layer 1: Single Authoritative Hub + Thin Clients *(Implemented)*
- **Primary Hub:** One always-on machine owns `~/.jaeger` state (`EntityIdentity`, `GatewaySessionStore`, `SqliteEventStore`, `SemanticMemory`, `EffectLedger`, and all scheduled/autonomous jobs).
- **Transport:** Private Tailscale HTTPS (`tailscale serve --https=8445 http://127.0.0.1:33418`). Never exposed via public Funnel or unencrypted remote HTTP.
- **Native Thin Shells (`apps/macos`, `apps/ios`):**
  - Wrap `frontend/nexus` in a single persistent `WKWebView` with native window/safe-area chrome.
  - Support a **Self-Hosted Gateway Switcher** (`GatewayConfig.swift`) stored in `UserDefaults`, falling back to `Info.plist` `JaegerGatewayURL`.
  - Enforce fail-closed URL validation: `http://` is permitted **only** on loopback (`127.0.0.1`, `localhost`, `::1`); any remote host **must** use `https://`; embedded credentials (`user:pass@host`) are rejected.
  - On macOS, `LocalServices` automatically disables local `launchd` management when connected to a remote Gateway so remote clients never interfere with local daemons.

### Layer 2: Paired Device Nodes — "One Brain, Many Hands" *(Implemented via SSH; extensible via DeviceRegistry)*
- Secondary machines (such as a MacBook Pro) do **not** run a competing Gateway or duplicate cron jobs.
- Instead, they pair with the Primary Hub as a **remote node**:
  - Today: registered in `~/.jaeger/remote_hosts.json` over Tailscale SSH (`remote_hosts`, `remote_exec` — fail-closed if unlisted or E-Stop latched).
  - Future: lightweight paired capability daemon under `DeviceRegistry` / `jaeger-satellite` advertising scoped local tools (local files, terminal, mic/camera, local MLX/Ollama inference).

### Layer 3: Event-Sourced Offline Mode *(Future Phase / ADR)*
- When a mobile workstation (MacBook) is completely offline (e.g., flights):
  1. **Read-through cache:** Periodically snapshot read-only identity, recent session transcripts, and semantic memory summaries from the Primary Hub.
  2. **Local draft fallback:** Run turns against a small local model (Ollama / MLX) in **draft / read-only mode**—autonomous background jobs and external side effects remain strictly pinned to the Primary Hub.
  3. **Outbox replay:** Append offline turns to a local outbox with idempotency keys; on Tailscale reconnect, replay into the Primary Hub's `SqliteEventStore` and `GatewaySessionStore`.

---

## 3. Update Lifecycle

| What Changed | How It Updates | Client Action Needed |
| :--- | :--- | :--- |
| **Nexus WebUI or Gateway backend** | Run `python3 scripts/push-update.py` on Primary Hub | **None** — reload window / pull-to-refresh on MacBook & iPad |
| **macOS native shell (`apps/macos/*.swift`)** | Run `python3 scripts/push-clients.py --macbook <host>` | Automated rsync over Tailscale SSH + app relaunch |
| **iOS/iPadOS native shell (`apps/ios/`)** | Run `python3 scripts/push-clients.py --ipad <udid> --team-id <TEAM>` | Automated `xcodebuild` + `xcrun devicectl device install app` |
| **Full fleet update** | Run `python3 scripts/push-clients.py --all` | Updates Hub + MacBook + connected iPad in sequence |
