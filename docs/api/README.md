# JaegerAI 803-API Surface Architecture & Compatibility Registry

This directory is the **single in-repo source of truth** for the **803 API doors** required for full JaegerAI parity with Hermes Agent (HTTP/WebSocket routes, JSON-RPC methods, server-push events, and server-initiated requests) mapped onto the **16 Jaeger Modular Architecture (JMA) domains** and **35 `jaeger-*` packages**.

See [the master 0.0.9 → 0.1.0 Roadmap](../ROADMAP.md) for how these 803 doors sequence into the `0.0.9` completion bar and the `0.1.0` independent multi-user beta.

---

## Files in `docs/api/`

| File | Role |
| --- | --- |
| [`registry.json`](registry.json) | Canonical machine-readable catalog of all **803** API entries, 16 JMA domains, 35 packages, dependency edges, aliases, stub IDs, packet IDs, static `repo_status`, and `verified` flags. |
| [`registry.csv`](registry.csv) | Flat spreadsheet view of all 803 entries regenerated from `registry.json`. |
| [`domains.md`](domains.md) | Authoritative **16 JMA domains → 35 `jaeger-*` packages** ownership map, door counts, and declared `pyproject.toml` dependency graph. |
| [`module-index.md`](module-index.md) | Complete human-readable listing of all 803 doors grouped by JMA domain, showing iOS trace presence, repo status, stub/packet ID, and runtime verification status. |
| [`API-WORK-PACKETS.md`](API-WORK-PACKETS.md) | **55** scoped implementation work packets (`JR-001`–`JR-055`) covering all **106** `JR-STUB` placeholders plus desktop Kanban candidates. |
| [`jr_stub_manifest.json`](jr_stub_manifest.json) | Exact manifest of the **106** `JR-STUB` items and **6** K1 candidates linked into `registry.json`. |

---

## Overall Structure of the 803 APIs (`0.0.9-dev` @ `a1a2cbc7b`)

> **Honesty rule:** `repo_status` below reflects **static source inspection only**. `verified` is `false` across all 803 entries until each operation passes a real runtime behavior test against a live Jaeger Gateway (allowed path + denied path + persistence/reconnect where applicable).

| Surface | Total | Observed in Dec 20 iOS Trace | Present in Gateway Source | Explicit Error / Policy Blocked | Method Mismatch | Missing / Absent | Runtime Verified |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| **Web routes** (`HTTP` + `WS` upgrades) | **429** | 16 (all 16 registered) | **322** registered | **35** honest 403/501 (`secret_blocked`, `nous_unavailable`, `hermes_only`) | **24** (path exists, method differs) | **48** (**46** Kanban plugin + 2 `/dashboard-plugins/...`) | **0 / 429** |
| **WebSocket JSON-RPC `METHODS`** | **271** | 229 | **153** handled (`32` base + `120` extended + `1` routed) | **79** (`67` unsupported + `12` policy-blocked) | — | **39** (incl. `agents.list`, `tools.list`, `mcp.servers.*`, `session.steer`) | **0 / 271** |
| **Server-push `EVENTS`** | **82** | 2 | **15** event names referenced | — | — | **67** absent | **0 / 82** |
| **Server-initiated `SERVER_REQUESTS`** | **21** | 0 | **3** names referenced (`approval`, `clarify`, `secret`) | — | — | **18** absent | **0 / 21** |
| **Total** | **803** | **247** | **493** | **114** | **24** | **172** | **0 / 803** |

Additional protocol aliases tracked in `registry.json`:
- **62** `CANONICAL_METHODS` aliases
- **1** `CANONICAL_NAMESPACES` dynamic namespace

---

## Architectural Routing Boundary (Target for `0.0.9` → `0.1.0`)

```text
Clients (Unmodified Hermes iOS App · Nexus WebUI · Mac/iOS Thin Shells · jaeger-chat)
        │
        ▼
Jaeger Gateway — Thin Protocol & Hermes Compatibility Adapter
  • Owns auth, session ownership, generation fencing, rate limits, and wire translation
  • Keeps Hermes compatibility isolated in an adapter layer (never leaking into Jaeger Core)
        │
        ├──► Core Modules: Auth/Security, Sessions, Profiles, Settings, Storage, Scheduling, Kanban
        ├──► AI Modules: Model Router (Cloud-first + dynamic oMLX), Agent Loop, Memory, Tools, MCP, Subagents, Voice
        └──► Toggleable Add-ons: Robotics/Droid, Machine Vision, Mail Steward, Avatar/VRM, Finance/Business, Minecraft, YouTube, Hardware
```

---

## Regenerate & Validate

Run after adding, fixing, or retiring any Gateway route, WS RPC handler, stub, or package dependency:

```bash
python3 scripts/refresh_api_registry.py
python3 scripts/refresh_api_registry.py --check
```

Never mark an entry `"verified": true` in `registry.json` from static code reading, stubs, or mocked responses—only after reproducing the real Gateway transaction (allowed + denied paths) and recording the behavior test.
