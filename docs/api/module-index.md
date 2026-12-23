# JaegerAI 803-API Complete Surface Index

Generated against `0.0.9-dev` commit `4384b7bb8` from [`registry.json`](registry.json).

> **Honesty rule:** `repo_status` is static source matching only. `verification_level` separates `registered`, `reachable`, `auth_verified`, `behavior_verified`, and `recovery_verified`. `verified` is `true` ONLY for `behavior_verified` or `recovery_verified` — an authorization rejection (`403` / `4003`) records `auth_verified` with `verified=false`.

## Intelligence (18)

| Surface | Operation | Feature | iOS | Repo Status | Verification Level | Verified |
| --- | --- | --- | :---: | --- | --- | :---: |
| Web routes | `DELETE /api/local-models/models/{model_id}` | `local-models` |  | `honest_error` | `auth_verified` | `false` |
| Web routes | `GET /api/local-models/catalog` | `local-models` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/local-models/hardware` | `local-models` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/local-models/jobs` | `local-models` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/local-models/jobs/{job_id}` | `local-models` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/local-models/search` | `local-models` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/local-models/search/files` | `local-models` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/local-models/status` | `local-models` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `POST /api/local-models/activate` | `local-models` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `POST /api/local-models/download` | `local-models` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `POST /api/local-models/download-browsed` | `local-models` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `POST /api/local-models/download/pause` | `local-models` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `POST /api/local-models/download/resume` | `local-models` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `POST /api/local-models/eject` | `local-models` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `POST /api/local-models/quickstart` | `local-models` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `POST /api/local-models/runtime/install` | `local-models` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `POST /api/local-models/server` | `local-models` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `POST /api/local-models/sideload` | `local-models` |  | `registered` | `behavior_verified` | `true` |

## Perception (12)

| Surface | Operation | Feature | iOS | Repo Status | Verification Level | Verified |
| --- | --- | --- | :---: | --- | --- | :---: |
| Web routes | `GET /api/audio/elevenlabs/voices` | `audio` |  | `honest_error` | `auth_verified` | `false` |
| Web routes | `GET /api/audio/voice-config` | `audio` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/audio/voice-live/gemini/models` | `audio` |  | `honest_error` | `auth_verified` | `false` |
| Web routes | `GET /api/audio/voice-live/status` | `audio` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `POST /api/audio/speak` | `audio` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `POST /api/audio/stt-lease` | `audio` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `POST /api/audio/transcribe` | `audio` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `POST /api/audio/tts-lease` | `audio` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `POST /api/audio/voice-live/release` | `audio` |  | `honest_error` | `auth_verified` | `false` |
| Web routes | `POST /api/audio/voice-live/session` | `audio` |  | `honest_error` | `auth_verified` | `false` |
| Web routes | `WS /api/audio/speak-stream` | `audio` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `WS /api/audio/transcribe-stream` | `audio` |  | `registered` | `behavior_verified` | `true` |

## Memory (65)

| Surface | Operation | Feature | iOS | Repo Status | Verification Level | Verified |
| --- | --- | --- | :---: | --- | --- | :---: |
| EVENTS | `session.control.update` | `session` |  | `referenced_in_source` | `behavior_verified` | `true` |
| EVENTS | `session.info` | `session` |  | `referenced_in_source` | `behavior_verified` | `true` |
| EVENTS | `session.reclaimed` | `session` |  | `referenced_in_source` | `behavior_verified` | `true` |
| EVENTS | `session.resume_progress` | `session` |  | `referenced_in_source` | `behavior_verified` | `true` |
| EVENTS | `session.title` | `session` |  | `referenced_in_source` | `behavior_verified` | `true` |
| EVENTS | `session.usage` | `session` | yes | `referenced_in_source` | `behavior_verified` | `true` |
| EVENTS | `sessions.changed` | `sessions` |  | `referenced_in_source` | `behavior_verified` | `true` |
| METHODS | `session.activate` | `session` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `session.active_list` | `session` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `session.archive` | `session` |  | `handled` | `behavior_verified` | `true` |
| METHODS | `session.branch` | `session` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `session.branch_stored` | `session` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `session.branch_whole` | `session` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `session.close` | `session` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `session.compress` | `session` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `session.context_breakdown` | `session` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `session.control` | `session` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `session.control.read` | `session` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `session.create` | `session` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `session.cwd.set` | `session` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `session.delete` | `session` |  | `handled` | `auth_verified` | `false` |
| METHODS | `session.events.since` | `session` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `session.events.stats` | `session` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `session.foreign.import` | `session` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `session.foreign.list` | `session` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `session.foreign.preview` | `session` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `session.history` | `session` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `session.interrupt` | `session` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `session.list` | `session` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `session.most_recent` | `session` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `session.redirect` | `session` |  | `handled` | `behavior_verified` | `true` |
| METHODS | `session.resume` | `session` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `session.save` | `session` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `session.set_hidden` | `session` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `session.status` | `session` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `session.steer` | `session` |  | `handled` | `behavior_verified` | `true` |
| METHODS | `session.title` | `session` |  | `handled` | `behavior_verified` | `true` |
| METHODS | `session.undo` | `session` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `session.usage` | `session` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `session.workspace.move` | `session` | yes | `handled` | `behavior_verified` | `true` |
| Web routes | `DELETE /api/sessions/empty` | `sessions` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `DELETE /api/sessions/{session_id}` | `sessions` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/memory` | `memory` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/memory/providers/{name}/config` | `memory` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/sessions` | `sessions` | yes | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/sessions/empty/count` | `sessions` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/sessions/search` | `sessions` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/sessions/stats` | `sessions` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/sessions/{session_id}` | `sessions` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/sessions/{session_id}/export` | `sessions` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/sessions/{session_id}/latest-descendant` | `sessions` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/sessions/{session_id}/messages` | `sessions` | yes | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/sessions/{session_id}/messages/around` | `sessions` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/sessions/{session_id}/messages/{message_id}` | `sessions` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/sessions/{session_id}/mutation-snapshot` | `sessions` | yes | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/sessions/{session_id}/timeline` | `sessions` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `PATCH /api/sessions/{session_id}` | `sessions` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `POST /api/memory/providers/{name}/setup` | `memory` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `POST /api/memory/reset` | `memory` |  | `registered` | `auth_verified` | `false` |
| Web routes | `POST /api/sessions/bulk-delete` | `sessions` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `POST /api/sessions/import` | `sessions` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `POST /api/sessions/owner-backfill` | `sessions` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `POST /api/sessions/prune` | `sessions` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `PUT /api/memory/provider` | `memory` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `PUT /api/memory/providers/{name}/config` | `memory` |  | `registered` | `behavior_verified` | `true` |

## Learning (8)

| Surface | Operation | Feature | iOS | Repo Status | Verification Level | Verified |
| --- | --- | --- | :---: | --- | --- | :---: |
| METHODS | `learning.delete` | `learning` |  | `handled` | `behavior_verified` | `true` |
| METHODS | `learning.detail` | `learning` |  | `handled` | `behavior_verified` | `true` |
| METHODS | `learning.edit` | `learning` |  | `handled` | `behavior_verified` | `true` |
| METHODS | `learning.frames` | `learning` | yes | `handled` | `behavior_verified` | `true` |
| Web routes | `DELETE /api/learning/node` | `learning` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/learning/graph` | `learning` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/learning/node` | `learning` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `PUT /api/learning/node` | `learning` |  | `registered` | `behavior_verified` | `true` |

## Communication (43)

| Surface | Operation | Feature | iOS | Repo Status | Verification Level | Verified |
| --- | --- | --- | :---: | --- | --- | :---: |
| EVENTS | `groups.changed` | `groups` |  | `referenced_in_source` | `behavior_verified` | `true` |
| METHODS | `groups.approve` | `groups` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `groups.attachment.download` | `groups` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `groups.attachment.upload` | `groups` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `groups.capabilities` | `groups` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `groups.context` | `groups` |  | `handled` | `behavior_verified` | `true` |
| METHODS | `groups.continue` | `groups` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `groups.create` | `groups` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `groups.demote` | `groups` |  | `handled` | `behavior_verified` | `true` |
| METHODS | `groups.disband` | `groups` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `groups.discard` | `groups` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `groups.list` | `groups` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `groups.list_all` | `groups` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `groups.log` | `groups` |  | `handled` | `behavior_verified` | `true` |
| METHODS | `groups.members.update` | `groups` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `groups.peer.invite` | `groups` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `groups.peer.register` | `groups` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `groups.peer.revoke` | `groups` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `groups.promote` | `groups` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `groups.rename` | `groups` |  | `handled` | `behavior_verified` | `true` |
| METHODS | `groups.replica_state` | `groups` |  | `handled` | `behavior_verified` | `true` |
| METHODS | `groups.replicate` | `groups` |  | `handled` | `behavior_verified` | `true` |
| METHODS | `groups.retry` | `groups` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `groups.send` | `groups` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `groups.state` | `groups` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `groups.stop` | `groups` | yes | `handled` | `behavior_verified` | `true` |
| Web routes | `DELETE /api/messaging/relay/{platform}/accounts/{platform_user_id}` | `messaging` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `DELETE /api/messaging/telegram/onboarding/{pairing_id}` | `messaging` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `DELETE /api/messaging/whatsapp/onboarding/{pairing_id}` | `messaging` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/messaging/platforms` | `messaging` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/messaging/platforms/signature` | `messaging` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/messaging/relay` | `messaging` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/messaging/relay/link/{code}` | `messaging` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/messaging/telegram/onboarding/{pairing_id}` | `messaging` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/messaging/whatsapp/onboarding/{pairing_id}` | `messaging` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `POST /api/messaging/catalog/{name}/install` | `messaging` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `POST /api/messaging/platforms/{platform_id}/test` | `messaging` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `POST /api/messaging/relay/{platform}/link` | `messaging` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `POST /api/messaging/telegram/onboarding/start` | `messaging` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `POST /api/messaging/telegram/onboarding/{pairing_id}/apply` | `messaging` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `POST /api/messaging/whatsapp/onboarding/start` | `messaging` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `POST /api/messaging/whatsapp/onboarding/{pairing_id}/apply` | `messaging` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `PUT /api/messaging/platforms/{platform_id}` | `messaging` |  | `registered` | `behavior_verified` | `true` |

## Personality (46)

| Surface | Operation | Feature | iOS | Repo Status | Verification Level | Verified |
| --- | --- | --- | :---: | --- | --- | :---: |
| EVENTS | `pet.changed` | `pet` |  | `absent` | `absent` | `false` |
| EVENTS | `pet.generate.progress` | `pet` |  | `absent` | `absent` | `false` |
| EVENTS | `pet.hatch.progress` | `pet` |  | `absent` | `absent` | `false` |
| METHODS | `agents.list` | `agents` |  | `handled` | `behavior_verified` | `true` |
| METHODS | `pet.cancel` | `pet` | yes | `unsupported` | `auth_verified` | `false` |
| METHODS | `pet.cells` | `pet` | yes | `unsupported` | `auth_verified` | `false` |
| METHODS | `pet.disable` | `pet` | yes | `unsupported` | `auth_verified` | `false` |
| METHODS | `pet.export` | `pet` | yes | `unsupported` | `auth_verified` | `false` |
| METHODS | `pet.gallery` | `pet` | yes | `unsupported` | `auth_verified` | `false` |
| METHODS | `pet.generate` | `pet` | yes | `unsupported` | `auth_verified` | `false` |
| METHODS | `pet.generate.status` | `pet` | yes | `unsupported` | `auth_verified` | `false` |
| METHODS | `pet.hatch` | `pet` | yes | `unsupported` | `auth_verified` | `false` |
| METHODS | `pet.info` | `pet` | yes | `unsupported` | `auth_verified` | `false` |
| METHODS | `pet.info.meta` | `pet` | yes | `unsupported` | `auth_verified` | `false` |
| METHODS | `pet.remove` | `pet` | yes | `unsupported` | `auth_verified` | `false` |
| METHODS | `pet.rename` | `pet` | yes | `unsupported` | `auth_verified` | `false` |
| METHODS | `pet.scale` | `pet` | yes | `unsupported` | `auth_verified` | `false` |
| METHODS | `pet.select` | `pet` | yes | `unsupported` | `auth_verified` | `false` |
| METHODS | `pet.thumb` | `pet` | yes | `unsupported` | `auth_verified` | `false` |
| METHODS | `profiles.configure` | `profiles` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `profiles.create` | `profiles` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `profiles.describe` | `profiles` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `profiles.get_asset` | `profiles` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `profiles.list` | `profiles` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `profiles.set_asset` | `profiles` | yes | `handled` | `behavior_verified` | `true` |
| Web routes | `DELETE /api/profiles/{name}` | `profiles` |  | `registered` | `auth_verified` | `false` |
| Web routes | `GET /api/profiles` | `profiles` | yes | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/profiles/active` | `profiles` | yes | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/profiles/projects/tree` | `profiles` | yes | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/profiles/sessions` | `profiles` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/profiles/sessions/sidebar` | `profiles` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/profiles/{name}/desktop-overlay` | `profiles` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/profiles/{name}/setup-command` | `profiles` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/profiles/{name}/soul` | `profiles` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `PATCH /api/profiles/{name}` | `profiles` |  | `registered` | `auth_verified` | `false` |
| Web routes | `POST /api/profiles` | `profiles` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `POST /api/profiles/active` | `profiles` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `POST /api/profiles/import` | `profiles` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `POST /api/profiles/sessions/pull-requests` | `profiles` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `POST /api/profiles/{name}/describe-auto` | `profiles` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `POST /api/profiles/{name}/export` | `profiles` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `POST /api/profiles/{name}/export/download` | `profiles` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `POST /api/profiles/{name}/open-terminal` | `profiles` |  | `registered` | `auth_verified` | `false` |
| Web routes | `PUT /api/profiles/{name}/description` | `profiles` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `PUT /api/profiles/{name}/model` | `profiles` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `PUT /api/profiles/{name}/soul` | `profiles` |  | `registered` | `behavior_verified` | `true` |

## Decision-making (53)

| Surface | Operation | Feature | iOS | Repo Status | Verification Level | Verified |
| --- | --- | --- | :---: | --- | --- | :---: |
| EVENTS | `approval.cancelled` | `approval` |  | `referenced_in_source` | `behavior_verified` | `true` |
| METHODS | `approval.pending` | `approval` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `approval.received` | `approval` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `approval.respond` | `approval` | yes | `handled` | `behavior_verified` | `true` |
| SERVER_REQUESTS | `approval` | `approvals` |  | `referenced_in_source` | `behavior_verified` | `true` |
| Web routes | `DELETE /api/plugins/kanban/attachments/{attachment_id}` | `kanban` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `DELETE /api/plugins/kanban/boards/{slug}` | `kanban` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `DELETE /api/plugins/kanban/links` | `kanban` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `DELETE /api/plugins/kanban/tasks/{task_id}` | `kanban` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `DELETE /api/plugins/kanban/tasks/{task_id}/home-subscribe/{platform}` | `kanban` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/plugins/kanban/assignees` | `kanban` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/plugins/kanban/attachments/{attachment_id}` | `kanban` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/plugins/kanban/board` | `kanban` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/plugins/kanban/boards` | `kanban` | yes | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/plugins/kanban/config` | `kanban` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/plugins/kanban/diagnostics` | `kanban` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/plugins/kanban/home-channels` | `kanban` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/plugins/kanban/model-options` | `kanban` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/plugins/kanban/orchestration` | `kanban` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/plugins/kanban/profiles` | `kanban` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/plugins/kanban/projects` | `kanban` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/plugins/kanban/runs/{run_id}` | `kanban` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/plugins/kanban/runs/{run_id}/inspect` | `kanban` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/plugins/kanban/stats` | `kanban` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/plugins/kanban/tasks/{task_id}` | `kanban` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/plugins/kanban/tasks/{task_id}/attachments` | `kanban` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/plugins/kanban/tasks/{task_id}/log` | `kanban` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/plugins/kanban/workers/active` | `kanban` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/plugins/kanban/workflow` | `kanban` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `PATCH /api/plugins/kanban/boards/{slug}` | `kanban` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `PATCH /api/plugins/kanban/profiles/{profile_name}` | `kanban` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `PATCH /api/plugins/kanban/tasks/{task_id}` | `kanban` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `POST /api/plugins/kanban/boards` | `kanban` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `POST /api/plugins/kanban/boards/import` | `kanban` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `POST /api/plugins/kanban/boards/{slug}/export` | `kanban` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `POST /api/plugins/kanban/boards/{slug}/switch` | `kanban` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `POST /api/plugins/kanban/dispatch` | `kanban` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `POST /api/plugins/kanban/estimate` | `kanban` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `POST /api/plugins/kanban/links` | `kanban` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `POST /api/plugins/kanban/profiles/{profile_name}/describe-auto` | `kanban` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `POST /api/plugins/kanban/runs/{run_id}/terminate` | `kanban` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `POST /api/plugins/kanban/tasks` | `kanban` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `POST /api/plugins/kanban/tasks/bulk` | `kanban` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `POST /api/plugins/kanban/tasks/{task_id}/attachments` | `kanban` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `POST /api/plugins/kanban/tasks/{task_id}/comments` | `kanban` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `POST /api/plugins/kanban/tasks/{task_id}/decompose` | `kanban` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `POST /api/plugins/kanban/tasks/{task_id}/estimate` | `kanban` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `POST /api/plugins/kanban/tasks/{task_id}/home-subscribe/{platform}` | `kanban` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `POST /api/plugins/kanban/tasks/{task_id}/reassign` | `kanban` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `POST /api/plugins/kanban/tasks/{task_id}/reclaim` | `kanban` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `POST /api/plugins/kanban/tasks/{task_id}/specify` | `kanban` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `PUT /api/plugins/kanban/orchestration` | `kanban` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `WS /api/plugins/kanban/events` | `kanban` |  | `registered` | `behavior_verified` | `true` |

## Skills & Tools (62)

| Surface | Operation | Feature | iOS | Repo Status | Verification Level | Verified |
| --- | --- | --- | :---: | --- | --- | :---: |
| EVENTS | `skills.changed` | `skills` |  | `referenced_in_source` | `behavior_verified` | `true` |
| METHODS | `mcp.catalog` | `mcp` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `mcp.servers.add` | `mcp` |  | `handled` | `behavior_verified` | `true` |
| METHODS | `mcp.servers.list` | `mcp` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `mcp.servers.oauth.callback` | `mcp` |  | `handled` | `behavior_verified` | `true` |
| METHODS | `mcp.servers.oauth.cancel` | `mcp` |  | `handled` | `behavior_verified` | `true` |
| METHODS | `mcp.servers.oauth.poll` | `mcp` |  | `handled` | `behavior_verified` | `true` |
| METHODS | `mcp.servers.oauth.start` | `mcp` |  | `handled` | `behavior_verified` | `true` |
| METHODS | `mcp.servers.remove` | `mcp` |  | `handled` | `behavior_verified` | `true` |
| METHODS | `mcp.servers.set_api_key` | `mcp` |  | `handled` | `behavior_verified` | `true` |
| METHODS | `mcp.servers.status` | `mcp` |  | `handled` | `behavior_verified` | `true` |
| METHODS | `mcp.servers.test` | `mcp` |  | `handled` | `behavior_verified` | `true` |
| METHODS | `plugins.catalog.lookup` | `plugins` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `plugins.list` | `plugins` |  | `handled` | `behavior_verified` | `true` |
| METHODS | `plugins.manage` | `plugins` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `skills.manage` | `skills` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `skills.reload` | `skills` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `tools.configure` | `tools` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `tools.list` | `tools` |  | `handled` | `behavior_verified` | `true` |
| METHODS | `tools.show` | `tools` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `toolsets.list` | `toolsets` |  | `handled` | `behavior_verified` | `true` |
| SERVER_REQUESTS | `plugin.request` | `plugins` |  | `referenced_in_source` | `behavior_verified` | `true` |
| Web routes | `DELETE /api/mcp/oauth/flows/{flow_id}` | `mcp` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `DELETE /api/mcp/servers/{name}` | `mcp` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/mcp/catalog` | `mcp` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/mcp/oauth/callback/{server_name:path}` | `mcp` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/mcp/oauth/flows/{flow_id}` | `mcp` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/mcp/servers` | `mcp` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/skills` | `skills` | yes | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/skills/content` | `skills` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/skills/hub/official` | `skills` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/skills/hub/preview` | `skills` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/skills/hub/scan` | `skills` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/skills/hub/search` | `skills` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/skills/hub/sources` | `skills` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/skills/hub/updates` | `skills` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/tools/computer-use/status` | `tools` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/tools/terminal/backends` | `tools` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/tools/toolsets` | `tools` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/tools/toolsets/{name}/config` | `tools` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/tools/toolsets/{name}/models` | `tools` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `POST /api/mcp/catalog/install` | `mcp` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `POST /api/mcp/servers` | `mcp` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `POST /api/mcp/servers/{name:path}/auth` | `mcp` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `POST /api/mcp/servers/{name}/test` | `mcp` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `POST /api/skills` | `skills` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `POST /api/skills/hub/install` | `skills` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `POST /api/skills/hub/uninstall` | `skills` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `POST /api/skills/hub/update` | `skills` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `POST /api/tools/computer-use/permissions/grant` | `tools` |  | `registered` | `auth_verified` | `false` |
| Web routes | `POST /api/tools/toolsets/{name}/post-setup` | `tools` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `PUT /api/mcp/servers` | `mcp` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `PUT /api/mcp/servers/{name}/enabled` | `mcp` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `PUT /api/mcp/servers/{name}/tools` | `mcp` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `PUT /api/skills/content` | `skills` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `PUT /api/skills/lock` | `skills` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `PUT /api/skills/toggle` | `skills` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `PUT /api/tools/terminal/backend` | `tools` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `PUT /api/tools/toolsets/{name}` | `tools` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `PUT /api/tools/toolsets/{name}/env` | `tools` |  | `registered` | `auth_verified` | `false` |
| Web routes | `PUT /api/tools/toolsets/{name}/model` | `tools` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `PUT /api/tools/toolsets/{name}/provider` | `tools` |  | `registered` | `behavior_verified` | `true` |

## Automation (21)

| Surface | Operation | Feature | iOS | Repo Status | Verification Level | Verified |
| --- | --- | --- | :---: | --- | --- | :---: |
| EVENTS | `cron.changed` | `cron` |  | `referenced_in_source` | `behavior_verified` | `true` |
| METHODS | `cron.manage` | `cron` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `process.kill` | `process` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `process.list` | `process` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `process.stop` | `process` |  | `handled` | `behavior_verified` | `true` |
| Web routes | `DELETE /api/cron/jobs/{job_id}` | `cron` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/cron/blueprints` | `cron` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/cron/delivery-targets` | `cron` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/cron/jobs` | `cron` | yes | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/cron/jobs/paused/{draft_id}` | `cron` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/cron/jobs/{job_id}` | `cron` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/cron/jobs/{job_id}/runs` | `cron` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `POST /api/cron/blueprints/instantiate` | `cron` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `POST /api/cron/fire` | `cron` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `POST /api/cron/jobs` | `cron` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `POST /api/cron/jobs/paused/{draft_id}` | `cron` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `POST /api/cron/jobs/{job_id}/cancel` | `cron` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `POST /api/cron/jobs/{job_id}/pause` | `cron` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `POST /api/cron/jobs/{job_id}/resume` | `cron` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `POST /api/cron/jobs/{job_id}/trigger` | `cron` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `PUT /api/cron/jobs/{job_id}` | `cron` |  | `registered` | `behavior_verified` | `true` |

## Motor control (0)

_No Hermes compatibility API doors assigned to this domain (native Jaeger hardware/motor surfaces)._

## Hardware (4)

| Surface | Operation | Feature | iOS | Repo Status | Verification Level | Verified |
| --- | --- | --- | :---: | --- | --- | :---: |
| SERVER_REQUESTS | `device.authorize` | `device-bridge` |  | `referenced_in_source` | `behavior_verified` | `true` |
| SERVER_REQUESTS | `device.cancel` | `device-bridge` |  | `referenced_in_source` | `behavior_verified` | `true` |
| SERVER_REQUESTS | `device.exec` | `device-bridge` |  | `referenced_in_source` | `behavior_verified` | `true` |
| SERVER_REQUESTS | `device.release` | `device-bridge` |  | `referenced_in_source` | `behavior_verified` | `true` |

## Interfaces (307)

| Surface | Operation | Feature | iOS | Repo Status | Verification Level | Verified |
| --- | --- | --- | :---: | --- | --- | :---: |
| EVENTS | `agent.print` | `agent` |  | `referenced_in_source` | `behavior_verified` | `true` |
| EVENTS | `agent.terminal.output` | `agent` |  | `referenced_in_source` | `behavior_verified` | `true` |
| EVENTS | `background.complete` | `background` |  | `referenced_in_source` | `behavior_verified` | `true` |
| EVENTS | `bot_relay.outbox.pending` | `bot_relay` |  | `referenced_in_source` | `behavior_verified` | `true` |
| EVENTS | `browser.progress` | `browser` |  | `referenced_in_source` | `behavior_verified` | `true` |
| EVENTS | `btw.complete` | `btw` |  | `referenced_in_source` | `behavior_verified` | `true` |
| EVENTS | `connection.request` | `connection` |  | `referenced_in_source` | `behavior_verified` | `true` |
| EVENTS | `connection.update` | `connection` |  | `referenced_in_source` | `behavior_verified` | `true` |
| EVENTS | `display.install.done` | `display` |  | `absent` | `absent` | `false` |
| EVENTS | `display.install.log` | `display` |  | `absent` | `absent` | `false` |
| EVENTS | `display.lease` | `display` |  | `referenced_in_source` | `behavior_verified` | `true` |
| EVENTS | `display.status` | `display` | yes | `referenced_in_source` | `behavior_verified` | `true` |
| EVENTS | `error` | `error` |  | `referenced_in_source` | `behavior_verified` | `true` |
| EVENTS | `free_tier.challenge` | `free_tier` |  | `absent` | `absent` | `false` |
| EVENTS | `gateway.ready` | `gateway` |  | `referenced_in_source` | `behavior_verified` | `true` |
| EVENTS | `message.complete` | `message` |  | `referenced_in_source` | `behavior_verified` | `true` |
| EVENTS | `message.delta` | `message` |  | `referenced_in_source` | `behavior_verified` | `true` |
| EVENTS | `message.interim` | `message` |  | `referenced_in_source` | `behavior_verified` | `true` |
| EVENTS | `message.reaction` | `message` |  | `referenced_in_source` | `behavior_verified` | `true` |
| EVENTS | `message.start` | `message` |  | `referenced_in_source` | `behavior_verified` | `true` |
| EVENTS | `moa.aggregating` | `moa` |  | `absent` | `absent` | `false` |
| EVENTS | `moa.phase` | `moa` |  | `absent` | `absent` | `false` |
| EVENTS | `moa.progress` | `moa` |  | `absent` | `absent` | `false` |
| EVENTS | `moa.reference` | `moa` |  | `absent` | `absent` | `false` |
| EVENTS | `model_catalog.changed` | `model_catalog` |  | `referenced_in_source` | `behavior_verified` | `true` |
| EVENTS | `notice` | `notice` |  | `referenced_in_source` | `behavior_verified` | `true` |
| EVENTS | `notification.clear` | `notification` |  | `referenced_in_source` | `behavior_verified` | `true` |
| EVENTS | `notification.show` | `notification` |  | `referenced_in_source` | `behavior_verified` | `true` |
| EVENTS | `onboarding.ended` | `onboarding` |  | `referenced_in_source` | `behavior_verified` | `true` |
| EVENTS | `pairing.changed` | `pairing` |  | `referenced_in_source` | `behavior_verified` | `true` |
| EVENTS | `pane.reveal` | `pane` |  | `referenced_in_source` | `behavior_verified` | `true` |
| EVENTS | `platforms.changed` | `platforms` |  | `referenced_in_source` | `behavior_verified` | `true` |
| EVENTS | `plugin.card` | `plugin` |  | `referenced_in_source` | `behavior_verified` | `true` |
| EVENTS | `preview.close` | `preview` |  | `referenced_in_source` | `behavior_verified` | `true` |
| EVENTS | `preview.open` | `preview` |  | `referenced_in_source` | `behavior_verified` | `true` |
| EVENTS | `preview.restart.complete` | `preview` |  | `referenced_in_source` | `behavior_verified` | `true` |
| EVENTS | `preview.restart.progress` | `preview` |  | `referenced_in_source` | `behavior_verified` | `true` |
| EVENTS | `prompt.suggestion` | `prompt` |  | `absent` | `absent` | `false` |
| EVENTS | `reaction` | `reaction` |  | `referenced_in_source` | `behavior_verified` | `true` |
| EVENTS | `reasoning.available` | `reasoning` |  | `referenced_in_source` | `behavior_verified` | `true` |
| EVENTS | `reasoning.delta` | `reasoning` |  | `referenced_in_source` | `behavior_verified` | `true` |
| EVENTS | `request.cancel` | `request` |  | `referenced_in_source` | `behavior_verified` | `true` |
| EVENTS | `review.summary` | `review` |  | `referenced_in_source` | `behavior_verified` | `true` |
| EVENTS | `setup.ready` | `setup` |  | `referenced_in_source` | `behavior_verified` | `true` |
| EVENTS | `skin.changed` | `skin` |  | `absent` | `absent` | `false` |
| EVENTS | `status.update` | `status` |  | `referenced_in_source` | `behavior_verified` | `true` |
| EVENTS | `subagent.complete` | `subagent` |  | `referenced_in_source` | `behavior_verified` | `true` |
| EVENTS | `subagent.progress` | `subagent` |  | `referenced_in_source` | `behavior_verified` | `true` |
| EVENTS | `subagent.spawn_requested` | `subagent` |  | `referenced_in_source` | `behavior_verified` | `true` |
| EVENTS | `subagent.start` | `subagent` |  | `referenced_in_source` | `behavior_verified` | `true` |
| EVENTS | `subagent.thinking` | `subagent` |  | `referenced_in_source` | `behavior_verified` | `true` |
| EVENTS | `subagent.tool` | `subagent` |  | `referenced_in_source` | `behavior_verified` | `true` |
| EVENTS | `terminal.close` | `terminal` |  | `referenced_in_source` | `behavior_verified` | `true` |
| EVENTS | `thinking.delta` | `thinking` |  | `referenced_in_source` | `behavior_verified` | `true` |
| EVENTS | `tip.show` | `tip` |  | `absent` | `absent` | `false` |
| EVENTS | `todo.updated` | `todo` |  | `referenced_in_source` | `behavior_verified` | `true` |
| EVENTS | `tool.complete` | `tool` |  | `referenced_in_source` | `behavior_verified` | `true` |
| EVENTS | `tool.generating` | `tool` |  | `referenced_in_source` | `behavior_verified` | `true` |
| EVENTS | `tool.output_risk` | `tool` |  | `referenced_in_source` | `behavior_verified` | `true` |
| EVENTS | `tool.progress` | `tool` |  | `referenced_in_source` | `behavior_verified` | `true` |
| EVENTS | `tool.start` | `tool` |  | `referenced_in_source` | `behavior_verified` | `true` |
| EVENTS | `voice.interrupted` | `voice` |  | `referenced_in_source` | `behavior_verified` | `true` |
| EVENTS | `voice.partial` | `voice` |  | `referenced_in_source` | `behavior_verified` | `true` |
| EVENTS | `voice.status` | `voice` |  | `referenced_in_source` | `behavior_verified` | `true` |
| EVENTS | `voice.transcript` | `voice` |  | `referenced_in_source` | `behavior_verified` | `true` |
| EVENTS | `wake.detected` | `wake` |  | `referenced_in_source` | `behavior_verified` | `true` |
| METHODS | `bot_delivery.list` | `bot_delivery` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `bot_relay.deliver` | `bot_relay` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `bot_relay.outbox.drain` | `bot_relay` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `bot_relay.reply` | `bot_relay` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `bot_relay.roster.sync` | `bot_relay` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `browser.manage` | `browser` | yes | `unsupported` | `auth_verified` | `false` |
| METHODS | `clarify.lock` | `clarify` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `cli.exec` | `cli` | yes | `unsupported` | `auth_verified` | `false` |
| METHODS | `client.activity` | `client` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `client.capabilities` | `client` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `clipboard.paste` | `clipboard` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `command.dispatch` | `command` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `command.resolve` | `command` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `commands.catalog` | `commands` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `complete.path` | `complete` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `complete.slash` | `complete` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `connection.respond` | `connection` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `connectors.accounts` | `connectors` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `connectors.accounts.remove` | `connectors` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `connectors.accounts.rename` | `connectors` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `connectors.catalog` | `connectors` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `connectors.connect` | `connectors` | yes | `policy_blocked` | `auth_verified` | `false` |
| METHODS | `connectors.list` | `connectors` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `connectors.operation.status` | `connectors` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `connectors.operation.wake` | `connectors` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `connectors.policy.get` | `connectors` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `connectors.policy.set` | `connectors` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `connectors.tools` | `connectors` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `delegation.pause` | `delegation` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `delegation.status` | `delegation` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `diagnostics.share_nous` | `diagnostics` | yes | `unsupported` | `auth_verified` | `false` |
| METHODS | `display.install` | `display` | yes | `unsupported` | `auth_verified` | `false` |
| METHODS | `display.lease.acquire` | `display` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `display.lease.release` | `display` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `display.observe` | `display` | yes | `unsupported` | `auth_verified` | `false` |
| METHODS | `display.start` | `display` | yes | `unsupported` | `auth_verified` | `false` |
| METHODS | `display.status` | `display` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `display.stop` | `display` | yes | `unsupported` | `auth_verified` | `false` |
| METHODS | `display.switchSandboxImage` | `display` | yes | `unsupported` | `auth_verified` | `false` |
| METHODS | `display.thumbnail` | `display` | yes | `unsupported` | `auth_verified` | `false` |
| METHODS | `file.attach` | `file` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `free_tier.ack_notice` | `free_tier` | yes | `unsupported` | `auth_verified` | `false` |
| METHODS | `free_tier.challenge_result` | `free_tier` | yes | `unsupported` | `auth_verified` | `false` |
| METHODS | `free_tier.claim_nudge` | `free_tier` | yes | `unsupported` | `auth_verified` | `false` |
| METHODS | `free_tier.provision` | `free_tier` | yes | `unsupported` | `auth_verified` | `false` |
| METHODS | `free_tier.status` | `free_tier` | yes | `unsupported` | `auth_verified` | `false` |
| METHODS | `gateway.capabilities` | `gateway` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `handoff.fail` | `handoff` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `handoff.request` | `handoff` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `handoff.state` | `handoff` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `i18n.catalog` | `i18n` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `i18n.languages` | `i18n` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `image.attach` | `image` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `image.attach_bytes` | `image` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `image.detach` | `image` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `image.generate` | `image` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `image.render` | `image` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `input.detect_drop` | `input` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `insights.get` | `insights` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `llm.oneshot` | `llm` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `machine.facts` | `machine` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `media.attach` | `media` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `media.attach_bytes` | `media` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `message.react` | `message` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `model.disconnect` | `model` | yes | `policy_blocked` | `auth_verified` | `false` |
| METHODS | `model.options` | `model` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `model.save_key` | `model` | yes | `policy_blocked` | `auth_verified` | `false` |
| METHODS | `onboarding.set_run` | `onboarding` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `onboarding.skip` | `onboarding` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `onboarding.start` | `onboarding` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `onboarding.state` | `onboarding` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `paste.collapse` | `paste` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `pdf.attach` | `pdf` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `ping` | `ping` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `preview.restart` | `preview` | yes | `unsupported` | `auth_verified` | `false` |
| METHODS | `project.facts` | `project` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `prompt.background` | `prompt` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `prompt.btw` | `prompt` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `prompt.submit` | `prompt` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `reload.env` | `reload` |  | `handled` | `behavior_verified` | `true` |
| METHODS | `reload.mcp` | `reload` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `request.answer` | `request` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `rollback.diff` | `rollback` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `rollback.list` | `rollback` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `rollback.restore` | `rollback` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `setup.runtime_check` | `setup` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `setup.status` | `setup` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `shared_metrics.desktop_connections` | `shared_metrics` | yes | `unsupported` | `auth_verified` | `false` |
| METHODS | `shared_metrics.desktop_daily` | `shared_metrics` | yes | `unsupported` | `auth_verified` | `false` |
| METHODS | `shared_metrics.desktop_dislike` | `shared_metrics` | yes | `unsupported` | `auth_verified` | `false` |
| METHODS | `shared_metrics.desktop_feature_use` | `shared_metrics` | yes | `unsupported` | `auth_verified` | `false` |
| METHODS | `shared_metrics.desktop_friction` | `shared_metrics` | yes | `unsupported` | `auth_verified` | `false` |
| METHODS | `shared_metrics.desktop_long_frames` | `shared_metrics` | yes | `unsupported` | `auth_verified` | `false` |
| METHODS | `shared_metrics.desktop_onboarding` | `shared_metrics` | yes | `unsupported` | `auth_verified` | `false` |
| METHODS | `shared_metrics.set` | `shared_metrics` | yes | `unsupported` | `auth_verified` | `false` |
| METHODS | `shared_metrics.slash_command` | `shared_metrics` | yes | `unsupported` | `auth_verified` | `false` |
| METHODS | `shared_metrics.startup_latency` | `shared_metrics` | yes | `unsupported` | `auth_verified` | `false` |
| METHODS | `shared_metrics.status` | `shared_metrics` | yes | `unsupported` | `auth_verified` | `false` |
| METHODS | `shared_metrics.update_run` | `shared_metrics` | yes | `unsupported` | `auth_verified` | `false` |
| METHODS | `shell.exec` | `shell` | yes | `unsupported` | `auth_verified` | `false` |
| METHODS | `slash.exec` | `slash` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `spawn_tree.list` | `spawn_tree` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `spawn_tree.load` | `spawn_tree` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `spawn_tree.save` | `spawn_tree` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `subagent.interrupt` | `subagent` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `subagent.list` | `subagent` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `subagent.roster` | `subagent` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `subagent.steer` | `subagent` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `subagent.tail` | `subagent` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `system.battery` | `system` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `terminal.resize` | `terminal` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `vault.add` | `vault` | yes | `policy_blocked` | `auth_verified` | `false` |
| METHODS | `vault.list` | `vault` | yes | `policy_blocked` | `auth_verified` | `false` |
| METHODS | `vault.lock` | `vault` | yes | `policy_blocked` | `auth_verified` | `false` |
| METHODS | `vault.preview.fill` | `vault` | yes | `policy_blocked` | `auth_verified` | `false` |
| METHODS | `vault.remove` | `vault` | yes | `policy_blocked` | `auth_verified` | `false` |
| METHODS | `vault.source.set` | `vault` | yes | `policy_blocked` | `auth_verified` | `false` |
| METHODS | `vault.sources` | `vault` | yes | `policy_blocked` | `auth_verified` | `false` |
| METHODS | `vault.unlock` | `vault` | yes | `policy_blocked` | `auth_verified` | `false` |
| METHODS | `vault.update` | `vault` | yes | `policy_blocked` | `auth_verified` | `false` |
| METHODS | `verification.status` | `verification` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `voice.record` | `voice` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `voice.toggle` | `voice` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `voice.tts` | `voice` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `wake.feed` | `wake` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `wake.pause` | `wake` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `wake.resume` | `wake` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `wake.start` | `wake` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `wake.status` | `wake` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `wake.stop` | `wake` | yes | `handled` | `behavior_verified` | `true` |
| SERVER_REQUESTS | `display.install.sudo` | `display` |  | `referenced_in_source` | `auth_verified` | `false` |
| SERVER_REQUESTS | `terminal.read` | `terminal` |  | `referenced_in_source` | `behavior_verified` | `true` |
| Web routes | `DELETE /api/dashboard/agent-plugins/{name:path}` | `dashboard` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `DELETE /api/env` | `env` |  | `honest_error` | `auth_verified` | `false` |
| Web routes | `GET /` | `root` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/actions/{name}/status` | `actions` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/chat/workspaces` | `chat` | yes | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/cloud/agents` | `cloud` |  | `honest_error` | `auth_verified` | `false` |
| Web routes | `GET /api/cloud/machines` | `cloud` |  | `honest_error` | `auth_verified` | `false` |
| Web routes | `GET /api/curator` | `curator` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/dashboard/font` | `dashboard` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/dashboard/plugins` | `dashboard` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/dashboard/plugins/auto-update` | `dashboard` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/dashboard/plugins/catalog` | `dashboard` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/dashboard/plugins/hub` | `dashboard` | yes | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/dashboard/plugins/rescan` | `dashboard` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/dashboard/themes` | `dashboard` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/delegation/routing` | `delegation` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/desktop-plugins/list` | `desktop-plugins` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/desktop-plugins/read` | `desktop-plugins` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/desktop-plugins/root` | `desktop-plugins` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/egress/status` | `egress` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/env` | `env` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/gateway/migrate/backends/plan` | `gateway` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/gateway/migrate/backends/status` | `gateway` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/gateway/migrate/plan` | `gateway` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/hermes/update/active-work` | `hermes` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/hermes/update/check` | `hermes` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/hermes/update/receipt` | `hermes` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/host/identity` | `host` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/linear/issue` | `linear` |  | `honest_error` | `auth_verified` | `false` |
| Web routes | `GET /api/logs` | `logs` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/media` | `media` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/media/proxy` | `media` |  | `registered` | `auth_verified` | `false` |
| Web routes | `GET /api/model/auxiliary` | `model` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/model/info` | `model` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/model/moa` | `model` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/model/options` | `model` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/model/recommended-default` | `model` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/pairing` | `pairing` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/portal` | `portal` |  | `honest_error` | `auth_verified` | `false` |
| Web routes | `GET /api/shared-metrics/consent` | `shared-metrics` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/ssh/ownership` | `ssh` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/status` | `status` | yes | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/system/stats` | `system` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/ui-preferences` | `ui-preferences` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/webapp-access/status` | `webapp-access` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /dashboard-plugins/@{profile}/{plugin_name}/{file_path:path}` | `dashboard-plugins` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /dashboard-plugins/{plugin_name}/{file_path:path}` | `dashboard-plugins` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /login` | `login` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /webapp/launch` | `webapp` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /webapp/window` | `webapp` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `HEAD /api/files/stream` | `HEAD /api/files/stream` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `HEAD /api/fs/download` | `HEAD /api/fs/download` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `PATCH /api/ui-preferences` | `ui-preferences` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `POST /api/chat/file-upload` | `chat` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `POST /api/chat/image-upload` | `chat` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `POST /api/chat/media-upload` | `chat` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `POST /api/cloud/agents/{agent_id}/connect` | `cloud` |  | `honest_error` | `auth_verified` | `false` |
| Web routes | `POST /api/cloud/agents/{agent_id}/start` | `cloud` |  | `honest_error` | `auth_verified` | `false` |
| Web routes | `POST /api/cloud/agents/{agent_id}/token` | `cloud` |  | `honest_error` | `auth_verified` | `false` |
| Web routes | `POST /api/cloud/machines/refresh` | `cloud` |  | `honest_error` | `auth_verified` | `false` |
| Web routes | `POST /api/curator/run` | `curator` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `POST /api/dashboard/agent-plugins/activate` | `dashboard` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `POST /api/dashboard/agent-plugins/install` | `dashboard` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `POST /api/dashboard/agent-plugins/update-all` | `dashboard` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `POST /api/dashboard/agent-plugins/{name:path}/disable` | `dashboard` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `POST /api/dashboard/agent-plugins/{name:path}/enable` | `dashboard` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `POST /api/dashboard/agent-plugins/{name:path}/update` | `dashboard` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `POST /api/dashboard/plugins/{name:path}/visibility` | `dashboard` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `POST /api/desktop-plugins/adopt` | `desktop-plugins` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `POST /api/desktop-plugins/reconcile` | `desktop-plugins` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `POST /api/env/reveal` | `env` |  | `honest_error` | `auth_verified` | `false` |
| Web routes | `POST /api/gateway/drain` | `gateway` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `POST /api/gateway/migrate` | `gateway` |  | `honest_error` | `auth_verified` | `false` |
| Web routes | `POST /api/gateway/migrate/backends/apply` | `gateway` |  | `honest_error` | `auth_verified` | `false` |
| Web routes | `POST /api/gateway/migrate/backends/restore` | `gateway` |  | `honest_error` | `auth_verified` | `false` |
| Web routes | `POST /api/gateway/restart` | `gateway` |  | `registered` | `auth_verified` | `false` |
| Web routes | `POST /api/gateway/start` | `gateway` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `POST /api/gateway/stop` | `gateway` |  | `registered` | `auth_verified` | `false` |
| Web routes | `POST /api/hermes/update` | `hermes` |  | `honest_error` | `auth_verified` | `false` |
| Web routes | `POST /api/hermes/update/cancel` | `hermes` |  | `honest_error` | `auth_verified` | `false` |
| Web routes | `POST /api/hermes/update/channel` | `hermes` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `POST /api/model/set` | `model` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `POST /api/pairing/approve` | `pairing` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `POST /api/pairing/clear-pending` | `pairing` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `POST /api/pairing/revoke` | `pairing` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `POST /api/webapp-access/restart` | `webapp-access` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `POST /api/webapp-access/start` | `webapp-access` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `POST /api/webapp-access/stop` | `webapp-access` |  | `registered` | `auth_verified` | `false` |
| Web routes | `POST /api/webapp/socket-ticket` | `webapp` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `POST /api/webapp/window-ticket` | `webapp` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `POST /webapp/window-session` | `webapp` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `PUT /api/curator/paused` | `curator` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `PUT /api/dashboard/font` | `dashboard` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `PUT /api/dashboard/plugin-providers` | `dashboard` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `PUT /api/dashboard/plugins/auto-update` | `dashboard` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `PUT /api/dashboard/theme` | `dashboard` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `PUT /api/delegation/backend` | `delegation` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `PUT /api/delegation/backends/model_map` | `delegation` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `PUT /api/delegation/backends/profile_routes` | `delegation` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `PUT /api/env` | `env` |  | `honest_error` | `auth_verified` | `false` |
| Web routes | `PUT /api/model/moa` | `model` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `PUT /api/shared-metrics/consent` | `shared-metrics` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `WS /api/console` | `console` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `WS /api/display/ws` | `display` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `WS /api/events` | `events` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `WS /api/host-terminal` | `host-terminal` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `WS /api/pty` | `pty` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `WS /api/pub` | `pub` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `WS /api/ws` | `ws` | yes | `registered` | `behavior_verified` | `true` |

## Connectivity (34)

| Surface | Operation | Feature | iOS | Repo Status | Verification Level | Verified |
| --- | --- | --- | :---: | --- | --- | :---: |
| Web routes | `DELETE /api/gateway-connections/{connection_id}` | `gateway-connections` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `DELETE /api/gateway-connections/{connection_id}/oauth` | `gateway-connections` |  | `honest_error` | `auth_verified` | `false` |
| Web routes | `DELETE /api/gateway-connections/{connection_id}/ssh` | `gateway-connections` |  | `honest_error` | `auth_verified` | `false` |
| Web routes | `DELETE /api/providers/custom-endpoints/{endpoint_id}` | `providers` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `DELETE /api/providers/oauth/sessions/{session_id}` | `providers` |  | `honest_error` | `auth_verified` | `false` |
| Web routes | `DELETE /api/providers/oauth/{provider_id}` | `providers` |  | `honest_error` | `auth_verified` | `false` |
| Web routes | `DELETE /api/providers/oauth/{provider_id}/accounts/{entry_id}` | `providers` |  | `honest_error` | `auth_verified` | `false` |
| Web routes | `DELETE /api/webhooks/{name}` | `webhooks` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/gateway-connections` | `gateway-connections` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/gateway-connections/{connection_id}/oauth` | `gateway-connections` |  | `honest_error` | `auth_verified` | `false` |
| Web routes | `GET /api/gateway-connections/{connection_id}/ssh` | `gateway-connections` |  | `honest_error` | `auth_verified` | `false` |
| Web routes | `GET /api/providers/custom-endpoints` | `providers` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/providers/oauth` | `providers` |  | `honest_error` | `auth_verified` | `false` |
| Web routes | `GET /api/providers/oauth/nous/handoff` | `providers` |  | `honest_error` | `auth_verified` | `false` |
| Web routes | `GET /api/providers/oauth/{provider_id}/accounts` | `providers` |  | `honest_error` | `auth_verified` | `false` |
| Web routes | `GET /api/providers/oauth/{provider_id}/poll/{session_id}` | `providers` |  | `honest_error` | `auth_verified` | `false` |
| Web routes | `GET /api/webhooks` | `webhooks` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `POST /api/gateway-connections` | `gateway-connections` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `POST /api/gateway-connections/last-used` | `gateway-connections` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `POST /api/gateway-connections/launch-mode` | `gateway-connections` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `POST /api/gateway-connections/{connection_id}/oauth/complete` | `gateway-connections` |  | `honest_error` | `auth_verified` | `false` |
| Web routes | `POST /api/gateway-connections/{connection_id}/oauth/start` | `gateway-connections` |  | `honest_error` | `auth_verified` | `false` |
| Web routes | `POST /api/gateway-connections/{connection_id}/primary` | `gateway-connections` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `POST /api/gateway-connections/{connection_id}/ssh` | `gateway-connections` |  | `honest_error` | `auth_verified` | `false` |
| Web routes | `POST /api/gateway-connections/{connection_id}/test` | `gateway-connections` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `POST /api/providers/custom-endpoints` | `providers` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `POST /api/providers/custom-endpoints/validate` | `providers` |  | `honest_error` | `auth_verified` | `false` |
| Web routes | `POST /api/providers/custom-endpoints/{endpoint_id}/activate` | `providers` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `POST /api/providers/oauth/{provider_id}/start` | `providers` |  | `honest_error` | `auth_verified` | `false` |
| Web routes | `POST /api/providers/oauth/{provider_id}/submit` | `providers` |  | `honest_error` | `auth_verified` | `false` |
| Web routes | `POST /api/providers/validate` | `providers` |  | `honest_error` | `auth_verified` | `false` |
| Web routes | `POST /api/webhooks` | `webhooks` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `POST /api/webhooks/enable` | `webhooks` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `PUT /api/webhooks/{name}/enabled` | `webhooks` |  | `registered` | `behavior_verified` | `true` |

## Storage (71)

| Surface | Operation | Feature | iOS | Repo Status | Verification Level | Verified |
| --- | --- | --- | :---: | --- | --- | :---: |
| EVENTS | `projects.changed` | `projects` |  | `referenced_in_source` | `behavior_verified` | `true` |
| METHODS | `projects.add_folder` | `projects` |  | `handled` | `behavior_verified` | `true` |
| METHODS | `projects.archive` | `projects` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `projects.create` | `projects` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `projects.delete` | `projects` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `projects.discover_repos` | `projects` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `projects.for_cwd` | `projects` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `projects.get` | `projects` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `projects.list` | `projects` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `projects.project_sessions` | `projects` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `projects.record_repos` | `projects` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `projects.remove_folder` | `projects` |  | `handled` | `behavior_verified` | `true` |
| METHODS | `projects.set_active` | `projects` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `projects.set_primary` | `projects` |  | `handled` | `behavior_verified` | `true` |
| METHODS | `projects.tree` | `projects` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `projects.update` | `projects` |  | `handled` | `behavior_verified` | `true` |
| SERVER_REQUESTS | `clarify` | `clarifications` |  | `referenced_in_source` | `behavior_verified` | `true` |
| SERVER_REQUESTS | `preview.act` | `preview` |  | `referenced_in_source` | `behavior_verified` | `true` |
| SERVER_REQUESTS | `preview.read` | `preview` |  | `referenced_in_source` | `behavior_verified` | `true` |
| SERVER_REQUESTS | `secret` | `secrets` |  | `referenced_in_source` | `behavior_verified` | `true` |
| SERVER_REQUESTS | `setup_beat` | `setup` |  | `referenced_in_source` | `behavior_verified` | `true` |
| SERVER_REQUESTS | `sudo` | `sudo` |  | `referenced_in_source` | `auth_verified` | `false` |
| SERVER_REQUESTS | `theme.apply` | `theme` |  | `referenced_in_source` | `behavior_verified` | `true` |
| SERVER_REQUESTS | `theme.pick` | `theme` |  | `referenced_in_source` | `behavior_verified` | `true` |
| SERVER_REQUESTS | `tour` | `tour` |  | `referenced_in_source` | `behavior_verified` | `true` |
| SERVER_REQUESTS | `vault.code` | `vault` |  | `referenced_in_source` | `auth_verified` | `false` |
| SERVER_REQUESTS | `vault.save_login` | `vault` |  | `referenced_in_source` | `auth_verified` | `false` |
| SERVER_REQUESTS | `vault.unlock_prompt` | `vault` |  | `referenced_in_source` | `auth_verified` | `false` |
| SERVER_REQUESTS | `window.read` | `server-requests` |  | `referenced_in_source` | `behavior_verified` | `true` |
| Web routes | `DELETE /api/files` | `files` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/files` | `files` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/files/download` | `files` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/files/read` | `files` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/files/stream` | `files` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/fs/default-cwd` | `fs` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/fs/download` | `fs` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/fs/export-report/preflight` | `fs` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/fs/git-root` | `fs` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/fs/list` | `fs` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/fs/read-data-url` | `fs` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/fs/read-text` | `fs` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/fs/stat` | `fs` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/git/base-branches` | `git` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/git/branches` | `git` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/git/file-diff` | `git` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/git/gh-auth` | `git` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/git/github-pr` | `git` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/git/review/commit-context` | `git` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/git/review/diff` | `git` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/git/review/list` | `git` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/git/review/rev-parse` | `git` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/git/review/ship-info` | `git` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/git/status` | `git` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/git/worktrees` | `git` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `POST /api/files/mkdir` | `files` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `POST /api/files/ticket` | `files` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `POST /api/files/upload` | `files` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `POST /api/files/upload-stream` | `files` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `POST /api/fs/export-report` | `fs` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `POST /api/fs/rename` | `fs` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `POST /api/fs/write-text` | `fs` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `POST /api/git/branch/switch` | `git` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `POST /api/git/review/commit` | `git` |  | `registered` | `auth_verified` | `false` |
| Web routes | `POST /api/git/review/create-pr` | `git` |  | `registered` | `auth_verified` | `false` |
| Web routes | `POST /api/git/review/pr-list` | `git` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `POST /api/git/review/push` | `git` |  | `registered` | `auth_verified` | `false` |
| Web routes | `POST /api/git/review/revert` | `git` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `POST /api/git/review/stage` | `git` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `POST /api/git/review/unstage` | `git` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `POST /api/git/worktree/add` | `git` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `POST /api/git/worktree/remove` | `git` |  | `registered` | `behavior_verified` | `true` |

## Security (35)

| Surface | Operation | Feature | iOS | Repo Status | Verification Level | Verified |
| --- | --- | --- | :---: | --- | --- | :---: |
| EVENTS | `billing.step_up.verification` | `billing` |  | `absent` | `absent` | `false` |
| METHODS | `billing.auto_reload` | `billing` |  | `unsupported` | `auth_verified` | `false` |
| METHODS | `billing.charge` | `billing` |  | `unsupported` | `auth_verified` | `false` |
| METHODS | `billing.charge_status` | `billing` |  | `unsupported` | `auth_verified` | `false` |
| METHODS | `billing.keep_going_on_credits` | `billing` |  | `unsupported` | `auth_verified` | `false` |
| METHODS | `billing.state` | `billing` | yes | `unsupported` | `auth_verified` | `false` |
| METHODS | `billing.step_up` | `billing` | yes | `unsupported` | `auth_verified` | `false` |
| METHODS | `config.get` | `config` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `config.set` | `config` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `config.show` | `config` | yes | `handled` | `behavior_verified` | `true` |
| METHODS | `subscription.change` | `subscription` |  | `unsupported` | `auth_verified` | `false` |
| METHODS | `subscription.preview` | `subscription` | yes | `unsupported` | `auth_verified` | `false` |
| METHODS | `subscription.resume` | `subscription` |  | `unsupported` | `auth_verified` | `false` |
| METHODS | `subscription.state` | `subscription` |  | `handled` | `behavior_verified` | `true` |
| METHODS | `subscription.upgrade` | `subscription` |  | `unsupported` | `auth_verified` | `false` |
| Web routes | `DELETE /api/credentials/pool/{provider}/{index}` | `credentials` |  | `honest_error` | `auth_verified` | `false` |
| Web routes | `GET /api/auth/me` | `auth` | yes | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/auth/providers` | `auth` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/config` | `config` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/config/defaults` | `config` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/config/issues` | `config` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/config/raw` | `config` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/config/schema` | `config` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/credentials/pool` | `credentials` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /auth/callback` | `auth` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /auth/login` | `auth` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /auth/native/authorize` | `auth` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `POST /api/auth/ws-ticket` | `auth` | yes | `registered` | `behavior_verified` | `true` |
| Web routes | `POST /api/credentials/pool` | `credentials` |  | `honest_error` | `auth_verified` | `false` |
| Web routes | `POST /auth/logout` | `auth` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `POST /auth/native/refresh` | `auth` |  | `registered` | `recovery_verified` | `true` |
| Web routes | `POST /auth/native/token` | `auth` |  | `registered` | `recovery_verified` | `true` |
| Web routes | `POST /auth/password-login` | `auth` | yes | `registered` | `recovery_verified` | `true` |
| Web routes | `PUT /api/config` | `config` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `PUT /api/config/raw` | `config` |  | `honest_error` | `auth_verified` | `false` |

## Observability (24)

| Surface | Operation | Feature | iOS | Repo Status | Verification Level | Verified |
| --- | --- | --- | :---: | --- | --- | :---: |
| METHODS | `usage.bars` | `usage` |  | `handled` | `behavior_verified` | `true` |
| Web routes | `DELETE /api/ops/hooks` | `ops` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/analytics/models` | `analytics` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/analytics/usage` | `analytics` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/health` | `health` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/health/idle` | `health` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/ops/backup/chunk` | `ops` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/ops/backup/download` | `ops` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/ops/checkpoints` | `ops` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `GET /api/ops/hooks` | `ops` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `POST /api/health/retirement` | `health` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `POST /api/ops/backup` | `ops` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `POST /api/ops/checkpoints/prune` | `ops` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `POST /api/ops/config-migrate` | `ops` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `POST /api/ops/debug-share` | `ops` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `POST /api/ops/doctor` | `ops` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `POST /api/ops/dump` | `ops` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `POST /api/ops/hooks` | `ops` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `POST /api/ops/import` | `ops` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `POST /api/ops/import-upload` | `ops` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `POST /api/ops/prompt-size` | `ops` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `POST /api/ops/security-audit` | `ops` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `POST /api/ops/transfer/chunk` | `ops` |  | `registered` | `behavior_verified` | `true` |
| Web routes | `POST /api/ops/transfer/restore` | `ops` |  | `registered` | `behavior_verified` | `true` |
