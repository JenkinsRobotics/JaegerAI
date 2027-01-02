# Jaeger Extension Guide

Jaeger AI is a **continuously extensible personal AI foundation**. Add specialized personal workflows, tools, hooks, providers, and device adapters through **modular workspace extensions** — never by modifying Jaeger AI core packages for a personal workflow.

Status of this surface: **IMPLEMENTED & VERIFIED** for modular Python workspace extensions (`PluginRuntime` + `workspace_extensions` + authorized agent tools + HTTP API).

---

## 1. Modular Python Workspace Extensions (Primary Path)

Every user's workspace extensions live under `<state_dir>/plugins/<plugin_id>/` (typically `~/.jaeger/plugins/<plugin_id>/`) and never require modifying or rebuilding the shared Jaeger AI core.

### Layout

```text
~/.jaeger/plugins/exercise-coach/
  plugin.json          # Manifest (id, name, version, description, entry, hooks, tools, settings_schema)
  extension.py         # Entry module exposing register(ctx) and optional teardown()
  test_extension.py    # Isolated pytest suite run before enabling or upgrading
```

Rollback snapshots are stored automatically under `~/.jaeger/plugins/.snapshots/<plugin_id>/<snapshot_id>/` (retaining the latest 10 known-good versions).

### Extension Python Contract

```python
def register(ctx):
    ctx.register_tool(
        "coach_cue",
        _coach_cue,
        description="Return a form cue for an exercise.",
        parameters={"type": "object", "properties": {"exercise": {"type": "string"}}},
        read_only=True,
    )
    ctx.on("on_config_change", _on_config_change)

def _coach_cue(arguments):
    exercise = str((arguments or {}).get("exercise") or "squat").strip()
    return {"exercise": exercise, "cue": f"Keep a neutral spine during {exercise}."}

def teardown():
    pass
```

Supported lifecycle hooks: `on_session_start`, `on_message`, `on_tool_call`, `on_routine_run`, `on_config_change`.

---

## 2. Full Extension Lifecycle (Agent Tools & HTTP API)

| Lifecycle Stage | Authorized Agent Tool | Gateway HTTP Endpoint | Safety Guarantee |
| :--- | :--- | :--- | :--- |
| **Discover** | `extension_list` | `GET /v1/plugins`, `GET /v1/plugins/tools` | Owner-scoped read-only |
| **Create / Scaffold** | `extension_scaffold` | `POST /v1/plugins/create` | Starts **disabled** (`enabled: false`); strict path & manifest validation |
| **Test (Isolated)** | `extension_test` | `POST /v1/plugins/{id}/test` | Runs isolated import + `pytest` in a subprocess without mutating live state |
| **Enable (Approve)** | `extension_manage(action="enable", owner_approved=True)` | `PUT /v1/plugins/{id}` | **Fail-closed:** requires explicit owner approval before activating |
| **Operate** | `extension_call` | `POST /v1/plugins/{id}/tools/{tool}` | Callable only while enabled & loaded; faults isolated to extension health |
| **Upgrade** | `extension_manage(action="upgrade", version=...)` | `POST /v1/plugins/{id}/upgrade` | Runs tests first; auto-snapshots prior version; auto-rolls back if live reload fails |
| **Disable** | `extension_manage(action="disable")` | `PUT /v1/plugins/{id}` | Immediately calls `teardown()` and unbinds all hooks and tools |
| **Roll Back** | `extension_manage(action="rollback", snapshot_id=...)` | `POST /v1/plugins/{id}/rollback` | Restores prior known-good files + config from `.snapshots/` |

---

## 3. Typed Swappable Extension Slots (`ctx.register_slot`)

Workspace extensions can also register drop-in providers for typed platform slots via `ExtensionSlotRegistry` (`jaeger_gateway.extension_slots`). Core defaults are registered separately via `register_default(...)` and can never be removed by plugin teardown.

### Supported Slot Types (`SLOT_TYPES`)

`guardrail`, `router`, `orchestrator`, `engine`, `sandbox`, `connector`, `channel`, `skill_importer`, `optimizer`, `browser_grounding`, `speech`, `native_accel`.

### Registering a Slot Provider

```python
class CustomGuardrail:
    def check(self, prompt: str) -> dict:
        return {"allowed": "forbidden" not in prompt.lower()}

def register(ctx):
    ctx.register_slot(
        "guardrail",
        "custom-guard",
        CustomGuardrail(),
        priority=150,
        description="Custom keyword guardrail",
        capabilities=("prompt_check",),
    )
```

### Fail-Safe Fallback & Hot-Swapping (`/v1/plugins/slots`)

- **Auto-revert on disable/teardown:** Disabling, unloading, or uninstalling a plugin automatically unregisters all its slots and reverts any affected active slot back to the built-in core default.
- **Fault isolation (`invoke_safe`):** If an active addon provider raises during `invoke_safe(slot_type, method_name, *args, **kwargs)`, Jaeger logs the exception, marks the provider unhealthy (`healthy=False`, increments `fault_count`, records `last_error`), and automatically falls back to the built-in core default.
- **Persistent hot-swapping:** Active selections persist to `<state_dir>/extension_slots.json` and are controlled via owner-authenticated Gateway endpoints:
  - `GET /v1/plugins/slots` (optional `?slot_type=<type>`) — inspect all slots, active providers, and health.
  - `PUT /v1/plugins/slots/{slot_type}` with `{"name": "<provider_or_default>"}` — hot-swap the active provider (local owner only).
  - `DELETE /v1/plugins/slots/{slot_type}` — revert the slot to the built-in core default (local owner only).

---

## 4. Conversational Capability-Gap Workflow

Guided by [skills/workspace-extension-builder/SKILL.md](../skills/workspace-extension-builder/SKILL.md):

1. When a user asks for a specialized capability Jaeger lacks (for example, *"Can you watch me work out and help me improve my form?"*), Jaeger checks `extension_list` and its available primitives.
2. Jaeger honestly states what underlying capabilities exist (e.g., local camera and voice) and offers to build, test, and present a workspace extension for approval.
3. On confirmation, Jaeger scaffolds the extension, runs `extension_test`, reports results, and enables it only after explicit owner approval.

---

## 5. Other Platform Extension Contracts

| Extension Surface | Contract | Validate |
| :--- | :--- | :--- |
| Built-in Gateway adapters | `jaeger_gateway.extensions.ExtensionRegistry` (`/v1/extensions*`) | `packages/jaeger-gateway/tests/test_extensions.py` |
| Capability package manifest | `jaeger_ai.core.capabilities.manifest.CapabilityManifest` | `jaeger capability validate <dir>` |
| Provider / model | `canonical_runtime_inventory()` + `CognitionProfile` | `jaeger provider doctor` |
| Device / node | `jaeger_ai.contract.schemas.Device` + `DeviceRegistry` | `jaeger device inspect` |

## What You Must Not Do

- Do not modify Jaeger AI core packages for a personal workflow — build a workspace extension instead.
- Do not write Gateway SQLite directly from a client.
- Do not bypass owner approval when activating a newly created workspace extension.
- Do not store secrets or API keys in `settings_schema` (blocked automatically by `SENSITIVE_KEY_RE`).

## Creator examples

[YouTube Director and Generative Studio](CREATOR_MARKET.md) are optional Market plugins. They demonstrate resumable video study, editing with original footage and local image generation under a shared model lease.

## Adding a Work studio

A trusted Python plugin can expose a local tool in **Work → Studios**. See the [script timer example](../examples/studios/reading_time.py). Give its source to `extension_scaffold` as `entry_source`, name the tool in `tools`, run `extension_test` and review the code before enabling it in **Settings → Plugins**. A studio needs no client rebuild. Use a separate declaration for each action.

```python
ctx.register_studio(
    "reading_time",
    title="Script timer",
    action="Estimate duration",
    fields={"script": "Narration", "pace": "Words per minute"},
    multiline=["script"],
)
```

Register the callable with `ctx.register_tool` first. The host derives controls from its parameter schema. Include all required fields. Supported types are string, string enum, integer, number, boolean and JSON array. Check nested data, input semantics and permissions in the handler. Return a JSON result or an error with `ok=False` and a useful `hint`. Use `jaeger_tools.registry.tool_checkpoint(message)` between stages for progress and cooperative cancellation.

The client renders plain text and native controls. The local Gateway runs enabled Python plugins in process with host privileges. Only enable trusted code. Keep secrets, account actions, publication and approvals out of studio declarations. Inputs and results are retained in the profile database. For inline previews, return an absolute `path` to a uniquely named MP4, WebM, WAV, JPEG, PNG or WebP directly under `creator-drafts` or `generated-images` in the profile. Symlinks and hard links are rejected. Files stay in their original folders.

Chat tool calls and Work submissions share the same history. A card belongs to the session that invoked the tool. A project started outside a chat stays in Work. Leaving a tab keeps its draft in memory. Closing a tab or reloading discards unsent edits. Submitted versions persist, including after disablement. Disabling removes the plugin's editors and shortcuts, requests cancellation and retains completed results in **Library → Studio outputs**. A stopped Gateway marks interrupted jobs on recovery and never automatically repeats a render.
