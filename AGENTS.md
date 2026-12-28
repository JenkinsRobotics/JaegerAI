# JaegerAI — Developer & Agent Operating Guide

Follow the [Master System Architecture](docs/architecture/ARCHITECTURE.md) — the **single source of truth** for repository folder structure, the core agent (`packages/jaeger-loop` + `packages/jaeger-contracts`), backend plumbing modules, `~/.jaeger` state ownership, and module replacement rules — and the [0.0.9 product scope and identity contract](docs/release-0.0.9/PRODUCT_SCOPE.md). Jaeger AI is the platform; Jaeger is the default primary Agent and dispatcher. Bot is a legacy alias, not another worker type. Subagents are temporary. Characters are optional presentation, never authority. Preserve compatibility identifiers and session ownership.

## Golden Rules

1. **Zero in-repo runtime junk:** Virtual environments live outside the repo at `~/.jaeger/venv` (override via `JAEGER_VENV`), UI production builds live under `~/.cache/jaeger/web`, and Python bytecode cache lives outside the repo (`PYTHONDONTWRITEBYTECODE=1`).
2. **Strict package layering:** Standalone packages under `packages/jaeger-*` MUST NEVER import `jaeger_ai`, `jaeger_agent`, or `jaeger_os`. Enforced automatically by `dev/tests/test_package_layering.py`.
3. **Zero external infrastructure daemons:** Use embedded SQLite WAL and in-process `asyncio` — no Redis, Postgres, RabbitMQ, or Docker required.
4. **32 GB Apple Silicon budget:** Respect `jaeger_orchestration.ResourceGovernor` (`OWNER_WORK > AWARENESS_SAFETY > IDLE_LIFE`), max 1 heavy model resident at a time, and hard-pruned camera frame buffers.
5. **User-owned identity:** Never hardcode personal names, channels, or founder narratives into platform code; user identity lives in `~/.jaeger/identity.json`.
   Keep saved character cards local. Write public examples from scratch under `examples/character-cards/`.
6. **Fail-closed safety:** External side effects (publishing, spending, sending external messages, motor motion while E-Stop is latched) require explicit owner approval or operator E-Stop release.
7. **CI parity & merge discipline:** Every agent and subagent MUST run `./jaeger verify ci` (0 failures) before pushing or merging to `master`, and MUST work on an isolated feature/worktree branch unless the owner explicitly asks to commit directly to `master`. Always ask the owner before merging or pushing `master`, and NEVER weaken, skip, or delete a failing test just to turn CI green — fix the root cause or prove the test contract itself was superseded. Developers may also enable the opt-in Stage-0 hook via `git config core.hooksPath .githooks`.

## Daily Commands

```bash
./install.sh --profile full     # One-command reproducible install
./jaeger doctor                 # Verify packages, binaries, WebUI & live Gateway
./jaeger status                 # Live Gateway, 32 GB RAM, Mind Loop, Droid & Minecraft
./jaeger ask "<prompt>"         # Single-turn prompt against live Gateway
./jaeger start                  # Start the Gateway and serve the installed WebUI on its origin
./jaeger open                   # Open the installed WebUI
./jaeger verify                 # Verify backend, layering, lint, and generated contracts
./jaeger verify ci              # Full local CI preflight (Stage-0 + isolated-HOME pytest + Core wheels + WebUI)
./jaeger verify frontend        # Run WebUI typecheck, Vitest, and production build
```
