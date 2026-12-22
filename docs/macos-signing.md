# macOS Code Signing (Optional Self-Install Setup)

By default, JaegerAI builds and signs the local `JaegerAI.app` bundle with ad hoc signing (`-`). No Apple Developer account or certificate setup is required.

Configuring a persistent local code-signing identity is optional and signs `JaegerAI.app` with Hardened Runtime (`--options runtime`) plus `apple-events` and `audio-input` entitlements to keep a consistent signing identity across rebuilds. macOS still controls permissions and may prompt again.

> Scope: This setup is for local self-install builds on your Mac only. It does not cover app distribution, Apple notarization, or working Mail automation.

## Commands

Show your current configuration and list local code-signing identities (`security find-identity -v -p codesigning`):

```sh
python3 scripts/setup-macos-signing.py
```

Select an identity using its full 40-character SHA-1 fingerprint:

```sh
python3 scripts/setup-macos-signing.py --use <40_HEX_FINGERPRINT>
```

Replace an existing configured identity:

```sh
python3 scripts/setup-macos-signing.py --use <40_HEX_FINGERPRINT> --replace
```

Revert to default ad hoc signing:

```sh
python3 scripts/setup-macos-signing.py --ad-hoc --replace
```

The selected fingerprint is stored in `~/.config/jaeger/macos-sign-identity`. Setting `JAEGER_MACOS_SIGN_IDENTITY` in the environment overrides that file.

## Optional Self-Signed Identity (Keychain Access)

1. Open **Keychain Access**.
2. Choose **Keychain Access > Certificate Assistant > Create a Certificate...**.
3. Enter a name (for example, `Jaeger Local Code Signing`).
4. Set **Identity Type** to **Self Signed Root**.
5. Set **Certificate Type** to **Code Signing**.
6. Click **Create** to save it in your `login` keychain.
7. Run `python3 scripts/setup-macos-signing.py` to view its 40-hex fingerprint, then run `--use <40_HEX_FINGERPRINT>`.

## Switching to Developer ID Later

If you later install an Apple **Developer ID Application** (or **Apple Development**) certificate in your keychain, run `python3 scripts/setup-macos-signing.py` to find its fingerprint and switch with `--use <40_HEX_FINGERPRINT> --replace`.
