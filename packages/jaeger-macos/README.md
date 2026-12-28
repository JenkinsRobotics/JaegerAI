# jaeger-macos

## What it owns

Pure macOS OS adapter library: cross-process AppleEvents serializer, Mail.app/PIM AppleScript builders, iMessage typedstream/send helpers, and TCC diagnostics.

## Key entrypoints

- `src/jaeger_macos/__init__.py`: package exports.
- `src/jaeger_macos/appleevents.py`
- `src/jaeger_macos/computer_use.py`
- `src/jaeger_macos/mail.py`
- `src/jaeger_macos/tcc.py`
- `src/jaeger_macos/mail_steward/`
- `tests/`: package unit tests.
- `pyproject.toml`: package metadata and declared dependencies.

## Public API

Exported from `jaeger_macos` (`__all__`, 71 names): `ComputerUseController`.

## Dependencies and boundaries

- Declared sibling packages (`pyproject.toml`): `jaeger-contracts`.
- Declared external packages: `pyobjc-framework-EventKit`.
- Sibling packages imported in source: none.
- Must not import `jaeger_ai`, `jaeger_agent` or `jaeger_os` (`dev/tests/test_package_layering.py`).
- Do not import `jaeger_gateway`; the Gateway wires this package in.
- Package map and edit rules: root `ARCHITECTURE.md`.
