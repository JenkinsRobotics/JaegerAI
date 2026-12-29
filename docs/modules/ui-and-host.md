# UI, tokens and host bridges

Design tokens, browser runtime, avatar and the macOS host adapter, plus the client surfaces.

[Module index](README.md) · [Docs index](../README.md)

## `jaeger-design-tokens`

**What it does.** Shared design tokens and generators (CSS, VS Code, Swift).

**Key entry points and files.**

- [`packages/jaeger-design-tokens/package.json`](../../packages/jaeger-design-tokens/package.json)
- [`packages/jaeger-design-tokens/tokens/`](../../packages/jaeger-design-tokens/tokens/)
- [`packages/jaeger-design-tokens/scripts/generate.mjs`](../../packages/jaeger-design-tokens/scripts/generate.mjs)
- [`packages/jaeger-design-tokens/README.md`](../../packages/jaeger-design-tokens/README.md): package README.

**How it connects.** Imported by Nexus through frontend/nexus/src/jaeger-tokens-bridge.css.

**How to test it.** From the repository root:

```bash
cd packages/jaeger-design-tokens && npm test
```

## `jaeger-browser`

**What it does.** Packaged browser runtime and worker.

**Key entry points and files.**

- [`packages/jaeger-browser/worker.mjs`](../../packages/jaeger-browser/worker.mjs)
- [`packages/jaeger-browser/standalone_worker.mjs`](../../packages/jaeger-browser/standalone_worker.mjs)
- [`packages/jaeger-browser/build.py`](../../packages/jaeger-browser/build.py)
- [`packages/jaeger-browser/README.md`](../../packages/jaeger-browser/README.md): package README.

**How it connects.** Browser automation used by tools; does not own Gateway auth.

**How to test it.** From the repository root:

```bash
node --test packages/jaeger-browser/tests/standalone_worker.test.mjs
```

## `jaeger-avatar`

**What it does.** 2D/3D avatar backend and viseme lip-sync.

**Key entry points and files.**

- [`packages/jaeger-avatar/src/jaeger_avatar/__init__.py`](../../packages/jaeger-avatar/src/jaeger_avatar/__init__.py)
- [`packages/jaeger-avatar/src/jaeger_avatar/store.py`](../../packages/jaeger-avatar/src/jaeger_avatar/store.py)
- [`packages/jaeger-avatar/src/jaeger_avatar/performer.py`](../../packages/jaeger-avatar/src/jaeger_avatar/performer.py)
- [`packages/jaeger-avatar/README.md`](../../packages/jaeger-avatar/README.md): package README.

**How it connects.** Optional stage; ./jaeger avatar launches or checks it.

**How to test it.** From the repository root:

```bash
~/.jaeger/venv/bin/python -B -m pytest --import-mode=importlib packages/jaeger-avatar/tests
```

## `jaeger-macos`

**What it does.** macOS adapter: AppleEvents, Mail and PIM bridges, computer use and TCC helpers.

**Key entry points and files.**

- [`packages/jaeger-macos/src/jaeger_macos/__init__.py`](../../packages/jaeger-macos/src/jaeger_macos/__init__.py)
- [`packages/jaeger-macos/src/jaeger_macos/appleevents.py`](../../packages/jaeger-macos/src/jaeger_macos/appleevents.py)
- [`packages/jaeger-macos/src/jaeger_macos/computer_use.py`](../../packages/jaeger-macos/src/jaeger_macos/computer_use.py)
- [`packages/jaeger-macos/README.md`](../../packages/jaeger-macos/README.md): package README.

**How it connects.** Host bridge behind approvals; the native app shells live in apps/macos and apps/ios.

**How to test it.** From the repository root:

```bash
~/.jaeger/venv/bin/python -B -m pytest --import-mode=importlib packages/jaeger-macos/tests
```

## Client surfaces (not packages)

- [`frontend/nexus/`](../../frontend/nexus/): canonical Nexus WebUI (React/TypeScript). Check with `./jaeger verify frontend`.
- [`apps/macos/`](../../apps/macos/): thin Swift WKWebView menu bar shell.
- [`apps/ios/`](../../apps/ios/): iOS shell.
- [`jaeger_ai/macos_app.py`](../../jaeger_ai/macos_app.py): builds and opens the macOS host for the shared WebUI.

Layering rule: standalone packages never import `jaeger_ai`, `jaeger_agent` or `jaeger_os`, enforced by [`dev/tests/test_package_layering.py`](../../dev/tests/test_package_layering.py). See [ADR 0002](../adr/0002-package-layering-and-contracts-ports.md).
