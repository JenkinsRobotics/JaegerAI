# Getting Started with Jaeger AI (`0.0.9`)

This guide covers installing Jaeger AI on an Apple Silicon Mac (including headless Mac Studio hosts), connecting securely from a MacBook browser without remote desktop, configuring models, verifying security, and recovering from issues.

---

## 1. Prerequisites

- **Apple Silicon Mac** (macOS 14+ recommended; 16–32 GB unified memory for local MLX/oMLX models) or **Linux / Windows** for Jaeger Core.
- **Node.js 22+** and **Python 3.11 or 3.12** (installed automatically or via `uv` by `./install.sh`).
- **Optional:** [Tailscale](https://tailscale.com) for private HTTPS access from a MacBook or mobile device, and `oMLX` for local Apple Silicon inference.

---

## 2. Installation (Host Machine)

```bash
git clone https://github.com/JenkinsRobotics/JaegerAI.git
cd JaegerAI
bash ./install.sh --profile full
```

What this installs (zero runtime junk inside the repo):
- Python virtual environment: `~/.jaeger/venv`
- Runtime state, SQLite WAL databases, and config: `~/.jaeger/`
- Immutable production Nexus WebUI builds: `~/.cache/jaeger/web/current`
- Native macOS menu/wrapper app: `~/Applications/JaegerAI.app`

Set your portal login and start the Gateway:

```bash
./jaeger web-password    # Creates or updates ~/.jaeger/web-login.key (optional if reusing an existing configured portal login)
./jaeger start           # Starts the Gateway on http://127.0.0.1:33418
./jaeger doctor          # Verifies packages, WebUI artifact, and live /health
```

---

## 3. Headless Mac Studio Setup & MacBook Browser Access

Jaeger AI is designed to run on a headless Mac Studio while you work daily from a MacBook browser—without needing Screen Sharing or a permanently attached monitor, keyboard, or mouse.

### Expose Nexus privately over Tailscale Serve (never public internet)

On the Mac Studio host:

```bash
tailscale serve --https=8445 http://127.0.0.1:33418
tailscale serve status
```

- **Never** use `tailscale funnel`, router port-forwarding, or bind `0.0.0.0:33418` publicly.
- Confirm the output shows `(tailnet only)` proxying to `http://127.0.0.1:33418`.

### Connect from your MacBook Pro

1. Ensure Tailscale is connected on the MacBook to the same tailnet.
2. Open `https://<your-studio-host>.<your-tailnet>.ts.net:8445` in Safari or Chrome.
3. Sign in on `/web/login` with your portal username and password.
4. Sessions persist in SQLite WAL on the Studio; closing your browser or reconnecting after Wi-Fi sleep restores your conversation history automatically.

### Headless Recovery & Honest OS Prerequisites

- **Service restarts:** Run `./jaeger update` or `launchctl kickstart -k gui/$(id -u)/com.jaegerai.gateway` over SSH. The Gateway restarts cleanly on `127.0.0.1:33418` and Nexus reconnects its WebSocket automatically.
- **Cold reboot / power loss:** If **FileVault** full-disk encryption is enabled on the Mac Studio, macOS requires pre-boot unlock and user login before user LaunchAgents start. Do not disable FileVault to automate reboots; use your trusted macOS recovery/SSH path after OS unlock.
- **No attached hardware required:** If no display, webcam, microphone, or Stream Deck is attached, optional media/hardware modules stay disabled and Chat + Workbench operate normally.

---

## 4. Configuring Models & Providers

Jaeger supports both local on-device inference and cloud subscriptions without forcing API keys:

| Provider | Prefix | How to Connect |
|---|---|---|
| **Local oMLX / MLX** | `omlx:*` / `local:*` | Start your local `oMLX` server; Jaeger dynamically discovers whatever model is served (no hardcoded default). |
| **ChatGPT / Codex OAuth** | `codex:*` | Sign in via **Connections → ChatGPT / Codex** (or Codex CLI); supports direct OAuth streaming, tool calls, and CLI fallback. |
| **xAI / Grok** | `grok:*` / `xai-oauth:*` | Sign in via Grok CLI or **Connections → xAI**; displays available models and usage limits. |
| **Google Antigravity** | `agy-gemini:*` / `agy-claude:*` / `agy-acp:*` | Available automatically when the Antigravity CLI is signed in on the host. |
| **Optional Adapters** | `nous:*`, `google-ai-ultra:*` | Stay cleanly unwired until credentials / OAuth client IDs are configured. |

Switch models or reasoning effort (`low` / `medium` / `high`) at any time from the Chat model selector or **Settings → Models** without losing session history.

---

## 5. Security, Privacy & Permissions

- **Authentication:** Unauthenticated requests to `/v1/*` fail closed with `401`. Browser sessions use `HttpOnly`, `SameSite=Lax` cookies and expire after 12 hours or Gateway restart.
- **Safe defaults:** Fresh installations start with safe approval policies and workspace sandboxing enabled.
- **Emergency Stop (`E-Stop`):** Engaging E-Stop latches `~/.jaeger/droid/estop.lock` and blocks hardware actuation and external RoomLink peer execution fail-closed.
- **Private data isolation:** User identity lives strictly in `~/.jaeger/identity.json`, never in platform code.

---

## 6. Troubleshooting & Rollback

| Symptom | Check & Resolution |
|---|---|
| Browser redirects to `/web/login` repeatedly | Verify cookies are enabled for the Tailscale HTTPS origin, check `tailscale serve status`, or reset your password via `./jaeger web-password`. |
| Gateway shows Offline in Nexus | Run `./jaeger status` and `./jaeger doctor` on the host; inspect `~/.jaeger/logs/` and restart via `./jaeger start`. |
| WebUI looks stale after pulling updates | Run `./jaeger update` to rebuild `~/.cache/jaeger/web/current`, clear any stray in-repo `frontend/nexus/dist`, and verify `/v1/system/provenance`. |
| Need to roll back an update | Check out the prior known-good Git commit and run `./jaeger update`. Previous SQLite backups should be restored only while the Gateway is stopped. |
