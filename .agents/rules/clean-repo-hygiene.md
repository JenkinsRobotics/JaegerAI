# Clean Repository & Zero In-Repo State Doctrine

## Mandatory Rules for All Agents Working on JaegerAI

1. **NEVER generate runtime state, logs, or databases in the repository tree:**
   - All runtime databases, instances, session transcripts, and logs MUST go to `~/.jaeger/` (or explicit `$JAEGER_STATE_DIR`).
   - Never write to `<repo>/.jaeger_ai` or `<repo>/.jaeger_agent`.
   - Always resolve canonical state paths consistently so Gateway, Nexus, and Studio never split-brain across temp directories.

2. **NEVER build virtualenvs or caches in the repository root:**
   - The Python virtual environment lives at `~/.jaeger/venv` (override via `JAEGER_VENV`). Never create `.venv` in the repo root.
   - UI production builds live outside the repo at `~/.cache/jaeger/...`.
   - Bytecode generation is disabled (`PYTHONDONTWRITEBYTECODE=1`) or externalized (`PYTHONPYCACHEPREFIX=~/.cache/jaeger/pycache`).
   - Pytest runs with `-p no:cacheprovider`. Never leave `__pycache__`, `.pytest_cache`, or `.ruff_cache` in the repo.

3. **NEVER apply cosmetic workarounds or band-aids:**
   - Do NOT create `.vscode/settings.json` or `.gitignore` rules to mask files that the code is generating.
   - Always trace to the architectural producer and eliminate the in-repo write directly in source code.

4. **Continuous CI Verification:**
   - All changes must pass `dev/tests/test_ci_hygiene.py`, `dev/tests/test_package_layering.py`, `dev/tests/test_personal_data_hygiene.py`, `dev/tests/test_architecture_fitness.py`, and `./jaeger verify --evals`.
