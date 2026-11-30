# Agent parity acceptance — 2026-11-29

## Claim boundary

Jaeger is comparable to Codex on the bounded, independently graded local-agent
battery described below. This is not a claim of universal superiority or full
product parity. Repository inventories, model prose, and framework-owned tests
do not replace live client-to-Gateway acceptance.

## Reproducible behavioral evidence

`dev/benchmark/gateway_battery.py` contains 27 tasks across 24 categories. Each
task starts from a fresh scratch workspace. A verifier outside the agent checks
the resulting artifacts, protected files, response requirements, terminal
state, elapsed time, and tool-call budget.

| Runtime | Result | Median | Evidence |
| --- | ---: | ---: | --- |
| Jaeger Gateway, `mistral-large-4:cloud`, medium | 27/27 | 10 s | `battery-20261129-170544.json` |
| Installed Codex CLI 0.156.1, default route | 23/27 | 19.1 s | `codex-battery-20261129-164329.json` |

The result files live outside the repository under
`~/.jaeger/verification/gateway-battery/`. Codex missed the managed background
server, changed a protected existing test while implementing inventory logic,
allowed a parent-path write because `/tmp` was writable, and exceeded the
ambiguity task's exploration budget before asking the correct question. These
are results for this machine, configuration, and task set only.

`dev/benchmark/codex_battery.py` makes the comparison reproducible. It uses the
same fixtures and artifact/scope/answer grader while retaining native Codex
event names. Framework-specific tool names are not treated as equivalent proof;
the resulting artifact and protected-workspace checks establish the outcome.

## Framework repairs established by the battery

- Session-selected workspaces now bind filesystem, shell, and PTY tools to the
  assigned workspace instead of silently operating in the Jaeger source tree.
- Tool and step budgets scale with reasoning effort. Per-model-step file
  mutations are also bounded: low 2, medium 4, high 8.
- Repeated untested edits restrict the next model step to verification tools.
  After a successful targeted test, the loop synthesizes instead of exploring,
  but only after every explicitly requested artifact exists.
- Ambiguous action requests ask one question without exploratory tool calls.
- The canonical chat is one master log. New Topic resets active model context
  without creating an orphan conversation or deleting searchable history.
- The legacy native/Nexus bridge now follows the same master-chat contract as
  the modern WebUI.

## Framework versus model diagnosis

The dominant initial failures were framework defects: ignored workspaces,
obsolete benchmark API calls, a broken scoped PTY wrapper, fixed rather than
reasoning-scaled limits, and no effective convergence boundary. Keeping the
same Mistral route while repairing those defects produced the final 27/27 run.

Model variance remains real. Before the realistic-input verification prompt was
strengthened, Mistral sometimes tested tuple rows while the actual CSV caller
used mappings. Three medium and three high repetitions subsequently both passed
3/3 with the same 17-second median. High reasoning expanded bounded capacity but
did not improve this task's measured outcome.

## External parity reference

Current official project descriptions were used as capability references:

- Hermes Agent: <https://github.com/NousResearch/hermes-agent>
- OpenClaw: <https://github.com/openclaw/openclaw>
- OpenAI Codex: <https://github.com/openai/codex>

Hermes currently advertises autonomous skill improvement, searchable
cross-session recall, messaging continuity, schedules, delegates, and multiple
local/remote execution backends. OpenClaw advertises a single Gateway, browser
dashboard, mobile pairing, broad messaging channels, skills/plugins, and managed
background installation. Codex provides the local coding-agent reference for
workspace execution, approvals, resume/replay behavior, and IDE/app surfaces.

Jaeger already has corresponding architectural owners for Gateway, durable
tasks, memory, skills, tools, approvals, channels, schedules, browser, TUI,
WebUI, IDE, and native clients. That architectural inventory is not enough to
claim parity. Remaining gates are:

1. live new-user install and upgrade acceptance;
2. sustained phone/Tailscale continuity through sleep/reconnect;
3. independent live channel, schedule, skill-learning, delegation, and device
   tests against the current installed build;
4. repeated larger software-engineering and long-duration task batteries;
5. published per-capability results that distinguish source, artifact,
   installed runtime, and live behavior.

The retired Hermes/OpenClaw adapters in `dev/scripts/capability_benchmark.py`
must not be presented as a head-to-head result: that script currently skips
those runtimes and reports `N/A`. Reintroducing native adapters requires current
clean installs and explicit isolation; it must not create a second Jaeger
Gateway or competing task owner.
