# Getting started with Jaeger AI (`0.0.9`)

This guide takes you from a fresh checkout to a verified, running Jaeger: install, first run, the Mac app, the WebUI, and verification. Commands were checked against the launcher [`jaeger`](../jaeger), the dispatcher [`jaeger_ai/cli.py`](../jaeger_ai/cli.py), [`install.sh`](../install.sh) and [`scripts/setup.sh`](../scripts/setup.sh) at `0.0.9-dev`.

Next: [module guides](modules/README.md) · [architecture decisions](adr/README.md) · [docs index](README.md).

## 1. Prerequisites

- **Apple Silicon Mac** for the Mac app and local MLX/oMLX models. Jaeger Core also runs on Linux and Windows.
- **Python 3.11 or 3.12.** Setup stops with a clear message if neither is found.
- **Node.js and npm** for the full profile, which builds the Nexus WebUI. Pass `--skip-ui` to install the backend only.
- **Optional:** [Tailscale](https://tailscale.com) for private access from another device (section 7).

## 2. Install

From a developer checkout:

```bash
git clone https://github.com/JenkinsRobotics/JaegerAI.git
cd JaegerAI
bash ./install.sh --profile full
```

`./install.sh` runs [`scripts/setup.sh`](../scripts/setup.sh). Profiles are `core`, `business`, `companion`, `droid` and `full` (the default). `./jaeger setup --profile full` runs the same script once the environment exists.

Where things go (nothing runtime-related is written inside the repo):

| What | Where |
| --- | --- |
| Python environment | `~/.jaeger/venv` (`~/.jaeger/core-venv` for the `core` profile) |
| Runtime state, databases and config | `~/.jaeger/` |
| Built Nexus WebUI | `~/.cache/jaeger/web/current` |
| Mac app built by `./jaeger app` | `~/.cache/jaeger/macos/<revision>/JaegerAI.app` |
| Mac app installed by the downloaded Mac release | `~/Applications/JaegerAI.app` |

Setup ends by running `jaeger doctor` and printing the first-run commands.

## 3. First run

```bash
./jaeger web-password    # set or change the web login (stored under the state directory)
./jaeger start           # start the Gateway and serve the installed WebUI on http://127.0.0.1:33418
./jaeger onboard         # 30-second Day-1 wizard: identity, hybrid model routing and first goal
./jaeger ask "hello"     # one prompt against the live Gateway
```

Useful daily commands, all listed by `./jaeger help`:

| Command | What it does |
| --- | --- |
| `./jaeger status` | Live Gateway, memory, Mind Loop, Droid and Minecraft status |
| `./jaeger doctor [--json]` | Verify packages, binaries, the WebUI and the live Gateway |
| `./jaeger model [id \| routing ...]` | List models, switch the active model, configure routing tiers |
| `./jaeger model routing check [--live]` | Inspect routes and optionally probe provider replies |
| `./jaeger channels setup` | Optional: connect Telegram, Discord, Slack or iMessage |
| `./jaeger stop` / `./jaeger restart` | Stop or restart the Gateway cleanly |
| `./jaeger core` | Start the portable Jaeger Core API (no WebUI, optional workers disabled) |

## 4. The Mac app

```bash
./jaeger app
```

On macOS, `./jaeger app` builds the Nexus WebUI if it is missing (needs npm), starts the Gateway through the launchd stack, checks that the Gateway serves the WebUI, builds `JaegerAI.app` under `~/.cache/jaeger/macos/` and opens it. The app is a thin Swift menu bar shell ([`apps/macos/`](../apps/macos/)) that loads the same WebUI in a `WKWebView`. On other systems it exits and points you to `./jaeger open`.

The downloaded Mac release uses [`Install Jaeger AI.command`](<../Install Jaeger AI.command>), which installs `~/Applications/JaegerAI.app`. In a developer checkout, that installer runs `./install.sh --profile full` and then `./jaeger app`. Signing and notarization are covered in [macos-signing.md](macos-signing.md).

## 5. The WebUI

```bash
./jaeger open            # open the installed WebUI in your browser
```

The Nexus WebUI ([`frontend/nexus/`](../frontend/nexus/)) is served by the Gateway on the same origin, `http://127.0.0.1:33418`, so the browser and the Mac app show the same UI and the same Gateway state. If the WebUI is not built, `./jaeger open` tells you to run `python scripts/build-webui.py`. Sign in at `/web/login` with the login set by `./jaeger web-password`.

## 6. Verify

```bash
./jaeger doctor                      # packages, binaries, WebUI artifact and live /health
./jaeger status                      # is the Gateway live?
curl -s http://127.0.0.1:33418/health
```

Developers can also run:

```bash
./jaeger verify ci                   # local CI preflight: lint, health, contracts, pytest, builds
./jaeger verify frontend             # Nexus typecheck, tests and production build
python -B scripts/check_health.py    # health ratchet
python -B scripts/check_architecture_docs_drift.py --check
```

`./jaeger verify` accepts `all`, `backend`, `evals`, `voice`, `ci`, `live`, `frontend`, `devtools` and `full` (see [`scripts/verify.sh`](../scripts/verify.sh)).

## 7. Models and providers

Jaeger uses cloud models by default, with hybrid routing to local models for fallback and offline use (see [ADR 0004](adr/0004-cloud-default-models-local-router.md)).

| Provider | Prefix | How to connect |
| --- | --- | --- |
| Local oMLX / MLX | `omlx:*` / `local:*` | Start your local oMLX server; Jaeger discovers the model it serves. |
| ChatGPT / Codex OAuth | `codex:*` | Sign in through Connections or the Codex CLI. |
| xAI / Grok | `grok:*` / `xai-oauth:*` | Sign in through the Grok CLI or Connections. |
| Google Antigravity | `agy-gemini:*` / `agy-claude:*` / `agy-acp:*` | Available when the Antigravity CLI is signed in on the host. |
| Nous Portal | `nous:*` | Available once configured. |
| Google AI Ultra personal plan | `google-ai-ultra:*` | Public release disabled pending [Google partner approval](https://ai.dev/connect). [Activation and verification](google-ai-plan.md) |

Switch models or reasoning effort from the chat model selector or Settings without losing session history.

## 8. Access from another device (optional)

Run Jaeger on a Mac Studio and use it from a MacBook browser over your private tailnet:

```bash
tailscale serve --https=8445 http://127.0.0.1:33418
tailscale serve status
```

- Never use `tailscale funnel`, router port forwarding, or a public `0.0.0.0` bind.
- Open `https://<studio-host>.<tailnet>.ts.net:8445` from a device on the same tailnet and sign in at `/web/login`.
- With FileVault enabled, a cold reboot needs pre-boot unlock before user services start. Do not disable FileVault to automate reboots.

## 9. Security basics

- Unauthenticated requests to `/v1/*` fail closed with `401`. Browser sessions use `HttpOnly`, `SameSite=Lax` cookies.
- Fresh installs start with safe approval policies and workspace sandboxing.
- E-Stop latches `~/.jaeger/droid/estop.lock` and blocks hardware actuation fail-closed.
- User identity lives in `~/.jaeger/identity.json`, never in platform code.
- More: [TRUST.md](TRUST.md) and the [threat model](architecture/THREAT_MODEL.md).

## 10. Troubleshooting

| Symptom | What to do |
| --- | --- |
| `Environment not installed yet` | Run `./install.sh` (or `./install.sh --profile core` for `./jaeger core`). |
| Browser keeps returning to `/web/login` | Check cookies for that origin and `tailscale serve status`, or reset the login with `./jaeger web-password`. |
| Gateway shows offline | Run `./jaeger status` and `./jaeger doctor`; check `~/.jaeger/logs/`; start it with `./jaeger start`. |
| WebUI looks stale after an update | Run `./jaeger update` to rebuild `~/.cache/jaeger/web/current`. |
| Need to roll back | Check out the prior known-good commit and run `./jaeger update`. Restore SQLite backups only while the Gateway is stopped. |
