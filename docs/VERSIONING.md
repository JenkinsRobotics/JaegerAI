# JaegerAI versioning

The current release candidate is **0.0.9**. The previous local beta is 0.0.8. All versions below 1.0.0 are beta.

## Scheme: 0.MINOR.PATCH

- **MINOR** goes up for each planned beta release (a phase of the roadmap).
- **PATCH** goes up for fixes and small changes between planned releases, for example 0.1.1, 0.1.2.
- **1.0.0** marks exit from beta. JaegerAI owns its Gateway and can work alongside separately installed agents.
- Tags are vMAJOR.MINOR.PATCH, for example v0.0.8, v0.1.0.

## Release map

| Version | Contents |
|---|---|
| 0.0.8 | Previous beta (local). Mac workbench and Gateway. |
| 0.0.9 | Full engineering parity & hardening release on `0.0.9-dev`: reconcile all 803 API doors in `docs/api/`, resolve all 106 `JR-STUB`s, migrate Nexus WebUI to `jaeger-design-tokens`, qualify cloud-first hybrid intelligence on 32 GB RAM, prove unmodified Hermes iOS app + signed Mac installer, and decouple Gateway add-ons. See [docs/ROADMAP.md](ROADMAP.md). |
| 0.1.0 | Independent multi-user daily-driver beta ("a better Hermes Agent that works as marketed"): zero Hermes runtime dependence, all 803 APIs reconciled and verified, working iOS + WebUI + Mac shells, clean onboarding for multiple users. |
| 0.2.0 | Expanded trust/control, multi-provider subscription failover, and hardened autonomous assistant workflows. |
| 0.3.0 | Full multi-surface presence, voice/vision promotion past experimental soak, and robotics/field add-on packs. |
| 0.4.0 and later | Ecosystem expansion and further betas until the 1.0.0 bar is met. |
| 1.0.0 | Out of beta. General availability standalone platform. |

The authoritative `0.0.9` → `0.1.0` roadmap lives in [docs/ROADMAP.md](ROADMAP.md) and the 803-API registry lives in [docs/api/README.md](api/README.md).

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
