# JaegerAI Product Truth Table

Authoritative status of what is **implemented & verified** today vs. **next operational milestones**.

| Capability | Status | Evidence |
|---|---|---|
| **Modular 30-Python + 6-UI Architecture** | Verified | `scripts/jaeger-build.py all` (9 backend/frontend/hygiene gates, AST layering guard, external Vite build) |
| **Persistent 24/7 Cognitive Life Loop & World Model** | Verified | `jaeger-cognition` running on Gateway startup (`/v1/cognition/state`, `/v1/cognition/perceive`, `/v1/cognition/autodream`) |
| **User-Owned Identity & Character Overlays** | Verified | `IdentityStore` (`~/.jaeger/identity.json`, `/v1/identity`, zero hardcoded founder identity) |
| **32 GB Resource Governor & E-Stop Cascade** | Verified | `ResourceGovernor` + 3-tier priority scheduler + E-Stop cascading across Governor, Droid, Minecraft & JP01 |
| **6-Tab Studio UI + Nexus Pill-Bot / 3D VRM Avatar** | Verified | Built & served live (`:8790` / `:8798`) with Pill-Bot 2.5D Canvas2D default, Kokoro viseme timelines, VRM upload, and iPhone Safari photo vision |
| **Autonomous Business Team & YouTube Studio** | Verified | 8 roles, spend caps, approval gates, 32 GB phased research planner, OpenTimelineIO `.otio` export, Media Archive |
| **Host Droid Mode (`Insta360 Link 2` + Mic + Speakers)** | Verified (Discovery + Capture API) | Live `/v1/droid/devices?refresh=1` detects connected gimbal camera, mics & speakers; motorized USB XU movement uses optional external `linkctl` |
| **Headless Minecraft Embodiment + Voyager Primitives** | Verified (Bridge + Skill Library) | Vendored Mineflayer bridge + 11 MIT Voyager JS primitives + SQLite WAL checkpoints & skill library; live LAN Minecraft server soak test is next |
| **Full-Duplex Voice & Live Camera VLM Soak Test** | Partial | 10-turn barge-in bridge tested in Python; continuous live microphone/speaker daemon & live OBS/Resolve MCP production runs are next |
