# JaegerAI documentation

The current product definition is [`PRODUCT.md`](PRODUCT.md). Read it before
starting release-path work or writing another plan. The stack is in
[`STACK.md`](STACK.md), on-device trust in [`TRUST.md`](TRUST.md), and the
proactive / world-model paper library in `research/README.md`.

Operator instructions live in the root [README](../README.md); contributor workflow lives in
[CONTRIBUTING.md](../CONTRIBUTING.md).

## Start here

- [Getting started](getting-started.md): install, first run, the Mac app, the WebUI and verification.
- [Module guides](modules/README.md): one guide per domain, covering all 40 packages.
- [Architecture decision records](adr/README.md): the major decisions, with dates and sources.
- [Methods adopted](architecture/METHODS-ADOPTED.md): methods taken from higher-scoring products, by rubric aspect.

## Current documents

| Document | Classification | Purpose |
| --- | --- | --- |
| [ROADMAP.md](ROADMAP.md) | CURRENT AUTHORITATIVE | Master `0.0.9` → `0.1.0` roadmap, JMA 16-domain architecture, and graduation bar |
| [api/README.md](api/README.md) | CURRENT AUTHORITATIVE | Complete 803-API structure, domain/package ownership (`api/domains.md`), and 55 work packets |
| [release-0.0.9/PRODUCT_SCOPE.md](release-0.0.9/PRODUCT_SCOPE.md) | CURRENT AUTHORITATIVE | `0.0.9` identity contract and beta blockers (`B1`–`B5`) |
| [PRODUCT.md](PRODUCT.md) | CURRENT AUTHORITATIVE | Product definition: standalone intelligence, companion + operator |
| [STACK.md](STACK.md) | CURRENT REFERENCE | Stack layers and dependencies |
| [TRUST.md](TRUST.md) | CURRENT REFERENCE | On-device trust boundaries |
| [EXTENSION_GUIDE.md](EXTENSION_GUIDE.md) | CURRENT AUTHORITATIVE | Public capability / provider contracts |
| [getting-started.md](getting-started.md) | CURRENT REFERENCE | First-run path |
| [architecture/ARCHITECTURE.md](architecture/ARCHITECTURE.md) | CURRENT AUTHORITATIVE | Topology and ownership |
| [architecture/CORE_MODULE_MAP.md](architecture/CORE_MODULE_MAP.md) | CURRENT REFERENCE | Core vs. optional add-on deployment boundary |
| [architecture/MAIN_LOOP.md](architecture/MAIN_LOOP.md) | CURRENT AUTHORITATIVE | One Gateway turn path |
| [architecture/STRUCTURE.md](architecture/STRUCTURE.md) | CURRENT REFERENCE | Directory map |
| [architecture/TEST_ARCHITECTURE.md](architecture/TEST_ARCHITECTURE.md) | CURRENT AUTHORITATIVE | Test tiers |
| [architecture/THREAT_MODEL.md](architecture/THREAT_MODEL.md) | CURRENT AUTHORITATIVE | Threat model |
| [modules/README.md](modules/README.md) | CURRENT REFERENCE | Module guides by domain, covering all 40 packages |
| [adr/README.md](adr/README.md) | CURRENT REFERENCE | Architecture decision records, template and index |
| [architecture/METHODS-ADOPTED.md](architecture/METHODS-ADOPTED.md) | CURRENT REFERENCE | Methods adopted from higher-scoring products, by rubric aspect |

## Removed as unnecessary (2026-11-09, 2026-11-11)

Stale plans, comparison essays, and dated status handoffs were deleted from the
active tree so they stop competing with PRODUCT.md. Git history still has them.

Historical note: documents removed from the active tree include the master implementation
plan, the November 1 status report, the November 1 release audit, the WebUI production
plan and the IDE agent prompt, among others. They are no longer present as files; Git
history still has them.

The former separate agent and OS packages, and the former IDE client, have since been
removed. The repo's current components for these areas are: [core agent loop](../packages/jaeger-loop/README.md),
[Gateway](../packages/jaeger-gateway/README.md),
[editor integration (ACP)](../packages/jaeger-acp/README.md),
[IDE chat design](design/SPEC-02-ide-chat.md), and the repo map in
[architecture/STRUCTURE.md](architecture/STRUCTURE.md).
The subagent result contract is [subagent-contract.md](subagent-contract.md).

On 2026-11-11 every remaining document that no code, build, install step or
test relies on (release records, ADRs, migration notes, integration catalogs,
folder READMEs, dated reports) was copied out to
`~/Desktop/JaegerAI-repo-cleanup-2026-11-11/` and removed from the tree.

Before adding a file here, prefer a docstring, ADR, test, or commit message.
Status reports go stale in days and then mislead.
