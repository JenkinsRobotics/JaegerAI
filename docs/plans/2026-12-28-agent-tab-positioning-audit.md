# Agent tab: product-positioning audit and content brief

Status: proposed content, **not** approved marketing copy or a claim of shipped behavior. Source review: 28 Dec 2026. No live customer walkthrough or installed-app verification performed for this brief.

## Product contract (higher priority than roster names)

- Jaeger AI is the platform; Jaeger is the default name of the primary Agent, whose dispatcher function is a role, not a second worker. A Bot is a compatibility alias for Agent. An Agent has persistent ID, ownership, scoped permissions, memory, and model policy. A subagent is a temporary assignment, not a roster member. A Character changes presentation, not privileges. Skills, models and integrations are capabilities, not people. Source: `docs/release-0.0.9/PRODUCT_SCOPE.md:13-25`.
- The number and names of default permanent specialist agents remain **open** in the release contract. Do not market a fixed built-in cast, a permanently staffed Seven, or a founder-specific chain of command. User-created team names and roles can differ from install to install. Source: `PRODUCT_SCOPE.md:25`, `AGENTS.md`.
- There are five built-in specialist role templates (`systems_principal`, `reliability_auditor`, `research_strategist`, `robotics_architect`, `creative_producer`), but their presence in code is not evidence that each is a configured, actively working, permanently staffed Agent. Source: `packages/jaeger-cognition/src/jaeger_cognition/characters_models.py:144-231`; `packages/jaeger-gateway/src/jaeger_gateway/agent_registry.py:177-305` (`configured_only` differs from all templates).
- Rivet, Vale, Folio, Caliper and Lumen are callsign **aliases** to those canonical roles, not five additional workers. Source: `agent_registry.py:38-44,62-73`. Alpha/Ares are owner-specific identities; do not bake them or the Seven into generic marketing.
- The Nexus page currently presents `Overview`, `My Team`, `Group Chats`, `Administration`; `My Team` is default. It also has a separate machine-profile directory, temporary run section, and third-party adapters. Source: `frontend/nexus/src/destinations/agents.tsx:2132-2292`. This currently risks double-counting or conflating templates, profiles, assigned workers and runners.

## Recommendation: sell accountability, not a cast of AI personalities

Positioning proposition (subject to product and legal proof): **A personal AI workspace where you can give distinct agents clear responsibilities, keep their work and context organized, and see what each is doing.** Primary user benefit: clarity over who owns a task, what they can access, what they have done and what still needs your decision. No claim of independent continuous operation, private memory boundaries, cross-client parity or unattended recovery until acceptance tests verify the installed build.

Suggested hierarchy in the Agent tab:

1. **My Agents** — configured, enabled persistent agent profiles only; mark primary and show role, owner-visible scope, active/idle/unavailable state based on real data. A custom callsign is a display name, not a distinct worker. Do not label a role template as working unless there is an active assignment receipt.
2. **Work and temporary helpers** — active and recent assignments, parent/lead, progress, result, and whether owner action is required. Temporary subagents live here, never as permanent agent cards.
3. **Specialist roles** — available role templates with explicit `Available to configure` vs `Configured` vs `Disabled`. Show five built-in templates only if the backend supplies truthful source/status; avoid marketing each as a staffed colleague.
4. **Execution connections** — external runners/adapters (Codex, Hermes, etc.) with detected/connected/offline state, separate from native agents; do not describe provider names as members of the team.
5. **Identity and controls** — name/callsign, role, model policy, permissions, skills, memory and character. Show character as optional presentation and distinguish granted capability from suggested skill. Keep sensitive instructions/keys out of public summaries.

## Suggested on-screen copy

- Page intro: **“Organize the agents that work with you. See each agent’s role, current work, and the controls you’ve given it.”**
- Primary card explainer: **“Your primary agent coordinates work. You can give other agents their own responsibilities and conversations.”** Do not imply all installations have multiple configured agents.
- Agent detail labels: **“Role” · “Current work” · “Access” · “Memory” · “Model” · “Appearance”**. For missing data show `Not configured` or `Unavailable`, not fabricated defaults.
- Temporary helpers explainer: **“A helper is assigned for a task and reports back. It is not automatically another permanent agent.”**
- Specialist-role explainer: **“Built-in role templates can help you set up specialized work. A template is not an active teammate until it is configured and assigned.”**
- Runner explainer: **“Connected execution tools can help an agent complete a task. They are not agents in your team.”**
- Optional character explainer: **“Appearance and voice change how an agent presents itself, not what it is allowed to do.”**

## Language to avoid until demonstrated

“Meet your Seven agents,” “five always-on specialists,” “each has a private independent memory,” “fully autonomous employees,” “works even when the Mac quits,” “unlimited parallel workers,” or “approved by default.” Never show `Ready` solely because a template, adapter binary or profile record exists. Avoid `Bot-to-Bot` as a primary customer-facing concept; prefer `Coordination` only when exchanges and authorization are verifiable.

## Acceptance checks before promoting this to marketing

- Confirm live roster semantics and whether primary, built-in templates, user profiles, temporary jobs, and runners are deduplicated across Nexus and phone. Compare canonical IDs, aliases, configuration state, and session owner; no double cards.
- Prove Agent creation, disablement during work, session history isolation, memory scope, permissions, approvals, task results and restart/reconnect in one installed candidate, per `PRODUCT_SCOPE.md:27-43`.
- Run a first-time-user comprehension test: can they identify the primary, configured members, temporary helpers and external tools without explanation? Check empty/offline/partial states at mobile width.
- Obtain owner approval for the market-facing headline and any claims about autonomy/availability before publishing. No release-scope expansion without release decision.

## Handoff boundary

This is a content and information-architecture brief. Ares owns overlapping Nexus control-center work; coordinate Agent-tab UI changes with its owner before editing related frontend files. Keep this document free of private owner identity and live secrets.
