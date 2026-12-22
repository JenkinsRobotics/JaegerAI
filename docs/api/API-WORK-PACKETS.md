# Jaeger | API work packets · 0d6cfba6d
Planning only. STUB means missing at baseline, not a working route. Recheck the current registry before assigning. Each exact operation below is its own tracking key. No unattended dispatch.

## Reusable assignment prompt
Take ONE packet below. Compare the installed Hermes handler and a synthetic client transaction against Jaeger. Record method, input fields, response or frame sequence, error codes, role, profile scope, backend module and side effects. Reuse native Jaeger services, no runtime dependence on Hermes. Write a failing behavior test first. Replace only that operation’s placeholder; no catch-all or fabricated success. Prove allowed behavior and denied behavior separately. Test restart for persistence, reconnect/cancel for streams, and profile isolation. Keep billing, credentials and external actions inert unless separately authorized. Run offline with dummy data. Return diff, exact tests and remaining gaps. Independent QA must reproduce on the same revision before changing status to VERIFIED. Do not deploy.

## Candidate only — desktop owner, verify separately for phone
- [ ] `GET /api/plugins/kanban/board`
- [ ] `GET /api/plugins/kanban/tasks/{task_id}`
- [ ] `PATCH /api/plugins/kanban/tasks/{task_id}`
- [ ] `POST /api/plugins/kanban/tasks`
- [ ] `POST /api/plugins/kanban/tasks/{task_id}/comments`

### JR-001 · agents
- [ ] STUB `agents.list`

### JR-002 · projects
- [ ] STUB `projects.add_folder`
- [ ] STUB `projects.remove_folder`
- [ ] STUB `projects.set_primary`

### JR-003 · projects
- [ ] STUB `projects.update`

### JR-004 · tools
- [ ] STUB `tools.list`

### JR-005 · toolsets
- [ ] STUB `toolsets.list`

### JR-006 · 
- [ ] STUB `GET /auth/callback`
- [ ] STUB `GET /dashboard-plugins/@{profile}/{plugin_name}/{file_path:path}`
- [ ] STUB `GET /dashboard-plugins/{plugin_name}/{file_path:path}`

### JR-007 · billing
- [ ] STUB `billing.auto_reload`
- [ ] STUB `billing.charge`
- [ ] STUB `billing.charge_status`

### JR-008 · billing
- [ ] STUB `billing.keep_going_on_credits`

### JR-009 · config
- [ ] STUB `PUT /api/config`

### JR-010 · credentials
- [ ] STUB `POST /api/credentials/pool`

### JR-011 · dashboard
- [ ] STUB `DELETE /api/dashboard/agent-plugins/{name:path}`
- [ ] STUB `GET /api/dashboard/plugins/auto-update`
- [ ] STUB `GET /api/dashboard/plugins/rescan`

### JR-012 · dashboard
- [ ] STUB `POST /api/dashboard/plugins/{name:path}/visibility`
- [ ] STUB `PUT /api/dashboard/plugin-providers`

### JR-013 · fs
- [ ] STUB `GET /api/fs/export-report/preflight`

### JR-014 · gateway-connections
- [ ] STUB `DELETE /api/gateway-connections/{connection_id}/oauth`
- [ ] STUB `DELETE /api/gateway-connections/{connection_id}/ssh`
- [ ] STUB `GET /api/gateway-connections/{connection_id}/ssh`

### JR-015 · gateway-connections
- [ ] STUB `POST /api/gateway-connections/last-used`
- [ ] STUB `POST /api/gateway-connections/launch-mode`

### JR-016 · groups
- [ ] STUB `groups.context`
- [ ] STUB `groups.demote`
- [ ] STUB `groups.log`

### JR-017 · groups
- [ ] STUB `groups.rename`
- [ ] STUB `groups.replica_state`
- [ ] STUB `groups.replicate`

### JR-018 · kanban.assignees
- [ ] STUB `GET /api/plugins/kanban/assignees`

### JR-019 · kanban.attachments
- [ ] STUB `DELETE /api/plugins/kanban/attachments/{attachment_id}`
- [ ] STUB `GET /api/plugins/kanban/attachments/{attachment_id}`

### JR-020 · kanban.boards
- [ ] STUB `DELETE /api/plugins/kanban/boards/{slug}`
- [ ] STUB `PATCH /api/plugins/kanban/boards/{slug}`
- [ ] STUB `POST /api/plugins/kanban/boards`

### JR-021 · kanban.boards
- [ ] STUB `POST /api/plugins/kanban/boards/import`
- [ ] STUB `POST /api/plugins/kanban/boards/{slug}/export`
- [ ] STUB `POST /api/plugins/kanban/boards/{slug}/switch`

### JR-022 · kanban.config
- [ ] STUB `GET /api/plugins/kanban/config`

### JR-023 · kanban.diagnostics
- [ ] STUB `GET /api/plugins/kanban/diagnostics`

### JR-024 · kanban.dispatch
- [ ] STUB `POST /api/plugins/kanban/dispatch`

### JR-025 · kanban.estimate
- [ ] STUB `POST /api/plugins/kanban/estimate`

### JR-026 · kanban.events
- [ ] STUB `WS /api/plugins/kanban/events`

### JR-027 · kanban.home-channels
- [ ] STUB `GET /api/plugins/kanban/home-channels`

### JR-028 · kanban.links
- [ ] STUB `DELETE /api/plugins/kanban/links`
- [ ] STUB `POST /api/plugins/kanban/links`

### JR-029 · kanban.model-options
- [ ] STUB `GET /api/plugins/kanban/model-options`

### JR-030 · kanban.orchestration
- [ ] STUB `GET /api/plugins/kanban/orchestration`
- [ ] STUB `PUT /api/plugins/kanban/orchestration`

### JR-031 · kanban.profiles
- [ ] STUB `GET /api/plugins/kanban/profiles`
- [ ] STUB `PATCH /api/plugins/kanban/profiles/{profile_name}`
- [ ] STUB `POST /api/plugins/kanban/profiles/{profile_name}/describe-auto`

### JR-032 · kanban.projects
- [ ] STUB `GET /api/plugins/kanban/projects`

### JR-033 · kanban.runs
- [ ] STUB `GET /api/plugins/kanban/runs/{run_id}`
- [ ] STUB `GET /api/plugins/kanban/runs/{run_id}/inspect`
- [ ] STUB `POST /api/plugins/kanban/runs/{run_id}/terminate`

### JR-034 · kanban.stats
- [ ] STUB `GET /api/plugins/kanban/stats`

### JR-035 · kanban.tasks
- [ ] STUB `DELETE /api/plugins/kanban/tasks/{task_id}`
- [ ] STUB `DELETE /api/plugins/kanban/tasks/{task_id}/home-subscribe/{platform}`
- [ ] STUB `GET /api/plugins/kanban/tasks/{task_id}/attachments`

### JR-036 · kanban.tasks
- [ ] STUB `GET /api/plugins/kanban/tasks/{task_id}/log`
- [ ] STUB `POST /api/plugins/kanban/tasks/bulk`
- [ ] STUB `POST /api/plugins/kanban/tasks/{task_id}/attachments`

### JR-037 · kanban.tasks
- [ ] STUB `POST /api/plugins/kanban/tasks/{task_id}/decompose`
- [ ] STUB `POST /api/plugins/kanban/tasks/{task_id}/estimate`
- [ ] STUB `POST /api/plugins/kanban/tasks/{task_id}/home-subscribe/{platform}`

### JR-038 · kanban.tasks
- [ ] STUB `POST /api/plugins/kanban/tasks/{task_id}/reassign`
- [ ] STUB `POST /api/plugins/kanban/tasks/{task_id}/reclaim`
- [ ] STUB `POST /api/plugins/kanban/tasks/{task_id}/specify`

### JR-039 · kanban.workers
- [ ] STUB `GET /api/plugins/kanban/workers/active`

### JR-040 · kanban.workflow
- [ ] STUB `GET /api/plugins/kanban/workflow`

### JR-041 · learning
- [ ] STUB `learning.delete`
- [ ] STUB `learning.detail`
- [ ] STUB `learning.edit`

### JR-042 · mcp
- [ ] STUB `mcp.servers.add`
- [ ] STUB `mcp.servers.oauth.callback`
- [ ] STUB `mcp.servers.oauth.cancel`

### JR-043 · mcp
- [ ] STUB `mcp.servers.oauth.poll`
- [ ] STUB `mcp.servers.oauth.start`
- [ ] STUB `mcp.servers.remove`

### JR-044 · mcp
- [ ] STUB `mcp.servers.set_api_key`
- [ ] STUB `mcp.servers.status`
- [ ] STUB `mcp.servers.test`

### JR-045 · memory
- [ ] STUB `PUT /api/memory/provider`

### JR-046 · messaging
- [ ] STUB `DELETE /api/messaging/telegram/onboarding/{pairing_id}`
- [ ] STUB `DELETE /api/messaging/whatsapp/onboarding/{pairing_id}`
- [ ] STUB `GET /api/messaging/relay/link/{code}`

### JR-047 · plugins
- [ ] STUB `plugins.list`

### JR-048 · process
- [ ] STUB `process.stop`

### JR-049 · providers
- [ ] STUB `DELETE /api/providers/oauth/sessions/{session_id}`
- [ ] STUB `DELETE /api/providers/oauth/{provider_id}`
- [ ] STUB `GET /api/providers/oauth/nous/handoff`

### JR-050 · reload
- [ ] STUB `reload.env`

### JR-051 · session
- [ ] STUB `session.delete`
- [ ] STUB `session.redirect`
- [ ] STUB `session.steer`

### JR-052 · subscription
- [ ] STUB `subscription.change`
- [ ] STUB `subscription.resume`
- [ ] STUB `subscription.state`

### JR-053 · subscription
- [ ] STUB `subscription.upgrade`

### JR-054 · usage
- [ ] STUB `usage.bars`

### JR-055 · webhooks
- [ ] STUB `POST /api/webhooks/enable`
