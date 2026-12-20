# JaegerAI 0.0.9 Public Beta — Known Limitations

This is a **public beta** release. Every limitation below is documented transparently so customers know what is production-tested versus experimental:

1. **Experimental Local Perception Features:** Watch Along, continuous ambient perception, enrolled speaker/face identification, and full-duplex local voice conversation are labeled **Experimental** and disabled by default. Local Apple Silicon benchmarks (Gemma 4 E4B, Qwen 4 35B A3B, MiniCPM-o 4.5, LFM3 Omni) support lightweight perception and transcription, not primary cloud-grade reasoning or full-duplex voice.
2. **macOS Code Signing / Gatekeeper:** Community builds use ad-hoc signing (`codesign --sign -`) until Apple Developer ID notarization credentials are configured in release CI. On first launch of an unsigned download, macOS may ask you to confirm opening via *System Settings → Privacy & Security*.
3. **Physical iPhone Cellular Qualification:** The Hermes iPhone HTTP/WebSocket bridge and Tailscale Serve endpoints are automated-tested and live-probed over `*.ts.net`, while final end-to-end physical iPhone cellular sign-off requires testing on a customer's physical iPhone with the App Store Hermes Agent app.
4. **Live Cloud Subscription OAuth Sign-In:** Subscription qualification contracts and usage/failover guards are fully automated-tested; individual live OAuth sign-ins for ChatGPT, Grok, Gemini, and Claude depend on each provider's current OAuth/subscription eligibility terms and interactive customer consent.
5. **32 GB Apple Silicon Memory Envelope:** Only one heavy local model (e.g., Qwen4 35B with SSD offload) may reside in memory at once; heavy coding and complex reasoning default to your connected cloud subscription.
6. **Hardware-Optional Modules:** Droid/PTZ embodiment, Stream Deck plugins, and Minecraft embodiment remain optional add-ons and are disabled by default on stock installations.
