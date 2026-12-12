# JaegerAI

JaegerAI is a local-first agent with a browser workbench and a macOS menu bar app. Both open the same [WebUI](frontend/web/README.md). The Python Gateway owns conversations, models, tools and permissions. The browser client adapts the Hermes Agent desktop interface to Jaeger's Gateway.

**0.0.8 beta source checkout** — The beta numbering restarted after the 1.x line. Check [the source version](jaeger_ai/__init__.py) and your Git revision before installing. For the Mac app or browser workbench, follow the source instructions below. The portable Core release ZIP contains the backend and its installer only. See the [migration notes](CHANGELOG.md) and [open release checks](docs/architecture/MAIN_READINESS.md).

**Upgrading from Studio or Nexus?** Read the [Mac migration and rollback guide](docs/architecture/MAC_CHECKOUT_REVIEW.md#upgrade-and-rollback) before running the installer. This checkout retires those clients and the classic layout. The former Office, avatar and robot editing screens have no direct replacement here.

## Start on an Apple Silicon Mac

Run these commands from the root of the checkout you intend to use. Have Python 3.11 or 3.12, Bun (the [workspace](frontend/web/package.json) pins 1.3.14) and Node.js available. Install the Xcode command line tools for the native host. Set `JAEGER_WORKSPACE` to the project you want the agent to work in. Without an override, a full foreground launch defaults to its working directory.

```sh
if [ -e .git ]; then git rev-parse --short HEAD; fi
./install.sh --profile full
./jaeger doctor
```

Choose one launch path.

- **Menu bar app** — Run `./jaeger app`. It checks the Gateway, starts it if needed and builds the Swift host locally. Closing the window leaves the app in the menu bar.
- **Browser** — Run `./jaeger start` in one terminal and leave it running. Run `./jaeger open` in a second terminal from the same checkout. The default origin is `http://127.0.0.1:33418`. Stop a foreground Gateway with Control-C in its terminal.

If you already have a Gateway running, confirm which checkout, profile and workspace it serves before starting another. The installer writes the full environment under `~/.jaeger/venv` by default and selects the built WebUI under `~/.cache/jaeger/web`.

## Get a first reply

A fresh desktop profile starts with **Jaeger** as its only agent. Add specialists from **Agents**. This workbench supports creating specialists and choosing their models. Renaming or deleting a specialist through the desktop profile controls is unavailable in this beta. An existing profile keeps its saved team and chats. To try first use separately, use a fresh Mac account or an isolated home, workspace and Gateway port.

1. Start Ollama with an installed chat model, such as `qwen3.5:9b` if available on your machine, or start an oMLX server with a chat model. Installing Jaeger alone does not supply model weights.
2. In **Choose a chat model**, select your model and click **Verify and use model**. This sends a short test prompt. If your local model is missing, start the provider and select **Refresh**.
3. Review **Permissions** and choose **Default** or **Custom** settings. Select **Wake Up Jaeger** to start his lifetime and open your first chat. You can close setup and return to this step without repeating the model check. After the first wake, **Sleep** pauses personal activity while the lifetime clock keeps counting.
4. Send a message, reload the page and reopen the conversation. Check that your message and the answer survived. For a separate single-turn CLI check, run `./jaeger ask "Reply with OK."`.

The [provider registry](packages/jaeger-models/src/jaeger_models/provider_config.py) also includes Ollama Cloud, OpenAI, Anthropic, OpenRouter and Google Gemini. These require provider configuration and access to the chosen model. Cloud prompts leave your machine and may incur charges. Check the endpoint and routing settings before using private material. Availability, tool calling and context limits depend on the model and provider.

### Keep Jaeger local and choose a model for a specialist

On a fresh profile, set `JAEGER_SETUP_PREFERRED_MODEL` in the Gateway environment to an exact local catalog ID to suggest a model during setup. For example, an oMLX installation serving that checkpoint can use `omlx:Qwen4-35B-A3B-oQ3e-mtp`. Provide the oMLX main key through `OMLX_API_KEY` so Jaeger can check residency. On a 32 GB Mac, enable SSD N-gram offload in oMLX before loading this checkpoint. Jaeger checks the server's settings before applying the lower memory estimate. This recommendation leaves your saved model unchanged until you verify and select it.

1. Choose the local model for Jaeger. It handles chat and dispatch.
2. Add a specialist in **Agents**. Open **Sands of Time → Activity → Workers → Specialist models**, choose the specialist and its model, then select **Save specialist model**. Choose **Use Jaeger’s default** to clear the override. A separately configured background route can also apply to workers.
3. Ask Jaeger to assign a bounded task to that specialist in the background. Keep talking in the lead chat. Follow the assignment in **Workers** to steer or stop it. Model changes apply to new assignments. A cloud worker can send task context to its provider and use credits.

### Keep a local chat turn offline

For a new turn in the local workbench, select **Settings → System → Local chat → Offline only**. The option defaults off and persists in that browser. It requires a local model and restricts tools to the workspace and sandboxed commands without network access, including localhost. A local inference server can still proxy requests. Check the server you use before sharing private data.

This setting leaves already running work, independently scheduled jobs and remote connections unchanged. Choose it before sending the message. The [workbench and companion design](docs/architecture/WORKBENCH_AND_AWAKE.md) explains how chat, workers, personal activity and lifetime fit together.

## Wake Up and Sleep

The first wake completes setup once. After setup, use **Sands of Time** to pause or resume personal activity. Sleeping preserves the lifetime clock and keeps chat available. The default personal check looks for a goal to review on wake or a perception event. It uses no model and posts no messages. Look under **Activity** for recent decisions.

Choose **Custom** for periodic checks, a rolling hourly cap, optional journal links and independent scenes. **Sleep** and **Pause personal activity** prevent new personal checks. Work already in progress keeps its own controls. Choosing **Default** preserves your saved Custom settings and turns journal capture off.

Normal installed Mac startup runs only the companion handler of the life loop. Integrations, board dispatch and embodiment stay off by default. Set `JAEGER_DISABLE_ALL_OPTIONAL_WORKERS=1` to disable this handler too. Chat, the clock and scenes still work.

**Current limits** — Account sign-in, plugin changes and session loops have no local Gateway action. Some inherited settings and status panels can show empty results where local data is unavailable. Review the workspace and permission mode before giving the agent access to files or connected services. Full Access can allow actions without another prompt. See the [compatibility and troubleshooting guide](docs/architecture/MAC_CHECKOUT_REVIEW.md#troubleshooting) for more.

## One owner per Jaeger

Keep the Gateway on loopback for local use. Anyone signed in as the owner can use the same projects, tools and local data. A second browser tab, bot or display name does not create an isolated user account. Use separate OS accounts and independent state directories for different owners. Do not expose an owner session to a shared network.

## Backend only

For the source Core profile, run `./install.sh --profile core` and then `./jaeger core`. Core serves the API without the workbench. Its default virtual environment is `~/.jaeger/core-venv` and its state defaults to `~/.jaeger/core`. An explicit `JAEGER_STATE_DIR` overrides the profile default. Keep profiles separate and run one owner per state directory.

## Development

The [CLI](jaeger_ai/cli.py) starts the [Gateway](packages/jaeger-gateway/) and serves the installed UI. The browser uses same-origin HTTP and the versioned JSON-RPC WebSocket at `/v1/rpc/ws`. Standalone [packages](packages/) provide the agent loop, models, memory, authority and tools. The [merge review](docs/architecture/MAC_CHECKOUT_REVIEW.md) covers client changes, retired pages and acceptance checks.

Use a Git clone for the Python verification suite. Downloaded source archives omit `dev/` and `.github/`. A normal full install supplies runtime dependencies. From the clone root, prepare an independent test environment. Replace `python3.12` with `python3.11` if needed.

```sh
(
  set -e
  export JAEGER_VENV="$HOME/.jaeger/verify-venv"
  export JAEGER_NO_ATTACH=1 JAEGER_TEST_HEADLESS=1
  python3.12 -m venv "$JAEGER_VENV"
  "$JAEGER_VENV/bin/python" -m pip install -r dev/requirements-verify.txt
  ./jaeger verify
  JAEGER_UI_CACHE="$HOME/.cache/jaeger/verify-web" ./jaeger verify frontend
)
```

The frontend check uses Bun and Node.js to run typechecking, tests and a production build in a separate cache. To also check Gateway events and reconnection, reuse the test environment in a new subshell.

```sh
(
  set -e
  export JAEGER_VENV="$HOME/.jaeger/verify-venv"
  "$JAEGER_VENV/bin/python" -m pip install playwright==1.64.1
  "$JAEGER_VENV/bin/python" -m playwright install chromium --only-shell
  ./jaeger verify devtools
)
```

These checks cover source and builds. Verify the installed app, a real model reply and session recovery separately before release.

## License and attribution

JaegerAI's own code is under [Apache 2.0](LICENSE). The adapted [Hermes Agent](https://github.com/NousResearch/hermes-agent) workbench and its [Bots plugin](frontend/web/apps/desktop/src/plugins/hermes-bots/LICENSE) retain Nous Research's [MIT license](frontend/web/LICENSE). Bundled assets and dependencies have their own terms. See [third-party notices](THIRD_PARTY_NOTICES.md) and the [asset review](docs/architecture/MAC_CHECKOUT_REVIEW.md#vendored-code-and-binary-assets).

The portable Core ZIP includes `LICENSE`, `THIRD_PARTY_NOTICES.md` and the two Hermes MIT texts under `licenses/`. The installed browser build includes the Hermes and bundled font notices in `THIRD-PARTY-NOTICES.txt`.
