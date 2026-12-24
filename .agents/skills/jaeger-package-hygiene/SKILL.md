---
name: jaeger-package-hygiene
version: "1.0.0"
author: "JaegerAI"
license: "MIT"
description: "Audit Jaeger packages for layering and import bugs."
metadata:
  hermes:
    tags: [packages, layering, imports, ast, python, qa, jaeger]
    related_skills: [jaeger-tool-forge, jaeger-product-engineering]
---

# Jaeger Standalone Package Hygiene Auditor

Automatically inspects every standalone package under `packages/jaeger-*` using Python AST scanning and isolated subprocess imports to catch Golden Rule #2 layering violations (`jaeger_ai`, `jaeger_agent`, `jaeger_os`), broken test imports, and pytest module basename collisions.

## When to Use

- Before shipping or modifying any package under `packages/jaeger-*`.
- When diagnosing `ModuleNotFoundError` or pytest collection collisions in standalone packages (such as `jaeger-kokoro-tts` or `jaeger-whisper-stt`).
- As a pre-PR check to guarantee strict package layering.

---

## Quick-Start Command

```bash
~/.jaeger/venv/bin/python <SKILL_DIR>/scripts/audit_packages.py \
  --out /tmp/jaeger-package-hygiene \
  --self-test
```

Pass `--fail-on-violation` in CI to exit non-zero if any standalone `src/` or `tests/` violation is detected.

## What It Checks

1. **Forbidden Layering Imports (AST):** Scans every `.py` file under `packages/jaeger-*` for `import` / `from ... import` targeting `jaeger_ai`, `jaeger_agent`, or `jaeger_os` (separating production code vs test code).
2. **Isolated Standalone Import Probe:** Imports every package's primary module in a clean subprocess to surface missing dependencies or runtime import errors.
3. **Pytest Basename Collisions:** Flags duplicate `test_*.py` filenames across sibling packages without `__init__.py` isolation that cause `import file mismatch` errors during combined `pytest` runs.
