# Memory, skills and knowledge

Persistent memory, skill playbooks and the YouTube knowledge base.

[Module index](README.md) · [Docs index](../README.md)

## `jaeger-memory`

**What it does.** SQLite memory, learning store, compaction, knowledge and intake.

**Key entry points and files.**

- [`packages/jaeger-memory/src/jaeger_memory/__init__.py`](../../packages/jaeger-memory/src/jaeger_memory/__init__.py)
- [`packages/jaeger-memory/src/jaeger_memory/store.py`](../../packages/jaeger-memory/src/jaeger_memory/store.py)
- [`packages/jaeger-memory/src/jaeger_memory/learning.py`](../../packages/jaeger-memory/src/jaeger_memory/learning.py)
- [`packages/jaeger-memory/README.md`](../../packages/jaeger-memory/README.md): package README.

**How it connects.** Persists memory under the ~/.jaeger state root; supplies context to turns.

**How to test it.** From the repository root:

```bash
~/.jaeger/venv/bin/python -B -m pytest --import-mode=importlib packages/jaeger-memory/tests
```

## `jaeger-skills`

**What it does.** Skill parsing, store, index, retrieval and guards.

**Key entry points and files.**

- [`packages/jaeger-skills/src/jaeger_skills/__init__.py`](../../packages/jaeger-skills/src/jaeger_skills/__init__.py)
- [`packages/jaeger-skills/src/jaeger_skills/store.py`](../../packages/jaeger-skills/src/jaeger_skills/store.py)
- [`packages/jaeger-skills/src/jaeger_skills/retrieval.py`](../../packages/jaeger-skills/src/jaeger_skills/retrieval.py)
- [`packages/jaeger-skills/README.md`](../../packages/jaeger-skills/README.md): package README.

**How it connects.** Loads SKILL.md playbooks from skills/ and the state directory; ./jaeger skills lists them.

**How to test it.** From the repository root:

```bash
~/.jaeger/venv/bin/python -B -m pytest --import-mode=importlib packages/jaeger-skills/tests
```

## `jaeger-youtube`

**What it does.** YouTube playlist knowledge base, research packs and studio.

**Key entry points and files.**

- [`packages/jaeger-youtube/src/jaeger_youtube/__init__.py`](../../packages/jaeger-youtube/src/jaeger_youtube/__init__.py)
- [`packages/jaeger-youtube/src/jaeger_youtube/playlist_kb.py`](../../packages/jaeger-youtube/src/jaeger_youtube/playlist_kb.py)
- [`packages/jaeger-youtube/src/jaeger_youtube/studio.py`](../../packages/jaeger-youtube/src/jaeger_youtube/studio.py)
- [`packages/jaeger-youtube/README.md`](../../packages/jaeger-youtube/README.md): package README.

**How it connects.** Optional knowledge domain; publishing needs owner approval.

**How to test it.** From the repository root:

```bash
~/.jaeger/venv/bin/python -B -m pytest --import-mode=importlib packages/jaeger-youtube/tests
```

Layering rule: standalone packages never import `jaeger_ai`, `jaeger_agent` or `jaeger_os`, enforced by [`dev/tests/test_package_layering.py`](../../dev/tests/test_package_layering.py). See [ADR 0002](../adr/0002-package-layering-and-contracts-ports.md).
