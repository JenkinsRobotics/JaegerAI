# Jaeger AI Studio — 0.0.8

This branch makes the complete Jaeger Agent **1.6.1 interface** the Jaeger AI
application shell. The application and menu bar are named **Jaeger AI**. A fresh
Studio workspace uses **Pill-Bot / Obsidian**; an existing Studio workspace keeps
its saved avatar and appearance choices.

## Boundaries

- `web/` contains every source file from the Agent 1.6.1 UI. `web/upstream.json`
  records the source commit and hashes; product composition lives under
  `web/src/product/`. The pinned foundation commit is
  `0bcdea137ffae8166531c63e59c592adb6585b62`.
- The pinned Python Operator supplies chat tabs, queue/steering, activity,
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
  **Chat → Live voice & displays**. Office, assignments and internal logs mount
  directly without starting the legacy chat or microphone. The standalone previous shell can still be
  launched with `--legacy`.

## Where existing features live

| Existing JaegerAI capability | New navigation |
| --- | --- |
| Main history, continuous chat and voice | Chat; Gateway conversation & voice; Live voice & displays |
| Workflows, Kanban/projects, persistent goals, research, memory | Agent space, including the JaegerAI group |
| 3D Live Office, specialist labs, assignments/DAG board, check-backs, internal logs, roster and budgets | Office → Live Office, Assignments & autonomy, Agent logs, Team & budgets; Default agents & characters |
| Feed, Creator, YouTube, media studio and captures | Studio |
| Models, providers, downloads, JEV routing | Models; Settings → Models & JEV routing |
| MCP, integrations, skills and tool catalog | Customize and Settings |
| Autonomy, governor, notifications, browser/vault, remote devices, imports and health | Settings → JaegerAI settings |
| Droid, vision, cognition and hardware | Robot → Droid & live vision; live view; Gateway settings |
| Avatar packs, character editing, scripted scenes and output channels | Avatar, Animatronics and Robot |
| Model-free Gateway commands | `/reset`, `/health`, `/find`, `/audit`, `/connect`, `/recover` in the composer |

Gateway-owned model/provider/skill/worker settings render the existing
Gateway controls inside the selected section. Foundation tool filters can only
restrict a run; they do not grant Gateway permissions. Explicit restricted runs
also skip authorized-workflow fallback and automatic goal promotion. Runs without
client restrictions retain the previous behavior and effort budgets.

## Run

From an installed JaegerAI Gateway environment, in this checkout:

```sh
python -m jaeger_ai.interfaces.nexus --window
```

The launcher creates `~/.jaeger/venvs/studio-agent-1.6.1`, installs the pinned
supporting modules, builds the three frontend bundles under
`~/.cache/jaeger/studio-ui`, and starts the product UI. Node/npm are needed for
source builds; installed Core bundles contain all three built documents and need no Node.js. An existing compatible UI interpreter can be selected with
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

The product browser suite in `web/product-tests/` runs the actual Gateway and
Operator against temporary state with deterministic inference. It checks a real
file-writing tool turn, durable inline activity, Live Office, assignments, logs,
and foundation navigation at 1440px desktop, 820px tablet and 390px phone widths.
The test fixture opens no microphone and changes no personal workspace.

Run `scripts/verify-studio-ui.sh` from the repository root for the route inventory
and product browser checks. The command prints the temporary report directory
and writes `control-evidence.json` alongside the Playwright results. This report
links observed browser actions to matching discovered controls by route,
frame, viewport, element type and label. Each action includes its test outcome.
Discovered controls without an associated action stay visible, as do ambiguous matches.

`checkpoints.py` persists tool evidence using Agent's checkpoint store. Recovery
checks the authoritative Gateway run first and refuses to duplicate running or
successfully completed work. Approval prompts include both native client requests
and Gateway requests; persistent Gateway rules remain visible and revocable.

Live Telegram/Discord accounts remain untested because no credentials were
configured and the owner deferred those checks. Cloud accounts, physical robots,
macOS microphone/camera consent and native menu interaction require their actual
host and permissions. Browser coverage does not certify those integrations.


## Release checks and update ownership (Agent foundation 1.6.1)

The shared Settings → Updates page now uses Jaeger AI's own stable release tags,
running product version, quiet update marker and persisted automatic-check opt-out.
It never offers an independent update of the pinned Agent dependency. Crafted
requests to the Agent install endpoint are rejected by the Jaeger AI adapter.
The new foundation is pinned to Agent 1.6.1 (`0bcdea137ffae8166531c63e59c592adb6585b62`)
in the isolated Studio launcher, requirements, CI and source inventory.

Jaeger AI is a **managed product**: Gateway and Studio use different environments,
and a released Core archive contains the product and its first-party wheels.
The product therefore still requires an explicit complete-product update. For a
Core install, extract the new `jaeger-core-*.zip`, close its owned app/services,
then run that bundle's `install-core.py --venv /path/to/existing/core-venv` and
reopen through that environment's `python -m jaeger_ai open`. This retains external
state and lets the launcher prepare the new pinned Studio environment. Source
checkouts are updated through Git and rebuilt; installed Applications bundles
must be rebuilt with their own installer. Do not run Agent's pip updater against
any of these pins.

This change does **not** claim a one-click whole-Jaeger-AI update or a qualified
AI bundle rollback. That requires a product installer that coordinates its
Gateway, desktop environment and release assets. The Agent 1.6.1 native
transaction/restart was verified separately; no personal Lilith data or running
Gateway was changed for this integration.


Verification for the update integration: 21 Studio/backend tests, 77 Studio UI
unit tests, TypeScript/production build and `git diff --check` passed. Builds and
test state stayed outside the repository. No Jaeger AI release tag was created;
these changes are prepared for `0.0.8` on `dev-0.0.8`.
