# Jaeger AI Studio — dev-1.0.6

This branch makes the complete Jaeger Agent **1.5.1 interface** the Jaeger AI
application shell. The application and menu bar are named **Jaeger AI**. A fresh
Studio workspace uses **Pill-Bot / Obsidian**; an existing Studio workspace keeps
its saved avatar and appearance choices.

## Boundaries

- `web/` contains every file from the released Agent UI. `web/upstream.json`
  records the source commit and hashes; product composition lives under
  `web/src/product/`. The imported release is
  `29f50b68866a01e0425f23252d0112f81f25f300`.
- The released Python Operator supplies chat tabs, queue/steering, activity,
  avatar packs, output displays, scenes, files, and native windows. It is installed
  in an isolated client environment. No Agent inference implementation was copied.
- `runtime.py` implements the supported AgentRuntime contract against JaegerAI's
  existing Gateway. Gateway sessions, model routing, policy, memory, cognition,
  Office agents, resource governor, and execution loop remain authoritative.
  The UI never loads a second language model and never resends its transcript as
  model history.
- JaegerAI's existing React 19 feature modules are served under `/ai/` in a
  same-origin document inside the React 18 foundation. This keeps both framework
  versions isolated, retains the existing feature implementations, and gives them
  the shared theme and responsive shell. This is composition, not a rewrite of
  each legacy feature component.
- `live.py` lazily hosts the previous live voice/camera/avatar client as a view of
  the same Gateway. Its microphone/vision/display controls remain available under
  **Chat → Live voice & displays**. The standalone previous shell can still be
  launched with `--legacy`.

## Where existing features live

| Existing JaegerAI capability | New navigation |
| --- | --- |
| Main history, continuous chat and voice | Chat; Gateway conversation & voice; Live voice & displays |
| Workflows, Kanban/projects, persistent goals, research, memory | Agent space, including the JaegerAI group |
| Ten-role default roster, worker status, budgets and inspection | Office; Default agents & characters |
| Feed, Creator, YouTube, media studio and captures | Studio |
| Models, providers, downloads, JEV routing | Models; Settings → Models & JEV routing |
| MCP, integrations, skills and tool catalog | Customize and Settings |
| Autonomy, governor, notifications, browser/vault, remote devices, imports and health | Settings → JaegerAI settings |
| Droid, vision, cognition and hardware | Robot → Droid & live vision; live view; Gateway settings |
| Avatar packs, character editing, scripted scenes and output channels | Avatar, Animatronics and Robot |
| Model-free Gateway commands | `/reset`, `/health`, `/find`, `/audit`, `/connect`, `/recover` in the composer |

Gateway-owned model/provider/integration/skill/worker settings render the existing
Gateway controls inside the selected section. Foundation tool filters can only
restrict a run; they do not grant Gateway permissions. Explicit restricted runs
also skip authorized-workflow fallback and automatic goal promotion. Runs without
client restrictions retain the previous behavior and effort budgets.

## Run

From an installed JaegerAI Gateway environment, in this checkout:

```sh
python -m jaeger_ai.interfaces.nexus --window
```

The launcher creates `~/.jaeger/venvs/studio-agent-1.5.1`, installs the pinned
supporting modules, builds the three frontend bundles under
`~/.cache/jaeger/studio-ui`, and starts the product UI. Node/npm are needed for
source builds. An existing compatible UI interpreter can be selected with
`JAEGER_STUDIO_PYTHON`. Python dependency environments are deliberately separate.

Use `--browser` for a browser-only UI, `--no-supervisor --gateway URL` to connect
without starting the local Gateway, and `--no-voice` to keep the legacy live
client from opening audio. State is under `~/.jaeger/studio`; override it with
`--state-dir`. Source fingerprints trigger rebuilds when inputs change.

The Gateway must run this branch's `studio_contract: 1` protocol for restrictions,
steering receipts and durable completion recovery. An older running Gateway is
reported explicitly; the new client does not silently ignore controls or kill an
adopted Gateway. Restart that Gateway from this checkout.

The UI stays bound to loopback. Existing authenticated Tailscale proxy settings
are supported. Other authenticated HTTPS reverse proxies can be explicitly
allowed using comma-separated `JAEGER_STUDIO_ORIGINS`. This does not authenticate
a proxy's users; keep authentication at the proxy. Do not expose the loopback
service directly to an untrusted network.

## Verification

- Foundation and product frontend: `npm --prefix jaeger_ai/interfaces/studio/web test`.
- Live client: `npm --prefix jaeger_ai/interfaces/nexus/web test`.
- Adapter tests (UI interpreter):
  `python -m pytest --confcutdir=jaeger_ai/interfaces/studio/tests jaeger_ai/interfaces/studio/tests`.
- Gateway environment: run `packages/jaeger-gateway/tests/test_studio_contract.py`,
  `packages/jaeger-gateway/tests/test_gateway.py`, the loop tests, and
  `dev/tests/test_package_layering.py` with this checkout's `packages/*/src` first
  on the Python import path.
- `python -c 'from jaeger_ai.interfaces.studio.build import build; build(True)'`.

The migration review exercised all 20 primary feature destinations and checked
1440px desktop, 820px tablet and 390px phone layouts. A deterministic model behind
the real Gateway created a workspace file through the new chat and returned its
tool record/diff. Native application/menu naming was checked using AppKit.

Live cloud credentials, physical robot motion, microphone/camera permissions,
and external account integrations still require testing on their actual devices
and accounts. No release tag or main-branch push is performed by this migration.

One existing loop test,
`test_agent_loop_stops_tool_use_after_successful_targeted_test`, fails with the
same missing `turn.convergence_forced` event on the untouched base commit and
this branch in the review environment. It is recorded as a baseline issue, not
counted as a passing check.
