# Nexus footer — shared gateway contracts

Client only. `FooterAPI` in types.ts and `RestClient.footer` in rest.ts are the integration points. Existing project and default directory reads: GET /v1/workspace/projects and /v1/workspace/fs/default-cwd. Missing server support must not be interpreted as success.

Pending server connections:

- GET /v1/notifications → items: {id,title,body,unread}[]; POST /v1/notifications/read {ids} and /v1/notifications/dismiss {id} → ok:true.
- POST /v1/account/sign-in {return_to:"/"} → path under /v1/account/ on the same origin. Jaeger auth only.
- PUT /v1/workspace/cwd {session_id,path} → session_id,cwd; POST /v1/workspace/reveal {path} → ok:true. Validate allowed roots and local access.
- PUT /v1/approvals/mode {mode:manual|smart|off} → mode. Require owner authorization and independent GET /health approval_mode confirmation; autonomy_mode is not the same setting.
- GET /v1/updates/{client|backend} → latest,available,notes; POST /v1/updates/{client|backend}/apply {version} → accepted:true. Require authorization and verified releases. Acceptance does not imply installation.
- GET /health optional fields: workspace_cwd, unread_notifications, account_name, approval_mode, status_metrics (display strings keyed by running-timer, context-usage, cache-hit-rate, prompt-cache, tokens-per-second, session-timer, plan-usage). System resources use the existing monitor. Missing metrics display a dash.
