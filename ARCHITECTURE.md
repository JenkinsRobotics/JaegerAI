# JaegerAI Architecture Map

A 60-second map for humans and AI agents. The detailed specification stays in
[docs/architecture/ARCHITECTURE.md](docs/architecture/ARCHITECTURE.md); package ownership
(owns / must not own) is in [docs/architecture/PACKAGE_OWNERSHIP.md](docs/architecture/PACKAGE_OWNERSHIP.md).
Operating rules are in [AGENTS.md](AGENTS.md). Everything below was checked against the source tree.

## 1. System overview

```
apps/macos (Swift WKWebView shell)  ─┐
frontend/nexus (React/TS WebUI)     ─┼─ HTTP + WebSocket /v1/rpc/ws ─> packages/jaeger-gateway ─> packages/jaeger-*
./jaeger CLI (python -m jaeger_ai)  ─┘        default http://127.0.0.1:33418
```

| Layer | Where | What it does |
|---|---|---|
| Mac app | `apps/macos/main.swift` | Thin native shell. Loads the Gateway URL in a `WKWebView` (`apps/macos/GatewayConfig.swift`: `http` only on loopback, `https` for remote). `apps/ios` is the iOS shell. |
| Nexus WebUI | `frontend/nexus/` | Canonical React/TypeScript UI. Talks to the Gateway on the same origin through `frontend/nexus/src/gateway/` (`rest.ts`, `ws.ts`). Built output lives outside the repo in `~/.cache/jaeger/web`. |
| CLI | `./jaeger` -> `jaeger_ai/` | Thin launcher. `./jaeger start` runs the Gateway and serves the WebUI; `./jaeger verify ...` runs checks. |
| Gateway | `packages/jaeger-gateway/src/jaeger_gateway/` | Single control-plane server (aiohttp): HTTP routes (`routes_*.py`), canonical WebSocket `/v1/rpc/ws` (`routes_canonical_ws.py`), SSE (`stream.py`), auth, sessions, and the Hermes compatibility adapter (`compat/hermes/`). Wires turns in `runtime_modules/` (`runtime_bootstrap.py`, `turn_runner.py`). State root defaults to `~/.jaeger` (`runtime_modules/instance_lock.py`, override `JAEGER_STATE_DIR`). |
| Core and domain packages | `packages/jaeger-*` | 40 standalone packages (table in section 3). The core agent loop is `jaeger-loop`, built on the `jaeger-contracts` ports. |

Default Gateway address: host `JAEGER_GATEWAY_HOST` (default `127.0.0.1`), port `JAEGER_GATEWAY_PORT` (default `33418`).

## 2. Lego boundary rules

**Frontend**
- Backend calls go only through `frontend/nexus/src/gateway/`. `frontend/nexus/scripts/check-boundary.mjs` fails when any other file under `frontend/nexus/src` uses `fetch`, `WebSocket`, `EventSource`, `XMLHttpRequest` or `sendBeacon`. A fixed list of legacy Nexus v1.05 screens is exempt until migrated.
- UI pieces stay separate from the client: shared primitives in `frontend/nexus/src/ui/`, styles in `frontend/nexus/src/styles/`, and design tokens from `packages/jaeger-design-tokens` (imported by `frontend/nexus/src/jaeger-tokens-bridge.css`).

**Backend** (`dev/tests/test_package_layering.py`)
- Standalone packages under `packages/jaeger-*` must never import `jaeger_ai`, `jaeger_agent` or `jaeger_os`. The scan covers every `packages/jaeger-*` directory that has a `src/` or flat package directory.
- `packages/jaeger-agent`, `packages/jaeger-os`, `jaeger_ai/main.py` and `jaeger_ai/core/gateway/session_store.py` must stay deleted.
- `jaeger-contracts` is the foundation: zero-dependency SPI ports (`ModelPort`, `ToolPort`, `StateMemoryPort`, `EventBusPort`, `PolicyPort`, `SandboxPort`, `EmbodimentPort`, ...). Higher layers depend on it, and the Gateway sits on top and composes the others.
- Declare every sibling `jaeger-*` dependency in the package's `pyproject.toml`. Some imports are still undeclared at this revision; do not add new undeclared ones.
- No standalone package other than `jaeger-gateway` imports `jaeger_gateway` today. Keep it that way: packages expose ports, the Gateway wires them.

**File size and health** (`scripts/check_health.py`)
- Target: under 600 lines per file. Hard ceiling: 800 lines per file (JH009).
- Functions: at most 250 lines (JH007); nesting depth at most 6 (JH008).
- No silent `except` handlers (JH001), no bare `except:` (JH002), no blind `except Exception` without re-raise or traceback logging (JH003).
- Also flagged: calls without `timeout=` (JH004), blocking I/O or `time.sleep` in `async def` (JH005), untracked `asyncio.create_task` (JH006).
- Ratchet: new files must have 0 findings; existing files may not exceed their baseline.

## 3. Active packages (40)

Entrypoints are relative to each package directory.

### Core Loop
| Package | Owns | Key entrypoints |
|---|---|---|
| `jaeger-contracts` | Zero-dependency SPI ports, wire envelopes, completion and status types | `src/jaeger_contracts/__init__.py`, `ports.py`, `wire.py` |
| `jaeger-loop` | Core agent loop: `AgentLoop`, middleware chain, turn state, cancellation, verification | `src/jaeger_loop/__init__.py`, `loop.py`, `turn.py` |
| `jaeger-models` | Model catalog, provider adapters, routing, preflight and fallback | `src/jaeger_models/__init__.py`, `router.py`, `providers.py` |
| `jaeger-tools` | Tool registry, editors, repo map, worktrees, sandboxed shell | `src/jaeger_tools/__init__.py`, `tool_registry.py`, `registry.py` |
| `jaeger-authority` | Fail-closed `PolicyEngine`, inspectors, sandbox backends | `src/jaeger_authority/__init__.py`, `engine.py`, `sandbox.py` |
| `jaeger-reliability` | Error classification, failover, tool-call repair, storage guard | `src/jaeger_reliability/__init__.py`, `engine.py`, `errors.py` |
| `jaeger-events` | Typed `EventBus`, streaming delta batcher, telemetry | `src/jaeger_events/__init__.py`, `bus.py`, `batcher.py` |
| `jaeger-checkpoints` | Shadow-Git workspace checkpoints, diffs, rollback | `src/jaeger_checkpoints/__init__.py`, `shadow_manager.py` |

### Gateway / API
| Package | Owns | Key entrypoints |
|---|---|---|
| `jaeger-gateway` | HTTP/WS/SSE control plane, auth, sessions, turn wiring, Hermes compat | `src/jaeger_gateway/__init__.py`, `server.py`, `runtime_modules/runtime_bootstrap.py` |

### Voice / Realtime
| Package | Owns | Key entrypoints |
|---|---|---|
| `jaeger-realtime` | Voice presence, ambient speech gate, barge-in | `src/jaeger_realtime/__init__.py`, `voice_loop.py`, `presence.py` |
| `jaeger-wake` | Offline wake-word engine and standby gate | `src/jaeger_wake/__init__.py`, `engine.py` |
| `jaeger-whisper-stt` | Local Whisper speech-to-text engine (flat layout) | `jaeger_whisper_stt/__init__.py`, `cli.py`, `engine/` |
| `jaeger-kokoro-tts` | Local Kokoro text-to-speech engine (flat layout) | `jaeger_kokoro_tts/__init__.py`, `cli.py`, `engine.py` |
| `jaeger-droid` | Droid Mode: host gimbal camera, mic and speakers | `src/jaeger_droid/__init__.py`, `host_droid.py`, `voice_service.py` |

### Memory / Knowledge
| Package | Owns | Key entrypoints |
|---|---|---|
| `jaeger-memory` | SQLite memory, learning store, compaction, knowledge and intake | `src/jaeger_memory/__init__.py`, `store.py`, `learning.py` |
| `jaeger-skills` | Skill parsing, store, index, retrieval and guards | `src/jaeger_skills/__init__.py`, `store.py`, `retrieval.py` |
| `jaeger-youtube` | YouTube playlist knowledge base, research packs, studio | `src/jaeger_youtube/__init__.py`, `playlist_kb.py`, `studio.py` |

### Autonomy / Projects
| Package | Owns | Key entrypoints |
|---|---|---|
| `jaeger-orchestration` | Subagents, assignments, task board, routines, resource governor | `src/jaeger_orchestration/__init__.py`, `orchestrator.py`, `task_board.py` |
| `jaeger-cognition` | World model, identity and owner model, life loop, AutoDream | `src/jaeger_cognition/__init__.py`, `life_loop.py`, `world_model.py` |

### UI / Tokens / Browser
| Package | Owns | Key entrypoints |
|---|---|---|
| `jaeger-design-tokens` | Shared design tokens and generators (CSS, VS Code, Swift) | `package.json`, `tokens/`, `scripts/generate.mjs` |
| `jaeger-browser` | Packaged browser runtime and worker | `worker.mjs`, `standalone_worker.mjs`, `build.py` |
| `jaeger-avatar` | 2D/3D avatar backend and viseme lip-sync | `src/jaeger_avatar/__init__.py`, `store.py`, `performer.py` |
| `jaeger-macos` | macOS adapter: AppleEvents, Mail/PIM bridges, computer use, TCC | `src/jaeger_macos/__init__.py`, `appleevents.py`, `computer_use.py` |

### Infra / Status
| Package | Owns | Key entrypoints |
|---|---|---|
| `jaeger-status` | Module catalog, dependency graph, evidence ledger, computed status | `src/jaeger_status/__init__.py`, `service.py`, `ledger.py` |
| `jaeger-evals` | Agent, creative, pressure and maintenance benchmarks | `src/jaeger_evals/__init__.py`, `agent_benchmark.py` |
| `jaeger-lsp` | Post-edit syntax, type and lint diagnostics | `src/jaeger_lsp/__init__.py`, `diagnostics.py`, `manager.py` |

### Integrations
| Package | Owns | Key entrypoints |
|---|---|---|
| `jaeger-acp` | Agent Client Protocol stdio client, worktree isolation, bridge | `src/jaeger_acp/__init__.py`, `client.py`, `bridge.py` |
| `jaeger-mcp` | MCP client/server runtime, policy, schema cache | `src/jaeger_mcp/__init__.py`, `client.py`, `server.py` |
| `jaeger-protocols` | AG-UI, A2UI, ACP and Hive protocol adapters | `src/jaeger_protocols/__init__.py`, `interop.py`, `hive.py` |
| `jaeger-channels` | Multi-channel messaging relay and pairing | `src/jaeger_channels/__init__.py`, `relay.py`, `pairing.py` |

### Domain and embodiment add-ons
| Package | Owns | Key entrypoints |
|---|---|---|
| `jaeger-hardware` | Robotics hardware protocol, E-Stop latch, device registry | `src/jaeger_hardware/__init__.py`, `safety.py`, `registry.py` |
| `jaeger-vision` | Camera streams, rolling frame buffer, presence sentry | `src/jaeger_vision/__init__.py`, `camera_hub.py`, `sentry.py` |
| `jaeger-choreography` | Keyframe timelines, beat sequencer, rehearsal validator | `src/jaeger_choreography/__init__.py`, `timeline.py` |
| `jaeger-satellite` | Edge MCU satellite protocol and registry | `src/jaeger_satellite/__init__.py`, `protocol.py` |
| `jaeger-embodiment-minecraft` | Headless Mineflayer embodiment and skill library | `src/jaeger_embodiment_minecraft/__init__.py`, `embodiment.py` |
| `jaeger-worldview` | Geospatial Worldview extension | `src/jaeger_worldview/__init__.py`, `service.py`, `manifest.json` |
| `jaeger-business` | Business team roles, budgets, approval gates | `src/jaeger_business/__init__.py`, `team.py` |
| `jaeger-finance` | Personal finance ledger, budgets, bill alerts | `src/jaeger_finance/__init__.py`, `store.py`, `analyzer.py` |
| `jaeger-shopping` | Price watchlist and warranty/return ledger | `src/jaeger_shopping/__init__.py`, `store.py`, `monitor.py` |
| `jaeger-travel` | Itineraries and packing lists | `src/jaeger_travel/__init__.py`, `planner.py`, `store.py` |

## 4. Safe edit and verification workflow

- **Branch:** work on `0.0.9-dev` only. Do not create `0.0.10-dev*` branches. Work in an isolated clone or worktree, not in someone else's checkout. Never push, merge to `master`, or force-push without the owner's OK.
- **Protected areas:** do not change approval or security policy, and do not edit files another lane owns.
- **Remove, don't silently delete:** archive removed feature code to `~/Desktop/Jaeger-removed-features-2026-11-16/<feature>/` with a README, and record it in that folder's `INDEX.md`.
- **Verify** (from the repo root):

```bash
./jaeger verify ci                          # Stage-0 (ruff, check_health, gateway contracts, prompt surface),
                                            # API registry check, full pytest, browser + design-tokens tests,
                                            # core wheel smoke, Nexus build, shell syntax, no runtime junk
./jaeger verify frontend                    # Nexus typecheck, tests and production build
python -B scripts/check_health.py           # health ratchet
python -B scripts/refresh_api_registry.py --check
cd frontend/nexus && npx tsc --noEmit && npm test && npm run build && node scripts/check-boundary.mjs
```

`./jaeger verify` also accepts `all`, `backend`, `evals`, `voice`, `live`, `devtools` and `full` (see `scripts/verify.sh`).
