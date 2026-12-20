# JaegerAI 0.0.9 — Provider Qualification Matrix

**Policy:** JaegerAI is **provider-neutral** and **cloud-by-default** for reasoning, conversation, planning, coding, and research. Local Apple Silicon models (`oMLX`) handle sensory/perception and lightweight local processing. **No provider receives commercial preference or mandatory placement**, and **API keys are never presented as an included subscription benefit**.

> **Qualification rule:** A connection only moves to `Qualified (Live)` after interactive sign-in, token renewal, revocation, real streaming inference, and tool execution pass on an isolated account. Automated API contract tests verify the Gateway lifecycle (`POST/GET/DELETE /v1/intelligence/connections`, `POST /v1/intelligence/connections/{id}/qualify`, and `IntelligenceUsageManager` atomic reservation/failover), but do **not** substitute for live OAuth account qualification.

---

## Provider Support & Qualification Status

| Connection | Billing Mode | Auth Mechanism | Contract & Policy Status (Automated) | Live Account Qualification (External) | Notes & Known Limits |
|---|---|---|---|---|---|
| **ChatGPT (OpenAI)** | `subscription` | OpenAI Sign-In with ChatGPT (documented open-source token sharing) | **Verified** (`routes_intelligence.py`, `test_intelligence_management.py`) | **Blocked — requires interactive user OAuth trial** | Subject to OpenAI preview request/tool limitations; never auto-converts to paid OpenAI API keys. |
| **Grok (xAI)** | `subscription` | xAI OAuth (`SuperGrok` / `Premium+`) | **Verified** | **Blocked — requires fresh-account qualification** | Observed working on developer's personal Mac Studio (`xai-oauth`, `91.0% remaining` during dev); needs clean-account sign-in/renewal/revocation evidence. |
| **Gemini (Google)** | `subscription` | Google OAuth (Google AI / Gemini subscription) | **Verified** | **Blocked — requires fresh-account qualification** | Developer's Google AI Ultra quota hit `0.0% remaining` during Dec 19 testing; exhaustion suspension & failover verified in unit simulation. |
| **Claude (Anthropic)** | `subscription` | Anthropic / Claude OAuth | **Verified** | **Blocked — expired local OAuth (`invalid_grant`)** | Currently excluded/expired on developer machine; must pass clean OAuth sign-in, renewal, and tool-use verification before being listed as Qualified in onboarding. |
| **Optional API Keys** (OpenAI / Anthropic / Google / xAI / OpenRouter / Custom) | `metered_api` | Secret vault / macOS Keychain | **Verified** (disabled by default; hard cap enforced) | **Partial** | **Metered spending defaults to OFF (`metered_spending_enabled: false`)**. Explicit opt-in + USD budget required. Subscription failover **never** crosses into `metered_api`. |
| **oMLX (Local Apple Silicon)** | `local` | Loopback HTTP (`127.0.0.1:8000/v1`, `OMLX_API_KEY`) | **Verified** | **Verified (Local perception / lightweight only)** | Pinned pair `gemma-4-e4b-it-4bit` + `LFM3-Omni-2B-MLX-4bit` (~6.2 GB RAM). Heavy `Qwen4-35B-A3B-oQ3e-mtp` on-demand only (`max_heavy_resident_models: 1`). Not promoted to default main reasoning role. |

---

## Usage & Spending Enforcement Guarantees (Verified in `tests/test_intelligence_management.py`)

1. **Account-level tracking across profiles:** Shared `IntelligenceUsageManager` tracks allowances, spend, quota windows, and exhaustion state across all Jaeger profiles, background tasks, and workers.
2. **Atomic pre-dispatch reservation:** Verified under 8 concurrent threads attempting to reserve against a constrained budget — zero over-commitments.
3. **36-exhaustion regression prevention:** Reproduces the 36 confirmed exhausted-allowance failures observed in Hermes history; upon exhaustion, Jaeger immediately suspends the exhausted account (`suspended_until`), stops repeat requests against it, and fails over strictly to another eligible `subscription` connection.
4. **Zero silent conversion to metered API:** Even when all subscriptions are exhausted, Jaeger refuses to fall back to `metered_api` unless the user explicitly enables metered spending and configures a spending cap.
5. **Fail-closed authorization:** Guest/unauthenticated requests to `/v1/intelligence/*` return `403 Forbidden`.
