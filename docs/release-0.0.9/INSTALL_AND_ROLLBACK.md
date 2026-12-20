# JaegerAI 0.0.9 — Installation, Upgrade & Rollback Guide

This guide covers fresh installation on Apple Silicon Macs, upgrading from JaegerAI `0.0.8`, verifying checksums, rolling back to a pre-upgrade backup, and cleanly uninstalling.

---

## 1. System Requirements

- **Mac:** Apple Silicon (`M1` / `M2` / `M3` / `M4`, `arm64`) running macOS 14+ (tested on macOS 27.2.1 / Apple Silicon Mac Studio, 32 GB RAM).
- **Memory:** 16 GB minimum (32 GB+ recommended for co-resident local `oMLX` perception models).
- **Storage:** ~2 GB for JaegerAI runtime + optional 5–12 GB if downloading local `oMLX` models.
- **Intelligence:** At least one supported AI subscription (or optional explicitly enabled API key).
- **iPhone (optional):** Official **Hermes Agent** iOS app (`id6807440627`) on home Wi-Fi or private **Tailscale Serve**.

---

## 2. Verify Your Download

Before extracting, verify your downloaded release ZIP against `SHA256SUMS`:

```bash
shasum -a 256 -c SHA256SUMS
```

Expected files in a 0.0.9 release:
- `JaegerAI-0.0.9-macOS-AppleSilicon.zip` (Mac desktop bundle with `JaegerAI.app` + `Install Jaeger AI.command`)
- `jaeger-core-0.0.9.zip` (portable cross-platform Python Core wheelhouse)
- `RELEASE-NOTES.md`
- `KNOWN-LIMITATIONS.md`
- `SHA256SUMS`

---

## 3. Fresh Installation (Guided Double-Click)

1. Unzip `JaegerAI-0.0.9-macOS-AppleSilicon.zip`.
2. Double-click **`Install Jaeger AI.command`** inside the extracted folder.
   - *Note (unnotarized beta builds):* If macOS Gatekeeper displays an unidentified-developer prompt, right-click `Install Jaeger AI.command` → **Open** (or approve in **System Settings → Privacy & Security**).
3. The installer automatically:
   - Checks macOS version, Apple Silicon architecture, unified memory, and free disk space.
   - Creates a pre-upgrade safety backup if an existing `~/.jaeger` installation is detected.
   - Installs JaegerAI into `~/.jaeger/venv` and installs native **`~/Applications/JaegerAI.app`**.
   - Starts the local Jaeger Gateway (`127.0.0.1:33418`) and opens **`JaegerAI.app`**.
4. Complete the in-app **First-Run Onboarding** (connect one supported intelligence account, review privacy controls, optionally pair your iPhone, and run a guided first task).

---

## 4. Upgrading from JaegerAI 0.0.8

- Running `Install Jaeger AI.command` (or `./install.sh --profile full`) on an existing `0.0.8` machine **automatically preserves**:
  - `~/.jaeger` identity, Soul, conversations, SQLite state, settings, secrets vault, and projects.
- Before modifying anything, `Install Jaeger AI.command` creates a timestamped snapshot at:
  ```text
  ~/.jaeger-backups/pre-0.0.9-<YYYYMMDD-HHMMSS>/
  ```
- You can also create and verify a structured SQLite backup before upgrading via Gateway (`POST /v1/system/backups`) or CLI (`./jaeger doctor`).

---

## 5. Rollback Procedure

If you encounter a regression after upgrading to `0.0.9`:

1. Stop the Jaeger Gateway:
   ```bash
   ./jaeger stop
   ```
2. Locate your pre-upgrade backup in `~/.jaeger-backups/pre-0.0.9-*` (or via `/v1/system/backups` if using structured SQLite backups).
3. Restore `~/.jaeger`:
   ```bash
   mv ~/.jaeger ~/.jaeger-0.0.9-failed-$(date +%Y%m%d-%H%M%S)
   cp -a ~/.jaeger-backups/pre-0.0.9-<TIMESTAMP> ~/.jaeger
   ```
4. Reinstall your previous `0.0.8` checkout or archive (`./install.sh --profile full`) and restart (`./jaeger start`).
5. Verify with `./jaeger doctor`.

> **Release-engineering rollback policy:** If a release-blocking defect is found after public publication, withdraw the affected download link, restore the previous website download target, preserve customer `~/.jaeger` data, and issue a corrected patch release (`0.0.9.1` or `0.0.10`). Never silently replace an existing tagged `v0.0.9` binary.

---

## 6. Clean Uninstall

To remove JaegerAI from a Mac while choosing whether to keep or delete your personal data:

```bash
# Stop Gateway & remove launchd agent
./jaeger stop
launchctl bootout gui/$(id -u) ~/Library/LaunchAgents/com.jenkinsrobotics.jaeger-gateway.plist 2>/dev/null || true
rm -f ~/Library/LaunchAgents/com.jenkinsrobotics.jaeger-gateway.plist

# Remove native Mac app and cache
rm -rf ~/Applications/JaegerAI.app ~/.cache/jaeger

# Optional: remove personal state & history (IRREVERSIBLE — back up first!)
# rm -rf ~/.jaeger ~/.jaeger-backups
```
