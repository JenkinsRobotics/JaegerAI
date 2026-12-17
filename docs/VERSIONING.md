# JaegerAI versioning

Matthew renamed JaegerAI versioning to the 0.0.x format on 2026-12-16. The current local version is **0.0.8**. Later the same day he corrected the scheme to **0.MINOR.PATCH**, so both the middle and last numbers are used. Everything before 1.0.0 is beta.

## Scheme: 0.MINOR.PATCH

- **MINOR** goes up for each planned beta release (a phase of the roadmap).
- **PATCH** goes up for fixes and small changes between planned releases, for example 0.1.1, 0.1.2.
- **1.0.0** is the out-of-beta release: JaegerAI is the single stack, replacing Grok Bot and Hermes Agent, with no runtime dependency on Hermes.
- Tags are vMAJOR.MINOR.PATCH, for example v0.0.8, v0.1.0.

## Release map

| Version | Contents |
|---|---|
| 0.0.8 | Current beta (local). Mac workbench and Gateway. |
| 0.0.9 | Matthew's Hermes 0.0.9 plan (~/GitHub/jaeger-0.0.9: the modular line built from a Hermes Agent v1.0.3 snapshot, tracker in blueprint/TRACKER.md) **plus** Phase 0 cleanup from the parity plan: C1 modes to Chat / Agent / Plan, C2 retire group rooms, C3 free/local web search and paid-key audit, C4 sever Hermes runtime references, C5 single menu bar icon. |
| 0.1.0 | Phase 1: core runtime, modes, subagents, memory and tasks, plus Slice 1 (modular core, online and signal-dark). |
| 0.2.0 | Phase 2: trust and control (vault, approvals, drafts, routines), plus Slice 4 (assistant and automator). |
| 0.3.0 | Phase 3: surfaces and presence, plus Slice 5 (interface layer) and Slice 3 (field intel). |
| 0.4.0 | Phase 4: ecosystem and net-new, plus Slice 2 (health and vitals). |
| 0.5.0 and later | Further betas as needed until the 1.0.0 bar is met. |
| 1.0.0 | Out of beta. Replaces Grok Bot and Hermes. |

The phase and slice contents are defined in ~/Documents/Jaeger-Handoffs/workforce/parity/parity-map.md (sections 2, 4 and 5).

## Where the version lives

- jaeger_ai/__init__.py, __version__: the product version (currently 0.0.8).
- The root pyproject.toml reads it dynamically (version = { attr = "jaeger_ai.__version__" }).
- The macOS app bundle gets CFBundleShortVersionString from __version__ (jaeger_ai/macos_app.py).
- CHANGELOG.md has the "0.0.8 beta" section at the top.
- Not product versions, left as they are: the per-package versions in packages/*/pyproject.toml (0.1.0), frontend/nexus/package.json (0.1.0), the bundled jaeger-kokoro-tts (0.13.0) and jaeger-whisper-stt (0.14.0) package versions, and the legacy chassis manifest docs/manifests/jaeger.toml (0.12.0).

## How to bump

1. Edit __version__ in jaeger_ai/__init__.py.
2. Add a CHANGELOG.md section for the new version above the previous one.
3. Run scripts/audit-guard.py and the release's proof tests (below).
4. Commit, git pull --rebase, push normally (never force).
5. Tag vX.Y.Z on the released commit. Create a GitHub release only when the release is cut.

## Release rule

A release is cut only when its proof tests pass **for real**: real runs against the real Gateway, models and app, not simulated or mocked runs. The release notes say which checks were real and which were simulated, the commit hash, and any remaining items.

## Legacy versions

Before the renumbering the project used 0.9.x to 0.14.0 tags and a 1.0.x changelog line (1.0.0 to 1.0.8, Nov 27 to Dec 9, 2026). Commit 0394cde4a (Dec 10, 2026) re-baselined the beta to 0.0.8.

Nothing was deleted. All legacy tags are kept, locally and on origin. On 2026-12-16 the only GitHub release, v0.13.0, was retitled with the prefix "Legacy (pre-0.0.x renumbering)" and marked as a pre-release, so it is no longer shown as Latest. Legacy tags include 0.9.0 to 0.9.6, 0.10.0, 0.11.0, 0.12.0, 0.13.0, 0.13.1, v0.13.0 and the archive/* tags. The current tag is v0.0.8.
