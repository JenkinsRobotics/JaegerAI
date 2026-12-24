# JaegerAI Structured Verification Receipt Schema (`jaeger-verification-receipt/v1`)

> **Authority:** Enforced programmatically by `scripts/readiness_receipts.py` and `scripts/score_readiness.py` on every readiness score run and in CI via `tests/test_master_requirements_registry.py`.

## 1. Anti-Inflation Governance & 7-Level Evidence-Tier Rule

Prose claims in `runtime_verification` are **never sufficient** to grant `live_verified` (85) or `sustained_proven` (100) credit in `docs/requirements/master_registry.json`. Equally important: **a SHA-256 checksum establishes artifact integrity, not independent proof across evidence tiers.**

Every verification receipt MUST declare one of the exact 7 `evidence_tier` values below, and the readiness scorer enforces mathematical caps per tier:

| # | `evidence_tier` | What It Proves | Max `maturity_impl` Credit | Max `maturity_ops` Credit | Scope & Extra Constraints |
|---:|---|---|---|---|---|
| 1 | `synthetic_fixture` | Synthetic fixtures, mocks, or canned payload tests | `integration_tested` (70) | `unit_tested` (55) | **Rejected** for `live_verified` (impl or ops) |
| 2 | `direct_module` | Direct Python/TS module tests without live Gateway wiring | `integration_tested` (70) | `unit_tested` (55) | **Rejected** for `live_verified` (impl or ops) |
| 3 | `gateway_api_integration` | Real isolated Gateway HTTP/WS + SQLite WAL probes without a live conversational model | `live_verified` (85) | `integration_tested` (70) | Verifies backend wiring (`impl=85`), but **rejected** for `maturity_ops="live_verified"` |
| 4 | `conversational_model_execution` | Live conversational model execution end-to-end (real LLM turns, tool calls, compaction) | `live_verified` (85) | `live_verified` (85) | **Software/agent capabilities ONLY** — **rejected** for `qualification_track == "physical_droid"` or requirements tagged `requires_external_verification` / `requires_physical_verification` |
| 5 | `real_external_integration` | Real external provider, channel, desktop TCC/browser, or physical hardware HIL bench execution | `live_verified` (85) | `live_verified` (85) | For `physical_droid`, ALSO requires `environment_class in {"physical_hardware_hil", "live_production", "owner_pilot"}` |
| 6 | `production_verification` | Live production Gateway soak, routing, and runtime telemetry verification | `live_verified` (85) | `live_verified` (85) | Cannot award `sustained_proven` (100) without owner acceptance tier |
| 7 | `owner_acceptance` | Owner-executed pilot / 7-day daily-driver sign-off | `sustained_proven` (100) | `sustained_proven` (100) | **ALSO requires** `owner_acceptance == "accepted"` on BOTH requirement and receipt AND `environment_class in {"live_production", "physical_hardware_hil", "owner_pilot"}` |

### Enforced Gate Summary
- **`maturity_impl == "live_verified"` (85):** Requires `>= 1` linked, integrity-valid receipt with `outcome == "pass"` and `evidence_tier in {"gateway_api_integration", "conversational_model_execution", "real_external_integration", "production_verification", "owner_acceptance"}`.
- **`maturity_ops == "live_verified"` (85) — software tracks:** Requires `>= 1` linked, integrity-valid passing receipt with `evidence_tier in {"conversational_model_execution", "real_external_integration", "production_verification", "owner_acceptance"}`. Receipts at `gateway_api_integration`, `direct_module`, or `synthetic_fixture` are **strictly rejected** even with valid SHA-256 checksums.
- **`maturity_ops == "live_verified"` (85) — `physical_droid` track:** Even `conversational_model_execution` is **strictly rejected**. Requires `>= 1` passing receipt with `evidence_tier in {"real_external_integration", "production_verification", "owner_acceptance"}` **AND** `environment_class in {"physical_hardware_hil", "live_production", "owner_pilot"}`.
- **`maturity_ops == "live_verified"` (85) — external-tagged requirements:** Requirements setting `requires_external_verification: true` (or `requires_physical_verification: true` or `verification_tags` containing `"external"` / `"physical"`) require `evidence_tier in {"real_external_integration", "production_verification", "owner_acceptance"}`.
- **`sustained_proven` (100) gate:** Requires **all** of:
  1. Requirement `owner_acceptance == "accepted"`,
  2. At least one valid linked receipt with `outcome == "pass"`, `evidence_tier == "owner_acceptance"`, and `owner_acceptance == "accepted"`,
  3. Receipt `environment_class` in `{"live_production", "physical_hardware_hil", "owner_pilot"}`.
- **Partial/fail receipts:** Receipts with `outcome == "partial"` or `"fail"` may be linked for honest provenance tracking on `integration_tested` (70) or lower items, but are **strictly rejected** for `live_verified` or `sustained_proven`.

## 2. File Location & Naming

- Directory: `docs/evidence/receipts/`
- Filename: `<receipt_id>.json`
- Path in `master_registry.json`: repo-relative POSIX path `docs/evidence/receipts/<receipt_id>.json` (no `..`, no absolute paths, no duplicate entries).
- `receipt_id` MUST match the filename stem (`Path(path).stem`) and MUST be unique across all receipts.

## 3. Required JSON Fields (`schema: "jaeger-verification-receipt/v1"`)

| Field | Type | Validation Rule |
|---|---|---|
| `schema` | `string` | MUST equal `"jaeger-verification-receipt/v1"`. |
| `receipt_id` | `string` | Unique identifier matching filename stem (`^[A-Za-z0-9][A-Za-z0-9._-]{1,127}$`). |
| `requirement_ids` | `list[string]` | Non-empty list of requirement IDs verified by this receipt. Validator verifies each linking requirement's `id` is present in `requirement_ids`. |
| `outcome` | `string` | One of `"pass"`, `"partial"`, `"fail"`. Only `"pass"` satisfies `live_verified` / `sustained_proven`. |
| `evidence_tier` | `string` | **REQUIRED.** One of `"synthetic_fixture"`, `"direct_module"`, `"gateway_api_integration"`, `"conversational_model_execution"`, `"real_external_integration"`, `"production_verification"`, `"owner_acceptance"`. |
| `test_identity` | `string` | Exact non-empty test, script, or qualification harness identifier. |
| `methodology` | `string` | Non-empty description of how the verification was executed and graded. |
| `git_commit` | `string` | Exact git commit SHA tested (`7`–`40` hex characters). |
| `runtime_build_id` | `string` | Non-empty runtime/build identifier (e.g., Gateway version, commit, PID/port, model). |
| `executed_utc` | `string` | Valid ISO-8601 UTC timestamp (e.g., `"2026-12-24T21:32:08Z"` or `"+00:00"` offset). |
| `environment_class` | `string` | One of `"isolated_runtime"`, `"live_production"`, `"physical_hardware_hil"`, `"owner_pilot"`, `"ci_clean_runner"`. |
| `artifact_refs` | `list[object]` | Non-empty list of `{path, sha256, kind}` objects (see Section 4). |
| `integrity_sha256` | `string` | Lowercase 64-hex SHA-256 digest of the canonical receipt JSON excluding `integrity_sha256` (see Section 5). |
| `remaining_limitations` | `list[string]` | List of non-empty strings honestly disclosing open gaps, unrun scenarios, or boundaries. |
| `owner_acceptance` | `string` | One of `"pending"`, `"accepted"`, `"rejected"`. Must be `"accepted"` for `sustained_proven`. |

## 4. Artifact Integrity Rules (`artifact_refs`)

Each element of `artifact_refs` is an object `{"path": "<str>", "sha256": "<64-hex>", "kind": "<str>"}`:

1. **Repo-relative artifacts** (paths not starting with `/` or `~`, with no `..` traversal):
   - File **MUST** exist on disk under the repository root.
   - Validator recomputes `SHA-256(file_bytes)` on every run and **rejects** any mismatch.
   - Reference immutable evidence artifacts (qualification checklists, frozen ledgers, sanitized evidence files) rather than mutable source scripts so routine refactors do not invalidate historical evidence.
2. **External / local host snapshots** (paths starting with `/` or `~`, such as `~/.jaeger/benchmarks/...`):
   - `sha256` **MUST** be a valid 64-hex SHA-256 digest captured from the real artifact when the receipt was signed.
   - `kind` **MUST** be explicitly set to `"external_snapshot"` so clean CI runners distinguish local host evidence from tracked repo artifacts.
   - Every receipt also carries a recomputed `integrity_sha256` self-hash, ensuring zero post-hoc tampering even when external files are not present on a clean CI runner.

## 5. Canonical `integrity_sha256` Calculation

To prevent manual tampering with receipt fields (`outcome`, `evidence_tier`, `requirement_ids`, `owner_acceptance`, `artifact_refs`, etc.):

```python
body = {k: v for k, v in payload.items() if k != "integrity_sha256"}
canonical = json.dumps(
    body,
    sort_keys=True,
    separators=(",", ":"),
    ensure_ascii=False,
).encode("utf-8")
integrity_sha256 = hashlib.sha256(canonical).hexdigest()
```

## 6. Emitting Signed Receipts from Qualification Harnesses

Wave 3 and Wave 4 qualification scripts should emit receipts through `scripts/readiness_receipts.py:write_signed_receipt(path, payload)`:

```python
from pathlib import Path
from readiness_receipts import write_signed_receipt

write_signed_receipt(
    Path("docs/evidence/receipts/rcpt_wave3_example.json"),
    {
        "requirement_ids": ["A-03"],
        "outcome": "pass",
        "evidence_tier": "conversational_model_execution",
        "test_identity": "scripts/run_omlx_governor_soak.py",
        "methodology": "Live conversational turns against local oMLX under 32 GB ResourceGovernor pressure.",
        "git_commit": "25dc30f0c",
        "runtime_build_id": "jaeger-gateway-0.0.9-dev@25dc30f0c",
        "executed_utc": "2026-12-25T10:00:00Z",
        "environment_class": "isolated_runtime",
        "artifact_refs": [
            {"path": "~/.jaeger/benchmarks/omlx_soak/report.json", "kind": "external_snapshot"},
        ],
        "remaining_limitations": ["Owner live production soak pending."],
        "owner_acceptance": "pending",
    },
)
```

`write_signed_receipt()` automatically computes real SHA-256 digests for repo-relative files and existing local external files, computes `integrity_sha256`, validates the full receipt (including `evidence_tier`) against `jaeger-verification-receipt/v1`, and writes deterministic JSON to disk.
