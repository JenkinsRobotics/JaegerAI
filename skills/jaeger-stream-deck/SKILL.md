---
name: jaeger-stream-deck
description: Install or repair Jaeger-only controls on a physical Elgato Stream Deck. Use when the owner asks for Deck takeover, sees unrelated buttons or question marks, or wants to restore the Jaeger Droid profile.
---

# Jaeger Stream Deck

The goal is one active, default **Jaeger Only** profile on the selected physical device, with agent controls on every key and no non-Jaeger keys or page arrows. Leave existing profiles available. Installing `com.jaegerai.control.sdPlugin` adds actions to the editor and does not change the physical deck layout.

1. Identify the physical device and its current profile in Elgato's editor. The repository builder, `tools/stream-deck/build_jaeger_profile.py`, targets the 15-key 5×3 model `20GAA9902` by default. Check the device before using that layout. For another layout, adapt the key map and verify it against the physical device. Check for application-specific profiles that could override the default for this device, and preserve unrelated profiles.
2. Confirm the local plugin is installed and matches the repository's manifest. Import a new profile only when an appropriate one isn't already present. Generate an additive archive with `python3 tools/stream-deck/build_jaeger_profile.py /private/tmp/Jaeger-Only.streamDeckProfile`, using a fresh output path, then open the archive in Elgato's editor. Select **Jaeger Only**, then use Preferences → Profiles → **Make this my default profile**. Do not restore a full-device backup just to import a profile.
3. If the grid shows question marks after binding the keys, reload the Elgato app if authorized. Do not restart the Jaeger Gateway or Droid bridge to fix editor registration. Check `~/Library/Logs/ElgatoStreamDeck/com.jaegerai.control0.log` and Elgato's `StreamDeck.log` for successful plugin startup or a crash loop. Test using Elgato's bundled Node, not just the system Node. Bundled Node 20 can lack the global `WebSocket` unless explicitly enabled.
4. Verify the profile is active and default, the grid contains only Jaeger keys, the plugin stays running, and the active loopback `GET /deck/state` responds. The plugin tries the Droid bridge on 8799 then the Nexus candidates on 8798 and 8788. Do not silently target a different agent, restart a live service, trigger device motion, change mic/camera state, or toggle E-Stop just to test. Report an unavailable bridge separately from successful profile installation. Physical keypress acceptance needs the owner's observation or an authorized non-motion test.
