# JaegerAI 0.0.9 — Marketing Claims Matrix

Every public promise in `README.md`, `RELEASE-NOTES.md`, and `docs/website/index.html` must map directly to verified behavior or an explicit, honest beta/experimental qualification.

---

| Public Claim / Pillar | Where Shown | Backing Implementation | Verification Status | Caveats & Publication Gate |
|---|---|---|---|---|
| **"Bring your own intelligence. JaegerAI handles the rest."** | Website hero, `README.md` | Provider-neutral `IntelligenceUsageManager`, `/v1/intelligence/*`, cloud-by-default routing | **Automated Verified** (`test_intelligence_management.py`) | Never claim universal subscription compatibility; display only qualified connections in onboarding. |
| **Guided double-click Mac installer (no manual terminal setup)** | Website, `README.md`, `RELEASE-NOTES.md` | `Install Jaeger AI.command`, `JaegerAI.app` inside `JaegerAI-0.0.9-macOS-AppleSilicon.zip` | **Artifact Verified** (`codesign --verify --deep --strict`, POSIX `+x`, `zsh -n`); **Clean-Mac Trial Pending** | Requires Apple Developer ID notarization or explicit documentation of macOS Gatekeeper prompt before general launch. |
| **Use your existing AI subscription (ChatGPT, Grok, Gemini, Claude) without silent API charges** | Website, `README.md` | `/v1/intelligence/connections`, `metered_spending_enabled: false` default, subscription-only failover | **Automated Verified** (36-exhaustion + no-metered-conversion tests); **Live OAuth Trial Pending** | Must list only providers that pass live clean-account qualification before publishing public launch copy. |
| **Automatic usage, budget, and context management** | Website, `README.md` | `IntelligenceUsageManager` atomic reservations, `explain_model_route`, `plan_context_budget` | **Automated Verified** (`test_intelligence_management.py`) | Provider-exact quota windows shown when available; local estimates clearly labeled. |
| **One continuous assistant across Mac and iPhone (official Hermes Agent iPhone app)** | Website, `README.md`, `RELEASE-NOTES.md` | `routes_hermes_iphone_bridge.py`, `routes_hermes_mobile.py` (device expiration/revocation + Wi-Fi/Tailscale Serve guide) | **Live Tailscale HTTP Smoke Verified**; **Physical iPhone Wi-Fi + Cellular Trial Pending (Release Blocker)** | Do **not** remove beta/blocker caveat until physical iPhone Wi-Fi + cellular sign-in, streaming, approvals, and persistence pass. |
| **Local Apple Silicon camera, audio & perception with privacy controls** | Website, `README.md` | `routes_perception_controls.py` (`/v1/perception/policy`), `oMLX` integration | **Automated Verified** (`test_perception_and_mobile.py`) | Camera and mic default to OFF; raw media stays local by default; continuous perception, Watch Along, speaker ID, and duplex voice labeled **Experimental**. |
| **Built-in guided onboarding & 6 real workflows** | Website, `README.md` | `/v1/onboarding/readiness`, `/v1/onboarding/lessons` (Organize files, Plan day, Research, Create doc, Work with me, Connect phone) | **Automated Verified** (`test_intelligence_management.py`); **Fresh-User Walkthrough Pending** | Readiness checks actual connection + hardware status; name alone never completes onboarding. |
| **Open-source with transparent attribution** | `README.md`, `THIRD_PARTY_NOTICES.md`, `NOTICE`, `LICENSE` | Preserved across `JaegerAI-0.0.9-macOS-AppleSilicon.zip` and `jaeger-core-0.0.9.zip` | **Verified** | Preserves Nous Research / Hermes Agent MIT notices and all third-party attributions. |

---

## Prohibited Claims (Explicitly Excluded from Public Copy)
- No unverified speed or benchmark superiority claims over competitors.
- No "unlimited usage" or "guaranteed cost savings" claims.
- No representation of API-key connections as included subscription benefits.
- No claim that Experimental features (continuous perception, Watch Along, speaker/person ID, full-duplex voice) are production-ready.
- No live social media posts published without separate release-owner authorization.
