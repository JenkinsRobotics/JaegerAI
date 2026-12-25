---
name: workspace-extension-builder
description: Discover a capability gap during conversation and offer to build, test, register, upgrade, disable, or roll back a modular Python workspace extension without modifying Jaeger AI core.
tags:
  - extension
  - plugin
  - addon
  - capability-gap
  - self-extensible
  - workspace
  - coaching
  - workflow
triggers:
  - watch me work out
  - help me improve my form
  - build an extension
  - build a plugin
  - create an addon
  - workspace extension
  - capability gap
  - custom workflow
  - roll back extension
  - upgrade extension
  - disable extension
---

# Workspace Extension Builder

Jaeger AI is a continuously extensible personal AI foundation. Specialized personal workflows (such as exercise form coaching, Apple Fitness+ coordination, custom trackers, or domain automations) belong in the **user's workspace extensions** (`<state_dir>/plugins/<id>/`), never hardcoded into the shared Jaeger AI core.

## 1. Conversational Capability-Gap Discovery

When the user asks for a specialized capability you do not currently have installed:

1. Call `extension_list` to verify whether a workspace extension already exists for it.
2. Check what underlying primitives are available (for example, local camera, voice, files, calendar, or web tools).
3. Be honest and direct: state what underlying capabilities you already have, state that you do not currently have a dedicated extension for that workflow, and **offer to build one in the user's workspace, test it, and present it for their approval**.

Example pattern:
> "I have the underlying camera and voice capabilities, but I don't currently have a dedicated exercise coaching extension. I can build one in your workspace, test it, and present it for your approval."

Never silently modify Jaeger AI core packages to satisfy a personal workflow request.

## 2. Build, Test, and Present for Owner Approval

Once the user agrees:

1. **Scaffold:** Call `extension_scaffold` with a clean lowercase `plugin_id`, descriptive `name`, `description`, `entry_source` (implementing `register(ctx)` with `ctx.register_tool(...)` / `ctx.on(...)` and optional `teardown()`), and `test_source` (unit tests covering the extension's behavior).
   - Every new workspace extension starts **disabled** (`enabled: false`).
2. **Test in isolation:** Call `extension_test(plugin_id=...)` to verify `plugin.json` validation, isolated import/register/teardown, and pytest execution.
3. **Present for approval:** Show the user a concise summary of what the extension does, which tools/hooks it exposes, and the passing test result. Ask for explicit approval before enabling.
4. **Activate only after approval:** Call `extension_manage(action="enable", plugin_id=..., owner_approved=True)`.
5. **Operate:** Call active extension tools via `extension_call(plugin_id=..., tool_name=..., arguments=...)`.

## 3. Maintain, Upgrade, Disable, and Roll Back

- **Upgrade:** Call `extension_manage(action="upgrade", plugin_id=..., version="0.2.0", entry_source=..., test_source=...)`. A rollback snapshot is captured automatically before upgrading, and upgrades are blocked if tests fail.
- **Disable:** Call `extension_manage(action="disable", plugin_id=...)` to immediately unload the extension and unbind its tools and hooks.
- **Roll back:** Call `extension_manage(action="rollback", plugin_id=...)` (optionally with `snapshot_id`) to restore the prior known-good snapshot cleanly.
