# Jaeger iOS / iPadOS thin WKWebView shell (0.0.9-dev)

WebUI-first: `frontend/nexus` is the only UI. This app is a thin native shell that
owns one persistent `WKWebView`, full-bleed safe-area / Dynamic Island handling,
safe-area + scene forwarding to the web page, splash/background colour, and
startup retry. It draws no chat, navigation, menus or tabs.

## Layout

- `Package.swift` — `JaegerIOSShellCore` (pure Swift, platform-neutral) and
  `JaegerIOSShellCoreTests`, so `swift test` runs on macOS.
- `Sources/JaegerIOSShellCore/`
  - `GatewayURL.swift` — resolves/validates the Gateway URL, adds `?host=ios`;
    loopback may use `http`, any other host must use `https` (Tailscale); no credentials.
  - `BridgeCodec.swift` — `jaegerIOS` message decoding, `jaeger:ios-scene` event
    (geometry, layout class, short modifier, safe-area insets, appearance), and a
    document-start script that ensures `viewport-fit=cover`.
  - `LayoutClass.swift` — spec §B breakpoints (compact/medium/regular/expanded/wide, short).
  - `SceneState.swift` — tracks rotation / fold / Split View / Slide Over changes;
    never reloads or recreates the web view.
  - `JaegerThemeTokens.swift` — token v1.0.0 fallback colours `#fcfcfc` / `#121212`
    alongside the shared generated `packages/jaeger-design-tokens/dist/JaegerTheme.swift`
    wired in `project.yml`.
  - `StartupRetry.swift` — 30 s retry window, 0.5 s delay (mirrors `apps/macos/main.swift`).
- `Sources/JaegerIOSApp/` — UIKit shell: `JaegerApp.swift` (scene entry),
  `JaegerWebViewController.swift`, `JaegerShellChrome.swift`, `JaegerBridge.swift`,
  `Info.plist` (version `0.0.9-dev`, all orientations, `UIRequiresFullScreen = false`).
- `project.yml` — XcodeGen spec (optional; `xcodegen` is not required for the checks below).

## Test and type-check

```sh
cd apps/ios
swift test

SDK=$(xcrun --sdk iphonesimulator --show-sdk-path)
mkdir -p /tmp/jaeger-ios-mod
xcrun --sdk iphonesimulator swiftc -target arm64-apple-ios17.0-simulator -sdk "$SDK" \
  -swift-version 5 -emit-module -emit-module-path /tmp/jaeger-ios-mod/JaegerIOSShellCore.swiftmodule \
  -module-name JaegerIOSShellCore Sources/JaegerIOSShellCore/*.swift
xcrun --sdk iphonesimulator swiftc -typecheck -target arm64-apple-ios17.0-simulator -sdk "$SDK" \
  -swift-version 5 -I /tmp/jaeger-ios-mod Sources/JaegerIOSApp/*.swift

plutil -lint Sources/JaegerIOSApp/Info.plist
```

The app sources `import JaegerIOSShellCore`, so they are type-checked against the
core module built for the simulator (a single combined invocation cannot see the module).

## Gateway URL

`Info.plist` → `JaegerGatewayURL` (default `http://127.0.0.1:8790/`, fine for the
Simulator). For physical installs, build with the Mac’s private Tailscale HTTPS URL using the staged installer. Loopback on a phone points to the phone itself. The installer verifies the signed app’s embedded address and refuses to install a simulator build. A remotely configured app ignores old loopback preferences, including values synced from iCloud.

## Not yet verified

No Simulator or device run yet; behaviour across rotation, Duo fold/unfold, iPad
Split View / Slide Over and keyboard is covered by core unit tests and code review only.

## Development signing on a personal Mac

The optional Mac job checks the provisioning dates of the installed Jaeger app, share extension and widget every six hours while signed in. It uses no language models. The recorded dates come from the exact signed build used for each installation. Enroll only with that build. The device report provides installed version, build and installation path, but does not expose the embedded profiles.

Use a private snapshot of the approved iOS sources, design token Swift file and signing scripts. Preserve the checkout directory layout under `~/.jaeger/ios-renewal/source`. The machine needs Xcode with the original team signed in, XcodeGen and device pairing. Use a mode 600 text file containing just the selected device UDID. Keep provisioning data, device IDs, build outputs and personal Gateway configuration out of Git.

```sh
python="$HOME/.jaeger/venv/bin/python"
tool="$HOME/.jaeger/ios-renewal/source/scripts/ios_renewal.py"
"$python" -I -B "$tool" enroll "Phone" /path/to/private-device-file /path/to/JaegerIOS.app
"$python" -I -B "$tool" schedule
"$python" -I -B "$tool" status
```

Within 24 hours of the earliest expiry, the job tries automatic Xcode signing for that device. It never requests device registration, uninstalls apps, launches them, or terminates active chats. It installs only when the earliest expiry advances, no profile regresses, and the original development app still matches. An out-of-band update requires re-enrollment. A missing device, active app, unchanged profile or Apple account issue causes a later retry. macOS notification settings control alert visibility. Unlock the device, close Jaeger and check Xcode signing if attention is requested. Apple can require interactive authentication or retain an existing profile until expiry. A successful build alone does not prove renewal.

Disable or resume the job with the following commands, one at a time.

```sh
launchctl bootout "gui/$(id -u)/com.jenkinsrobotics.jaeger-ios-renewal"
launchctl bootstrap "gui/$(id -u)" "$HOME/Library/LaunchAgents/com.jenkinsrobotics.jaeger-ios-renewal.plist"
```

For a permanent stop, move that plist out of LaunchAgents after unloading it. The job keeps private receipts in `~/.jaeger/ios-renewal/devices.json`. A code rollback does not unload the independent job.

### Signing boundary

The three targets require a private default Keychain group each. The host also
shares one dedicated group with the widget and a different group with Share.
The installer checks the actual signed groups and team prefix on each target.
An older build without these groups cannot serve as a renewal source.
A successful build alone does not extend an Apple provisioning deadline.

### Saved sign-in and app lock

WebKit retains the Gateway session on this device. The password is never copied
into native preferences. Long-press with three fingers to see the local device
code and enable app lock. On the Mac, open `/web/devices` on the signed-in
Gateway to revoke a session. Existing logins without a label appear as Browser
until the next sign-in. Codes are for recognition only. Gateway sign-in and
expiry remain independent of Apple's development provisioning.

### Device actions

Tap + in a chat and choose Device actions. Document text recognition is on the
device. Scans and a one-time approximate location append to the initiating draft.
The Calendar editor requires an explicit Save. Type a draft to share it with
Reminders through the system sheet if available. Files and photos use the picker.
No background location or blanket access to calendars or reminders is requested.
