---
name: jaeger-stream-deck
description: Install or repair Jaeger-only controls on a physical Elgato Stream Deck. Use when the owner asks for Deck takeover, sees unrelated buttons or question marks, or wants to restore the Jaeger Droid profile.
---

# Jaeger Stream Deck

## Native ownership on macOS

For direct Jaeger control of a 15-key V2 or MK.2, use the Gateway's native USB controller. Keep Elgato and third-party Deck daemons closed. Check the actual user LaunchAgents and login items before changing them. Preserve profiles, saved artwork and the owner's other services.

- The full Gateway checks for `native-stream-deck.json` in its own state directory and honors the `stream_deck` module switch. Opt in with an empty JSON object or explicit controller settings, preserving existing choices. Check Pillow with JPEG support in the installed Gateway interpreter.
- The Gateway controls the Apple Home Droid indicator automatically. It follows fresh, real, unmuted Jaeger voice input independently of the camera. Wake and agent phases alone leave it off. The Deck shows capture status. Shutdown sends OFF and reports an unreachable plug as unverified.
- The primary Gateway process owns USB. It releases the display on module disable or Gateway shutdown. Closing the Mac window leaves the Gateway online. Quit JaegerAI shuts down the matching local launchd services. An external UI listener and portable core do not acquire the device.
- Standby shows the center Wake key over black until a photo is selected. Check the saved wallpaper path, gallery and standby mode. The legacy `deck-wallpaper.png` remains available without being selected automatically.
- Check `GET /v1/deck/state` for `native_deck.owner`, `native_deck.hid.connected` and `native_deck.hid.last_error`. If another process holds the device, resolve the competing owner. Avoid shared access. Confirm a complete frame before raising brightness, and check all 15 black writes and zero brightness on exit. USB acknowledgments alone cannot confirm visible pixels or physical presses.
- Keep a stopped Gateway offline when requested. For an isolated display check, use the installed native controller, disable action dispatch, provide synthetic standby and awake state, and always call stop on exit. Do not exercise the camera, microphone, motion or emergency stop to test display ownership.

## Optional Elgato plugin mode

Use this path only when the owner wants Elgato to control the hardware. The goal is one active, default **Jaeger Only** profile on the selected physical device, with agent controls on every key and no non-Jaeger keys or page arrows. Leave existing profiles available. Installing `com.jaegerai.control.sdPlugin` adds actions to the editor and does not change the physical deck layout.

1. Identify the physical device and its current profile in Elgato's editor. The repository builder, `tools/stream-deck/build_jaeger_profile.py`, targets the 15-key 5×3 model `20GAA9902` by default. Check the device before using that layout. For another layout, adapt the key map and verify it against the physical device. Check for application-specific profiles that could override the default for this device, and preserve unrelated profiles.
2. Confirm the local plugin is installed and matches the repository's manifest. Import a new profile only when an appropriate one isn't already present. Generate an additive archive with `python3 tools/stream-deck/build_jaeger_profile.py /private/tmp/Jaeger-Only.streamDeckProfile`, using a fresh output path, then open the archive in Elgato's editor. Select **Jaeger Only**, then use Preferences → Profiles → **Make this my default profile**. Do not restore a full-device backup just to import a profile.
3. If the grid shows question marks after binding the keys, reload the Elgato app if authorized. Do not restart the Jaeger Gateway or Droid bridge to fix editor registration. Check `~/Library/Logs/ElgatoStreamDeck/com.jaegerai.control0.log` and Elgato's `StreamDeck.log` for successful plugin startup or a crash loop. Test using Elgato's bundled Node, not just the system Node. Bundled Node 20 can lack the global `WebSocket` unless explicitly enabled.
4. Verify the profile is active and default, the grid contains only Jaeger keys, the plugin stays running, and the active loopback `GET /deck/state` responds. The plugin checks the Gateway on 33418 first, then 8799, 8798 and 8788 unless an explicit Deck URL is configured. Do not silently target a different agent, restart a live service, trigger device motion, change mic/camera state, or toggle E-Stop just to test. Report an unavailable bridge separately from successful profile installation. Physical keypress acceptance needs the owner's observation or an authorized non-motion test.
