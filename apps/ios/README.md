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
Simulator). On a physical device use the Mac's Tailscale HTTPS URL.

## Not yet verified

No Simulator or device run yet; behaviour across rotation, Duo fold/unfold, iPad
Split View / Slide Over and keyboard is covered by core unit tests and code review only.
