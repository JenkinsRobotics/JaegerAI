# JaegerAI for Mac

**Bring your own intelligence.** Start with a task, choose a plan and review the work from your Mac.

**0.0.9 beta candidate · Private testing**
There is no qualified public installer or subscription for this build yet. The team is testing the Mac setup, cloud connection and Hermes iPhone experience together. [See the release checklist](RELEASE-PLAN-0.0.9.md).

Building from source? [Set up optional Mac signing](docs/macos-signing.md) with your own Keychain identity. Local builds do not require an Apple Developer account.

## What a first session looks like

1. On an Apple Silicon Mac, open the supplied test bundle and double-click **Install Jaeger AI.command**. A Terminal window shows progress. Setup downloads Python and required packages. Allow the background item only on a designated test Mac. Stop if macOS blocks the download.
2. Set a Jaeger web username and passphrase when the installer prompts you. Sign in to the workspace, then open **View → Setup and suggestions → Set up JaegerAI or try a guided task** in a new chat. Save your name. A plan check uses two short requests and counts against the provider's allowance. Only the experimental ChatGPT connector has an in-app test here. A successful check makes that plan the default.
3. Choose **Plan my day**. Edit the request to include three sample errands. Ask Jaeger to make a checklist in the test workspace, approve the proposed change and check the saved file. You can return to the chat later.
4. View recorded usage under **Manage intelligence and usage**. A provider allowance, a separately billed API key and a model running on your Mac have different costs and limits. Check remaining allowance with your provider.

## What stays on your Mac

The Gateway owns sessions, tool permissions and saved work. A cloud turn can send text, context and tool outputs to the connected provider. Use sample files when testing. Camera and microphone capture start off in setup. Live perception and identification are experimental. A face or voice cannot approve an action.

## Phone testing

Stock Hermes iPhone compatibility is being tested. The intended setup uses a private connection on home Wi-Fi and cellular. Keep the main Gateway private. The Mac must be awake and online. Follow the [test guide](docs/release-0.0.9/INSTALL_AND_ROLLBACK.md) for a dedicated test account and device.

[Release notes](RELEASE-NOTES.md) · [Known limitations](KNOWN-LIMITATIONS.md) · [Upgrade and recovery](docs/release-0.0.9/INSTALL_AND_ROLLBACK.md)

## Developer Documentation

Want to run from source, inspect the modular `packages/jaeger-*` architecture, or contribute?

```bash
git clone https://github.com/JenkinsRobotics/JaegerAI.git
cd JaegerAI
bash ./install.sh --profile full
./jaeger web-password
./jaeger start
./jaeger doctor
```

For a source installation, Jaeger automatically accepts your existing Jaeger/Hermes portal login when configured, or run `./jaeger web-password` to set or override a dedicated Jaeger web login. Sign out from the account menu above Settings. Web sessions expire after 12 hours or when the Gateway restarts.

### Verification Commands

```bash
python3 -B scripts/audit-guard.py
./jaeger verify
./jaeger verify frontend
bash scripts/verify.sh voice
bash scripts/verify.sh full
```

See [DESIGN.md](DESIGN.md), [CONTRIBUTING.md](CONTRIBUTING.md), [RELEASE-PLAN-0.0.9.md](RELEASE-PLAN-0.0.9.md), and [docs/architecture/MAIN_READINESS.md](docs/architecture/MAIN_READINESS.md).

---

## License & Third-Party Notices

JaegerAI is licensed under [LICENSE](LICENSE). See [NOTICE](NOTICE) and [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) for full third-party attribution (including MIT-licensed interface components adapted from Nous Research's Hermes Agent and Paperclip-inspired adapter patterns).
