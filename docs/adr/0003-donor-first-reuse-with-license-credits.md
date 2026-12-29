# 0003. Donor-first reuse with license credits

- **Status:** Accepted
- **Date:** 2026-10-17 (AetherStudio donor and NOTICE credit confirmed by Matthew, 1:21 PM PT, per the scope doc §6).
- **Sources:** scope doc §1 ("Copy standard framework designs; only diverge for a stated reason") and §6; root [`NOTICE`](../../NOTICE); [`THIRD_PARTY_NOTICES.md`](../../THIRD_PARTY_NOTICES.md).

## Context

Jaeger reuses proven designs and code instead of rewriting them. Reused work comes from other projects with their own licenses and authors, so reuse must be traceable and credited.

## Decision

Prefer donor code and standard designs first. Reuse only permissively licensed work (MIT or Apache-2.0 compatible), adapt it into Jaeger's packages, and credit each donor with its license. AetherStudio code and assets are credited to "Jonathan Jenkins and Jenkins Robotics" under Apache-2.0, pinned to commit `ece0209`.

## Consequences

- `NOTICE` and `THIRD_PARTY_NOTICES.md` list donors, licenses and the adapted scope; full license texts live in [`licenses/`](../../licenses/).
- New reuse must add its credit in the same change.
- Donor mapping for autonomy work is recorded in [`docs/architecture/ARCHITECTURE.md`](../architecture/ARCHITECTURE.md) §5.

## Evidence in the code

- [`packages/jaeger-design-tokens/`](../../packages/jaeger-design-tokens/) (AetherStudio token structure)
- [`packages/jaeger-worldview/PROVENANCE.md`](../../packages/jaeger-worldview/PROVENANCE.md)
