# ACI Tool Design & Context Engineering Rules (JaegerAI)

Synthesized from Anthropic (*Building Effective Agents*, *Effective Context Engineering*, *Writing Effective Tools for AI Agents*), `pydantic/pydantic-ai`, `openai/codex`, and `jaeger-module-agent`.

## 1. Workflows First, Open-Ended Agents Second
- Use **deterministic Python routing/code** for predictable classification, hardware state lookup, permission checks, and toolset selection.
- Reserve the LLM for reasoning, synthesis, and ambiguous decisions — never force the LLM to guess which of 145 tools exists.

## 2. Domain Toolset Architecture (Replacing Flat 145-Tool Catalogs)
Group tools into **<= 8 orthogonal, non-overlapping Domain Toolsets** (`<= 15` tools each):
1. `core_chat`: memory recall/remember, web_search/fetch, self_health, tool_search (escape hatch).
2. `coding_workspace`: read_file, write_file, edit_file, apply_patch, glob, search_files, shell, execute_code, index/search_workspace.
3. `droid_vision`: droid_look, droid_act (including gimbal gestures), identify_room_people, remember_person, live_vision_start/stop/status.
4. `home_control`: HomeKit / HomeClaw lighting, scenes, rooms, desk_light.
5. `apple_pim`: Mail, Calendar, Reminders, Notes, Messages, Contacts, Photos, Music/TV, Shortcuts.
6. `media_browser`: open_in_browser, send_chat_media, audio_output, watch_along_recall, YouTube tools.
7. `remote_nodes`: remote_discover, remote_connect, remote_exec, tailscale_peers/connect.
8. `memory_goals_schedule`: persistent_goals, propose_work_plan, scheduled jobs, session management, delegate_task.

### Hard ACI Checklist for Every Tool
- [ ] **No overlap:** A human engineer can pick the exact right tool in < 3 seconds.
- [ ] **Strict schema:** Typed enums, explicit SI units (`_s`, `_ms`, `_deg`, `_pct`), concise docstrings explaining *when* to use AND *when not* to use the tool.
- [ ] **Bounded output:** Truncate/summarize large payloads so one tool output cannot poison the context window ("context rot").
- [ ] **Actionable error:** Return `{"ok": False, "error": "<code>", "hint": "<exact next step>"}` instead of raw stack traces or silent booleans.
- [ ] **Prompt-schema parity:** Every tool name mentioned in any prompt block MUST be present in the active tool schemas for that turn (verified by CI test).

## 3. Composable Context Assembly (Replacing Global Prompt Soup)
Structure every model turn into 3 clean tiers (preserving KV prefix caching):
1. **Tier 1 — Immutable Core Identity (`< 1,200` tokens):** Identity, tone, safety truth, and minimal universal operating discipline. Zero per-feature band-aids.
2. **Tier 2 — Active Domain Guidance (`< 600` tokens):** Only the concise 3–5 line operating rules paired with the currently routed Domain Toolset(s), formatted with clear section headers / XML tags.
3. **Tier 3 — Volatile Per-Turn State (Trailing Suffix):** Live clock, active hardware/room state (e.g. `camera=awake`, `homekit=connected`, `droid_ptz=ready`), and hot `SharedCameraHub` frame when vision is active.
