# JaegerAI Extension: Worldview (`jaeger-worldview`)

Worldview is an optional, independently toggleable JaegerAI geospatial globe extension integrated into the Nexus Workbench and backed by Gateway-owned session state, typed events, and scoped read/UI-focus agent tools.

## Architecture Boundaries

- **Core Isolation:** `packages/jaeger-worldview` has zero dependency on `jaeger_ai`, `jaeger_agent`, or `jaeger_os`. Disabling or removing Worldview leaves Jaeger Core, the Agent Loop, Model Management, Memory, Skills, Hermes iOS compatibility, and Nexus Workbench 100% functional.
- **Gateway Source of Truth:** The Gateway owns event records, validation, per-session selection/layer/focus state, and command receipts (`accepted` / `delivered` / `applied`). Nexus renders state and sends user intents; Jaeger interacts strictly through typed Gateway tools and events—never by scraping the DOM.
- **Swappable Renderer (`GlobeRenderer`):** The initial vertical slice uses Nexus's existing `three` dependency behind a clean `GlobeRenderer` interface (`mount`, `setEvents`, `setSelected`, `focusEvent`, `setLayerVisibility`, `setReducedMotion`, `resize`, `dispose`) with lazy loading, idle/hidden pause, full GPU cleanup, and an accessible non-WebGL event-list fallback. CesiumJS can be added later as a second `GlobeRenderer` implementation without changing Gateway or agent contracts.

## Gateway Contracts

- `GET /v1/worldview/state?session_id=<id>` (`Cache-Control: no-store`, owner-guarded)
- `POST /v1/worldview/select` (`Cache-Control: no-store`, owner-guarded)
- `POST /v1/worldview/command` (`Cache-Control: no-store`, owner-guarded)
- `POST /v1/worldview/ack` (`Cache-Control: no-store`, owner-guarded — client applied receipt)
- `POST /v1/worldview/presence` (`Cache-Control: no-store`, owner-guarded — client attach/detach)
- `/v1/rpc/ws` pushed events via `SessionEventHub`: `worldview.eventSelected`, `worldview.command`
- Supported commands: `worldview.focusEvent`, `worldview.setLayerVisibility`

## Agent Tools (Scoped Read & UI-Focus Only)

- `worldview_get_selected_event`
- `worldview_list_events`
- `worldview_focus_event`
- `worldview_set_layer_visibility`

All tools respect `PolicyEngine`, session ownership, and E-Stop, and never perform external network requests or host computer control.
