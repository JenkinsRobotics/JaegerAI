# Architecture decision records

Short records of the major decisions behind Jaeger's architecture: what was decided, why, when (where a source gives a date), and where it shows in the code. Records follow [the template](template.md).

| ADR | Decision | Status | Date |
| --- | --- | --- | --- |
| [0001](0001-one-stack-zero-hermes-runtime-dependency.md) | One stack with zero Hermes runtime dependency | Accepted | 2026-10-17 / 2026-11-25 |
| [0002](0002-package-layering-and-contracts-ports.md) | Package layering and `jaeger-contracts` ports | Accepted | 2026-11-23 to 2026-11-25 |
| [0003](0003-donor-first-reuse-with-license-credits.md) | Donor-first reuse with license credits | Accepted | 2026-10-17 |
| [0004](0004-cloud-default-models-local-router.md) | Cloud-default models with a local router and local MLX/oMLX | Accepted, later change | 2026-10-16 to 2026-12-19 |
| [0005](0005-single-source-of-truth-for-live-work.md) | Single source of truth for live work | Accepted | 2026-12-28 |
| [0006](0006-isolated-clone-verified-lane-integration.md) | Isolated-clone, verified-lane integration | Accepted as working practice | 2026-12-28 |
| [0007](0007-simulate-first-hardware.md) | Simulate-first hardware | Accepted in code | decision date not recorded; code evidence 2026-11-25 |
| [0008](0008-camera-frames-stay-local.md) | Camera frames stay local | Accepted as a trust goal | decision date not recorded; documented 2026-10-26 |

Dates come from the scope doc, git history and handoffs. "Date not recorded" means no checked source gives one.

To add a record, copy [template.md](template.md) to the next number, fill it in, and add a row here.

See also: [docs index](../README.md) · [module guides](../modules/README.md) · [architecture specification](../architecture/ARCHITECTURE.md).
