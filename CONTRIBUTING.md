# Contributing to JaegerAI

Jaeger is a persistent-agent platform. The LLM is a replaceable cognition
provider. Please read [docs/architecture/ARCHITECTURE.md](docs/architecture/ARCHITECTURE.md)
before changing execution, authority, state, or clients.

Current product definition: [docs/PRODUCT.md](docs/PRODUCT.md).
Community standards: [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md).
Security reporting: [SECURITY.md](SECURITY.md).

## Branch & commit policy

- Target `0.0.9-dev` only. Do not invent new version branches.
- Never merge `0.0.9-dev` into `master` or push to a public remote without
  explicit operator approval.
- Do not rewrite published git history.
- Keep commits small, focused, and conventional (`feat:`, `fix:`, `refactor:`,
  `test:`, `docs:`, `ci:`, `chore:`).
- Do not write runtime state, caches (`__pycache__`, `.pytest_cache`,
  `.ruff_cache`), or build artifacts into the repository tree. Runtime state
  belongs in `~/.jaeger` or `$JAEGER_STATE_DIR`.

## Development environment

```bash
./install.sh
export PYTHONDONTWRITEBYTECODE=1
export PYTHONPYCACHEPREFIX="${HOME}/.cache/jaeger/pycache"
export RUFF_CACHE_DIR="${TMPDIR:-/tmp}/jaeger-ruff-cache"
# venv: ~/.jaeger/venv
```

Tests must isolate state outside the repository and live `~/.jaeger`:

```bash
export JAEGER_STATE_DIR=/tmp/jaeger-dev-iso
export JAEGER_NO_ATTACH=1
export JAEGER_TEST_HEADLESS=1
```

## Verification gates

Run the full local CI preflight before proposing changes:

```bash
./jaeger verify ci        # Stage 0 + full pytest + portable-core wheel + Nexus + hygiene
./jaeger verify evals     # Stage 0 + behavioral evals + architecture & layering fitness
./jaeger verify backend   # All discovered standalone packages + E2E + voice contracts
./jaeger verify frontend  # Clean Nexus WebUI build + test
```

Individual Stage 0 checks:

```bash
ruff check --no-cache --select E9,F63,F7,F82 .
python -B scripts/check_health.py
python -B scripts/check_licenses.py --scan-env --requirements dev/requirements-verify.txt
python -B scripts/check_repo_hygiene.py
python -B scripts/prepare_release.py --check
python -B scripts/gen_gateway_contracts.py --check
python -B scripts/prompt_surface.py check
python -B scripts/refresh_api_registry.py --check
```

Mocks are for unit tests. They are not production proof for routing,
authority, effects, attachments, identity, or recovery.

## Code quality, sizing & licensing rules

- **800-line file limit:** Keep every new or edited source file `<= 800` lines
  (enforced by `scripts/check_health.py` JH009). Split cohesive helper modules
  rather than adding waivers.
- **Zero dead code:** Every new script or module must be wired into CI,
  `./jaeger verify`, or runtime entrypoints and exercised by automated tests.
- **License consistency:** All first-party Python packages (`pyproject.toml`)
  and workspace npm packages (`package.json`) must declare `Apache-2.0`.
  Third-party dependencies are checked offline by `scripts/check_licenses.py`;
  AGPL, GPL, and unlicensed dependencies are blocked. Any reused permissive
  third-party code must be attributed in `NOTICE` and `THIRD_PARTY_NOTICES.md`.

## Architecture rules

```text
MODEL != AGENT
SESSION != AGENT
CLIENT != AGENT
PROPOSED ACTION != AUTHORIZED ACTION
TOOL SUCCESS != VERIFIED SUCCESS
ONE FACT = ONE AUTHORITATIVE OWNER
```

- Gateway is the control plane. EntityRuntime owns execution.
- WebUI must not open Gateway SQLite (only `frontend/nexus/src/gateway/` talks
  to the backend).
- `jaeger-agent` must not import `jaeger_ai` implementation internals.
- Fail closed on Authority, routing, persistence, approvals, and recovery.
- Do not silently `except Exception: pass` on those paths.

## Adding an extension

Use public contracts. Do not edit `EntityRuntime` to add a skill, provider,
or device adapter.

```bash
jaeger capability validate path/to/package
jaeger provider doctor
jaeger device inspect
```

Details: [docs/EXTENSION_GUIDE.md](docs/EXTENSION_GUIDE.md).

## Pull requests

- One coherent change per PR / commit series.
- Include tests at the tier the change actually affects.
- Confirm `./jaeger verify ci` passes with zero untracked cache junk.
