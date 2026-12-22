# JaegerAI 803-API Complete Surface Index

Generated against `0.0.9-dev` commit `89d9c9a01` from [`registry.json`](registry.json).

> **Honesty rule:** `repo_status` is static source matching only. `verified` stays `false` until an operation passes a real runtime behavior test against Jaeger Gateway.

## Intelligence (18)

| Surface | Operation | Feature | iOS | Repo Status | Stub / Packet | Verified |
| --- | --- | --- | :---: | --- | --- | :---: |
| Web routes | `DELETE /api/local-models/models/{model_id}` | `local-models` |  | `honest_error` | — | `true` |
| Web routes | `GET /api/local-models/catalog` | `local-models` |  | `registered` | — | `true` |
| Web routes | `GET /api/local-models/hardware` | `local-models` |  | `registered` | — | `true` |
| Web routes | `GET /api/local-models/jobs` | `local-models` |  | `registered` | — | `true` |
| Web routes | `GET /api/local-models/jobs/{job_id}` | `local-models` |  | `registered` | — | `true` |
| Web routes | `GET /api/local-models/search` | `local-models` |  | `registered` | — | `true` |
| Web routes | `GET /api/local-models/search/files` | `local-models` |  | `registered` | — | `true` |
| Web routes | `GET /api/local-models/status` | `local-models` |  | `registered` | — | `true` |
| Web routes | `POST /api/local-models/activate` | `local-models` |  | `registered` | — | `true` |
| Web routes | `POST /api/local-models/download` | `local-models` |  | `registered` | — | `true` |
| Web routes | `POST /api/local-models/download-browsed` | `local-models` |  | `registered` | — | `true` |
| Web routes | `POST /api/local-models/download/pause` | `local-models` |  | `registered` | — | `true` |
| Web routes | `POST /api/local-models/download/resume` | `local-models` |  | `registered` | — | `true` |
| Web routes | `POST /api/local-models/eject` | `local-models` |  | `registered` | — | `true` |
| Web routes | `POST /api/local-models/quickstart` | `local-models` |  | `registered` | — | `true` |
| Web routes | `POST /api/local-models/runtime/install` | `local-models` |  | `registered` | — | `true` |
| Web routes | `POST /api/local-models/server` | `local-models` |  | `registered` | — | `true` |
| Web routes | `POST /api/local-models/sideload` | `local-models` |  | `registered` | — | `true` |

## Perception (12)

| Surface | Operation | Feature | iOS | Repo Status | Stub / Packet | Verified |
| --- | --- | --- | :---: | --- | --- | :---: |
| Web routes | `GET /api/audio/elevenlabs/voices` | `audio` |  | `honest_error` | — | `true` |
| Web routes | `GET /api/audio/voice-config` | `audio` |  | `registered` | — | `true` |
| Web routes | `GET /api/audio/voice-live/gemini/models` | `audio` |  | `honest_error` | — | `true` |
| Web routes | `GET /api/audio/voice-live/status` | `audio` |  | `registered` | — | `true` |
| Web routes | `POST /api/audio/speak` | `audio` |  | `registered` | — | `true` |
| Web routes | `POST /api/audio/stt-lease` | `audio` |  | `registered` | — | `true` |
| Web routes | `POST /api/audio/transcribe` | `audio` |  | `registered` | — | `true` |
| Web routes | `POST /api/audio/tts-lease` | `audio` |  | `registered` | — | `true` |
| Web routes | `POST /api/audio/voice-live/release` | `audio` |  | `honest_error` | — | `true` |
| Web routes | `POST /api/audio/voice-live/session` | `audio` |  | `honest_error` | — | `true` |
| Web routes | `WS /api/audio/speak-stream` | `audio` |  | `registered` | — | `true` |
| Web routes | `WS /api/audio/transcribe-stream` | `audio` |  | `registered` | — | `true` |

## Memory (65)

| Surface | Operation | Feature | iOS | Repo Status | Stub / Packet | Verified |
| --- | --- | --- | :---: | --- | --- | :---: |
| EVENTS | `session.control.update` | `session` |  | `referenced_in_source` | — | `true` |
| EVENTS | `session.info` | `session` |  | `referenced_in_source` | — | `true` |
| EVENTS | `session.reclaimed` | `session` |  | `referenced_in_source` | — | `true` |
| EVENTS | `session.resume_progress` | `session` |  | `referenced_in_source` | — | `true` |
| EVENTS | `session.title` | `session` |  | `referenced_in_source` | — | `true` |
| EVENTS | `session.usage` | `session` | yes | `referenced_in_source` | — | `true` |
| EVENTS | `sessions.changed` | `sessions` |  | `referenced_in_source` | — | `true` |
| METHODS | `session.activate` | `session` | yes | `handled` | — | `true` |
| METHODS | `session.active_list` | `session` | yes | `handled` | — | `true` |
| METHODS | `session.archive` | `session` |  | `handled` | — | `true` |
| METHODS | `session.branch` | `session` | yes | `handled` | — | `true` |
| METHODS | `session.branch_stored` | `session` | yes | `handled` | — | `true` |
| METHODS | `session.branch_whole` | `session` | yes | `handled` | — | `true` |
| METHODS | `session.close` | `session` | yes | `handled` | — | `true` |
| METHODS | `session.compress` | `session` | yes | `handled` | — | `true` |
| METHODS | `session.context_breakdown` | `session` | yes | `handled` | — | `true` |
| METHODS | `session.control` | `session` | yes | `handled` | — | `true` |
| METHODS | `session.control.read` | `session` | yes | `handled` | — | `true` |
| METHODS | `session.create` | `session` | yes | `handled` | — | `true` |
| METHODS | `session.cwd.set` | `session` | yes | `handled` | — | `true` |
| METHODS | `session.delete` | `session` |  | `handled` | JR-STUB-M031 / JR-051 | `true` |
| METHODS | `session.events.since` | `session` | yes | `handled` | — | `true` |
| METHODS | `session.events.stats` | `session` | yes | `handled` | — | `true` |
| METHODS | `session.foreign.import` | `session` | yes | `handled` | — | `true` |
| METHODS | `session.foreign.list` | `session` | yes | `handled` | — | `true` |
| METHODS | `session.foreign.preview` | `session` | yes | `handled` | — | `true` |
| METHODS | `session.history` | `session` | yes | `handled` | — | `true` |
| METHODS | `session.interrupt` | `session` | yes | `handled` | — | `true` |
| METHODS | `session.list` | `session` | yes | `handled` | — | `true` |
| METHODS | `session.most_recent` | `session` | yes | `handled` | — | `true` |
| METHODS | `session.redirect` | `session` |  | `handled` | JR-STUB-M032 / JR-051 | `true` |
| METHODS | `session.resume` | `session` | yes | `handled` | — | `true` |
| METHODS | `session.save` | `session` | yes | `handled` | — | `true` |
| METHODS | `session.set_hidden` | `session` | yes | `handled` | — | `true` |
| METHODS | `session.status` | `session` | yes | `handled` | — | `true` |
| METHODS | `session.steer` | `session` |  | `handled` | JR-STUB-M033 / JR-051 | `true` |
| METHODS | `session.title` | `session` |  | `handled` | — | `true` |
| METHODS | `session.undo` | `session` | yes | `handled` | — | `true` |
| METHODS | `session.usage` | `session` | yes | `handled` | — | `true` |
| METHODS | `session.workspace.move` | `session` | yes | `handled` | — | `true` |
| Web routes | `DELETE /api/sessions/empty` | `sessions` |  | `registered` | — | `true` |
| Web routes | `DELETE /api/sessions/{session_id}` | `sessions` |  | `registered` | — | `true` |
| Web routes | `GET /api/memory` | `memory` |  | `registered` | — | `true` |
| Web routes | `GET /api/memory/providers/{name}/config` | `memory` |  | `registered` | — | `true` |
| Web routes | `GET /api/sessions` | `sessions` | yes | `registered` | — | `true` |
| Web routes | `GET /api/sessions/empty/count` | `sessions` |  | `registered` | — | `true` |
| Web routes | `GET /api/sessions/search` | `sessions` |  | `registered` | — | `true` |
| Web routes | `GET /api/sessions/stats` | `sessions` |  | `registered` | — | `true` |
| Web routes | `GET /api/sessions/{session_id}` | `sessions` |  | `registered` | — | `true` |
| Web routes | `GET /api/sessions/{session_id}/export` | `sessions` |  | `registered` | — | `true` |
| Web routes | `GET /api/sessions/{session_id}/latest-descendant` | `sessions` |  | `registered` | — | `true` |
| Web routes | `GET /api/sessions/{session_id}/messages` | `sessions` | yes | `registered` | — | `true` |
| Web routes | `GET /api/sessions/{session_id}/messages/around` | `sessions` |  | `registered` | — | `true` |
| Web routes | `GET /api/sessions/{session_id}/messages/{message_id}` | `sessions` |  | `registered` | — | `true` |
| Web routes | `GET /api/sessions/{session_id}/mutation-snapshot` | `sessions` | yes | `registered` | — | `true` |
| Web routes | `GET /api/sessions/{session_id}/timeline` | `sessions` |  | `registered` | — | `true` |
| Web routes | `PATCH /api/sessions/{session_id}` | `sessions` |  | `registered` | — | `true` |
| Web routes | `POST /api/memory/providers/{name}/setup` | `memory` |  | `registered` | — | `true` |
| Web routes | `POST /api/memory/reset` | `memory` |  | `registered` | — | `true` |
| Web routes | `POST /api/sessions/bulk-delete` | `sessions` |  | `registered` | — | `true` |
| Web routes | `POST /api/sessions/import` | `sessions` |  | `registered` | — | `true` |
| Web routes | `POST /api/sessions/owner-backfill` | `sessions` |  | `registered` | — | `true` |
| Web routes | `POST /api/sessions/prune` | `sessions` |  | `registered` | — | `true` |
| Web routes | `PUT /api/memory/provider` | `memory` |  | `registered` | JR-STUB-H064 / JR-045 | `true` |
| Web routes | `PUT /api/memory/providers/{name}/config` | `memory` |  | `registered` | — | `true` |

## Learning (8)

| Surface | Operation | Feature | iOS | Repo Status | Stub / Packet | Verified |
| --- | --- | --- | :---: | --- | --- | :---: |
| METHODS | `learning.delete` | `learning` |  | `handled` | JR-STUB-M012 / JR-041 | `true` |
| METHODS | `learning.detail` | `learning` |  | `handled` | JR-STUB-M013 / JR-041 | `true` |
| METHODS | `learning.edit` | `learning` |  | `handled` | JR-STUB-M014 / JR-041 | `true` |
| METHODS | `learning.frames` | `learning` | yes | `handled` | — | `true` |
| Web routes | `DELETE /api/learning/node` | `learning` |  | `registered` | — | `true` |
| Web routes | `GET /api/learning/graph` | `learning` |  | `registered` | — | `true` |
| Web routes | `GET /api/learning/node` | `learning` |  | `registered` | — | `true` |
| Web routes | `PUT /api/learning/node` | `learning` |  | `registered` | — | `true` |

## Communication (43)

| Surface | Operation | Feature | iOS | Repo Status | Stub / Packet | Verified |
| --- | --- | --- | :---: | --- | --- | :---: |
| EVENTS | `groups.changed` | `groups` |  | `referenced_in_source` | — | `true` |
| METHODS | `groups.approve` | `groups` | yes | `handled` | — | `true` |
| METHODS | `groups.attachment.download` | `groups` | yes | `handled` | — | `true` |
| METHODS | `groups.attachment.upload` | `groups` | yes | `handled` | — | `true` |
| METHODS | `groups.capabilities` | `groups` | yes | `handled` | — | `true` |
| METHODS | `groups.context` | `groups` |  | `handled` | JR-STUB-M006 / JR-016 | `true` |
| METHODS | `groups.continue` | `groups` | yes | `handled` | — | `true` |
| METHODS | `groups.create` | `groups` | yes | `handled` | — | `true` |
| METHODS | `groups.demote` | `groups` |  | `handled` | JR-STUB-M007 / JR-016 | `true` |
| METHODS | `groups.disband` | `groups` | yes | `handled` | — | `true` |
| METHODS | `groups.discard` | `groups` | yes | `handled` | — | `true` |
| METHODS | `groups.list` | `groups` | yes | `handled` | — | `true` |
| METHODS | `groups.list_all` | `groups` | yes | `handled` | — | `true` |
| METHODS | `groups.log` | `groups` |  | `handled` | JR-STUB-M008 / JR-016 | `true` |
| METHODS | `groups.members.update` | `groups` | yes | `handled` | — | `true` |
| METHODS | `groups.peer.invite` | `groups` | yes | `handled` | — | `true` |
| METHODS | `groups.peer.register` | `groups` | yes | `handled` | — | `true` |
| METHODS | `groups.peer.revoke` | `groups` | yes | `handled` | — | `true` |
| METHODS | `groups.promote` | `groups` | yes | `handled` | — | `true` |
| METHODS | `groups.rename` | `groups` |  | `handled` | JR-STUB-M009 / JR-017 | `true` |
| METHODS | `groups.replica_state` | `groups` |  | `handled` | JR-STUB-M010 / JR-017 | `true` |
| METHODS | `groups.replicate` | `groups` |  | `handled` | JR-STUB-M011 / JR-017 | `true` |
| METHODS | `groups.retry` | `groups` | yes | `handled` | — | `true` |
| METHODS | `groups.send` | `groups` | yes | `handled` | — | `true` |
| METHODS | `groups.state` | `groups` | yes | `handled` | — | `true` |
| METHODS | `groups.stop` | `groups` | yes | `handled` | — | `true` |
| Web routes | `DELETE /api/messaging/relay/{platform}/accounts/{platform_user_id}` | `messaging` |  | `registered` | — | `true` |
| Web routes | `DELETE /api/messaging/telegram/onboarding/{pairing_id}` | `messaging` |  | `registered` | JR-STUB-H004 / JR-046 | `true` |
| Web routes | `DELETE /api/messaging/whatsapp/onboarding/{pairing_id}` | `messaging` |  | `registered` | JR-STUB-H005 / JR-046 | `true` |
| Web routes | `GET /api/messaging/platforms` | `messaging` |  | `registered` | — | `true` |
| Web routes | `GET /api/messaging/platforms/signature` | `messaging` |  | `registered` | — | `true` |
| Web routes | `GET /api/messaging/relay` | `messaging` |  | `registered` | — | `true` |
| Web routes | `GET /api/messaging/relay/link/{code}` | `messaging` |  | `registered` | JR-STUB-H017 / JR-046 | `true` |
| Web routes | `GET /api/messaging/telegram/onboarding/{pairing_id}` | `messaging` |  | `registered` | — | `true` |
| Web routes | `GET /api/messaging/whatsapp/onboarding/{pairing_id}` | `messaging` |  | `registered` | — | `true` |
| Web routes | `POST /api/messaging/catalog/{name}/install` | `messaging` |  | `registered` | — | `true` |
| Web routes | `POST /api/messaging/platforms/{platform_id}/test` | `messaging` |  | `registered` | — | `true` |
| Web routes | `POST /api/messaging/relay/{platform}/link` | `messaging` |  | `registered` | — | `true` |
| Web routes | `POST /api/messaging/telegram/onboarding/start` | `messaging` |  | `registered` | — | `true` |
| Web routes | `POST /api/messaging/telegram/onboarding/{pairing_id}/apply` | `messaging` |  | `registered` | — | `true` |
| Web routes | `POST /api/messaging/whatsapp/onboarding/start` | `messaging` |  | `registered` | — | `true` |
| Web routes | `POST /api/messaging/whatsapp/onboarding/{pairing_id}/apply` | `messaging` |  | `registered` | — | `true` |
| Web routes | `PUT /api/messaging/platforms/{platform_id}` | `messaging` |  | `registered` | — | `true` |

## Personality (46)

| Surface | Operation | Feature | iOS | Repo Status | Stub / Packet | Verified |
| --- | --- | --- | :---: | --- | --- | :---: |
| EVENTS | `pet.changed` | `pet` |  | `absent` | — | `false` |
| EVENTS | `pet.generate.progress` | `pet` |  | `absent` | — | `false` |
| EVENTS | `pet.hatch.progress` | `pet` |  | `absent` | — | `false` |
| METHODS | `agents.list` | `agents` |  | `handled` | JR-STUB-M001 / JR-001 | `true` |
| METHODS | `pet.cancel` | `pet` | yes | `unsupported` | — | `true` |
| METHODS | `pet.cells` | `pet` | yes | `unsupported` | — | `true` |
| METHODS | `pet.disable` | `pet` | yes | `unsupported` | — | `true` |
| METHODS | `pet.export` | `pet` | yes | `unsupported` | — | `true` |
| METHODS | `pet.gallery` | `pet` | yes | `unsupported` | — | `true` |
| METHODS | `pet.generate` | `pet` | yes | `unsupported` | — | `true` |
| METHODS | `pet.generate.status` | `pet` | yes | `unsupported` | — | `true` |
| METHODS | `pet.hatch` | `pet` | yes | `unsupported` | — | `true` |
| METHODS | `pet.info` | `pet` | yes | `unsupported` | — | `true` |
| METHODS | `pet.info.meta` | `pet` | yes | `unsupported` | — | `true` |
| METHODS | `pet.remove` | `pet` | yes | `unsupported` | — | `true` |
| METHODS | `pet.rename` | `pet` | yes | `unsupported` | — | `true` |
| METHODS | `pet.scale` | `pet` | yes | `unsupported` | — | `true` |
| METHODS | `pet.select` | `pet` | yes | `unsupported` | — | `true` |
| METHODS | `pet.thumb` | `pet` | yes | `unsupported` | — | `true` |
| METHODS | `profiles.configure` | `profiles` | yes | `handled` | — | `true` |
| METHODS | `profiles.create` | `profiles` | yes | `handled` | — | `true` |
| METHODS | `profiles.describe` | `profiles` | yes | `handled` | — | `true` |
| METHODS | `profiles.get_asset` | `profiles` | yes | `handled` | — | `true` |
| METHODS | `profiles.list` | `profiles` | yes | `handled` | — | `true` |
| METHODS | `profiles.set_asset` | `profiles` | yes | `handled` | — | `true` |
| Web routes | `DELETE /api/profiles/{name}` | `profiles` |  | `registered` | — | `true` |
| Web routes | `GET /api/profiles` | `profiles` | yes | `registered` | — | `true` |
| Web routes | `GET /api/profiles/active` | `profiles` | yes | `registered` | — | `true` |
| Web routes | `GET /api/profiles/projects/tree` | `profiles` | yes | `registered` | — | `true` |
| Web routes | `GET /api/profiles/sessions` | `profiles` |  | `registered` | — | `true` |
| Web routes | `GET /api/profiles/sessions/sidebar` | `profiles` |  | `registered` | — | `true` |
| Web routes | `GET /api/profiles/{name}/desktop-overlay` | `profiles` |  | `registered` | — | `true` |
| Web routes | `GET /api/profiles/{name}/setup-command` | `profiles` |  | `registered` | — | `true` |
| Web routes | `GET /api/profiles/{name}/soul` | `profiles` |  | `registered` | — | `true` |
| Web routes | `PATCH /api/profiles/{name}` | `profiles` |  | `registered` | — | `true` |
| Web routes | `POST /api/profiles` | `profiles` |  | `registered` | — | `true` |
| Web routes | `POST /api/profiles/active` | `profiles` |  | `registered` | — | `true` |
| Web routes | `POST /api/profiles/import` | `profiles` |  | `registered` | — | `true` |
| Web routes | `POST /api/profiles/sessions/pull-requests` | `profiles` |  | `registered` | — | `true` |
| Web routes | `POST /api/profiles/{name}/describe-auto` | `profiles` |  | `registered` | — | `true` |
| Web routes | `POST /api/profiles/{name}/export` | `profiles` |  | `registered` | — | `true` |
| Web routes | `POST /api/profiles/{name}/export/download` | `profiles` |  | `registered` | — | `true` |
| Web routes | `POST /api/profiles/{name}/open-terminal` | `profiles` |  | `registered` | — | `true` |
| Web routes | `PUT /api/profiles/{name}/description` | `profiles` |  | `registered` | — | `true` |
| Web routes | `PUT /api/profiles/{name}/model` | `profiles` |  | `registered` | — | `true` |
| Web routes | `PUT /api/profiles/{name}/soul` | `profiles` |  | `registered` | — | `true` |

## Decision-making (53)

| Surface | Operation | Feature | iOS | Repo Status | Stub / Packet | Verified |
| --- | --- | --- | :---: | --- | --- | :---: |
| EVENTS | `approval.cancelled` | `approval` |  | `referenced_in_source` | — | `true` |
| METHODS | `approval.pending` | `approval` | yes | `handled` | — | `true` |
| METHODS | `approval.received` | `approval` | yes | `handled` | — | `true` |
| METHODS | `approval.respond` | `approval` | yes | `handled` | — | `true` |
| SERVER_REQUESTS | `approval` | `approvals` |  | `referenced_in_source` | — | `true` |
| Web routes | `DELETE /api/plugins/kanban/attachments/{attachment_id}` | `kanban` |  | `registered` | JR-STUB-H006 / JR-019 | `true` |
| Web routes | `DELETE /api/plugins/kanban/boards/{slug}` | `kanban` |  | `registered` | JR-STUB-H007 / JR-020 | `true` |
| Web routes | `DELETE /api/plugins/kanban/links` | `kanban` |  | `registered` | JR-STUB-H008 / JR-028 | `true` |
| Web routes | `DELETE /api/plugins/kanban/tasks/{task_id}` | `kanban` |  | `registered` | JR-STUB-H009 / JR-035 | `true` |
| Web routes | `DELETE /api/plugins/kanban/tasks/{task_id}/home-subscribe/{platform}` | `kanban` |  | `registered` | JR-STUB-H010 / JR-035 | `true` |
| Web routes | `GET /api/plugins/kanban/assignees` | `kanban` |  | `registered` | JR-STUB-H018 / JR-018 | `true` |
| Web routes | `GET /api/plugins/kanban/attachments/{attachment_id}` | `kanban` |  | `registered` | JR-STUB-H019 / JR-019 | `true` |
| Web routes | `GET /api/plugins/kanban/board` | `kanban` |  | `registered` | — | `true` |
| Web routes | `GET /api/plugins/kanban/boards` | `kanban` | yes | `registered` | — | `true` |
| Web routes | `GET /api/plugins/kanban/config` | `kanban` |  | `registered` | JR-STUB-H020 / JR-022 | `true` |
| Web routes | `GET /api/plugins/kanban/diagnostics` | `kanban` |  | `registered` | JR-STUB-H021 / JR-023 | `true` |
| Web routes | `GET /api/plugins/kanban/home-channels` | `kanban` |  | `registered` | JR-STUB-H022 / JR-027 | `true` |
| Web routes | `GET /api/plugins/kanban/model-options` | `kanban` |  | `registered` | JR-STUB-H023 / JR-029 | `true` |
| Web routes | `GET /api/plugins/kanban/orchestration` | `kanban` |  | `registered` | JR-STUB-H024 / JR-030 | `true` |
| Web routes | `GET /api/plugins/kanban/profiles` | `kanban` |  | `registered` | JR-STUB-H025 / JR-031 | `true` |
| Web routes | `GET /api/plugins/kanban/projects` | `kanban` |  | `registered` | JR-STUB-H026 / JR-032 | `true` |
| Web routes | `GET /api/plugins/kanban/runs/{run_id}` | `kanban` |  | `registered` | JR-STUB-H027 / JR-033 | `true` |
| Web routes | `GET /api/plugins/kanban/runs/{run_id}/inspect` | `kanban` |  | `registered` | JR-STUB-H028 / JR-033 | `true` |
| Web routes | `GET /api/plugins/kanban/stats` | `kanban` |  | `registered` | JR-STUB-H029 / JR-034 | `true` |
| Web routes | `GET /api/plugins/kanban/tasks/{task_id}` | `kanban` |  | `registered` | — | `true` |
| Web routes | `GET /api/plugins/kanban/tasks/{task_id}/attachments` | `kanban` |  | `registered` | JR-STUB-H030 / JR-035 | `true` |
| Web routes | `GET /api/plugins/kanban/tasks/{task_id}/log` | `kanban` |  | `registered` | JR-STUB-H031 / JR-036 | `true` |
| Web routes | `GET /api/plugins/kanban/workers/active` | `kanban` |  | `registered` | JR-STUB-H032 / JR-039 | `true` |
| Web routes | `GET /api/plugins/kanban/workflow` | `kanban` |  | `registered` | JR-STUB-H033 / JR-040 | `true` |
| Web routes | `PATCH /api/plugins/kanban/boards/{slug}` | `kanban` |  | `registered` | JR-STUB-H038 / JR-020 | `true` |
| Web routes | `PATCH /api/plugins/kanban/profiles/{profile_name}` | `kanban` |  | `registered` | JR-STUB-H039 / JR-031 | `true` |
| Web routes | `PATCH /api/plugins/kanban/tasks/{task_id}` | `kanban` |  | `registered` | — | `true` |
| Web routes | `POST /api/plugins/kanban/boards` | `kanban` |  | `registered` | JR-STUB-H044 / JR-020 | `true` |
| Web routes | `POST /api/plugins/kanban/boards/import` | `kanban` |  | `registered` | JR-STUB-H045 / JR-021 | `true` |
| Web routes | `POST /api/plugins/kanban/boards/{slug}/export` | `kanban` |  | `registered` | JR-STUB-H046 / JR-021 | `true` |
| Web routes | `POST /api/plugins/kanban/boards/{slug}/switch` | `kanban` |  | `registered` | JR-STUB-H047 / JR-021 | `true` |
| Web routes | `POST /api/plugins/kanban/dispatch` | `kanban` |  | `registered` | JR-STUB-H048 / JR-024 | `true` |
| Web routes | `POST /api/plugins/kanban/estimate` | `kanban` |  | `registered` | JR-STUB-H049 / JR-025 | `true` |
| Web routes | `POST /api/plugins/kanban/links` | `kanban` |  | `registered` | JR-STUB-H050 / JR-028 | `true` |
| Web routes | `POST /api/plugins/kanban/profiles/{profile_name}/describe-auto` | `kanban` |  | `registered` | JR-STUB-H051 / JR-031 | `true` |
| Web routes | `POST /api/plugins/kanban/runs/{run_id}/terminate` | `kanban` |  | `registered` | JR-STUB-H052 / JR-033 | `true` |
| Web routes | `POST /api/plugins/kanban/tasks` | `kanban` |  | `registered` | — | `true` |
| Web routes | `POST /api/plugins/kanban/tasks/bulk` | `kanban` |  | `registered` | JR-STUB-H053 / JR-036 | `true` |
| Web routes | `POST /api/plugins/kanban/tasks/{task_id}/attachments` | `kanban` |  | `registered` | JR-STUB-H054 / JR-036 | `true` |
| Web routes | `POST /api/plugins/kanban/tasks/{task_id}/comments` | `kanban` |  | `registered` | — | `true` |
| Web routes | `POST /api/plugins/kanban/tasks/{task_id}/decompose` | `kanban` |  | `registered` | JR-STUB-H055 / JR-037 | `true` |
| Web routes | `POST /api/plugins/kanban/tasks/{task_id}/estimate` | `kanban` |  | `registered` | JR-STUB-H056 / JR-037 | `true` |
| Web routes | `POST /api/plugins/kanban/tasks/{task_id}/home-subscribe/{platform}` | `kanban` |  | `registered` | JR-STUB-H057 / JR-037 | `true` |
| Web routes | `POST /api/plugins/kanban/tasks/{task_id}/reassign` | `kanban` |  | `registered` | JR-STUB-H058 / JR-038 | `true` |
| Web routes | `POST /api/plugins/kanban/tasks/{task_id}/reclaim` | `kanban` |  | `registered` | JR-STUB-H059 / JR-038 | `true` |
| Web routes | `POST /api/plugins/kanban/tasks/{task_id}/specify` | `kanban` |  | `registered` | JR-STUB-H060 / JR-038 | `true` |
| Web routes | `PUT /api/plugins/kanban/orchestration` | `kanban` |  | `registered` | JR-STUB-H065 / JR-030 | `true` |
| Web routes | `WS /api/plugins/kanban/events` | `kanban` |  | `registered` | JR-STUB-H066 / JR-026 | `true` |

## Skills & Tools (62)

| Surface | Operation | Feature | iOS | Repo Status | Stub / Packet | Verified |
| --- | --- | --- | :---: | --- | --- | :---: |
| EVENTS | `skills.changed` | `skills` |  | `referenced_in_source` | — | `true` |
| METHODS | `mcp.catalog` | `mcp` | yes | `handled` | — | `true` |
| METHODS | `mcp.servers.add` | `mcp` |  | `handled` | JR-STUB-M015 / JR-042 | `true` |
| METHODS | `mcp.servers.list` | `mcp` | yes | `handled` | — | `true` |
| METHODS | `mcp.servers.oauth.callback` | `mcp` |  | `handled` | JR-STUB-M016 / JR-042 | `true` |
| METHODS | `mcp.servers.oauth.cancel` | `mcp` |  | `handled` | JR-STUB-M017 / JR-042 | `true` |
| METHODS | `mcp.servers.oauth.poll` | `mcp` |  | `handled` | JR-STUB-M018 / JR-043 | `true` |
| METHODS | `mcp.servers.oauth.start` | `mcp` |  | `handled` | JR-STUB-M019 / JR-043 | `true` |
| METHODS | `mcp.servers.remove` | `mcp` |  | `handled` | JR-STUB-M020 / JR-043 | `true` |
| METHODS | `mcp.servers.set_api_key` | `mcp` |  | `handled` | JR-STUB-M021 / JR-044 | `true` |
| METHODS | `mcp.servers.status` | `mcp` |  | `handled` | JR-STUB-M022 / JR-044 | `true` |
| METHODS | `mcp.servers.test` | `mcp` |  | `handled` | JR-STUB-M023 / JR-044 | `true` |
| METHODS | `plugins.catalog.lookup` | `plugins` | yes | `handled` | — | `true` |
| METHODS | `plugins.list` | `plugins` |  | `handled` | JR-STUB-M024 / JR-047 | `true` |
| METHODS | `plugins.manage` | `plugins` | yes | `handled` | — | `true` |
| METHODS | `skills.manage` | `skills` | yes | `handled` | — | `true` |
| METHODS | `skills.reload` | `skills` | yes | `handled` | — | `true` |
| METHODS | `tools.configure` | `tools` | yes | `handled` | — | `true` |
| METHODS | `tools.list` | `tools` |  | `handled` | JR-STUB-M038 / JR-004 | `true` |
| METHODS | `tools.show` | `tools` | yes | `handled` | — | `true` |
| METHODS | `toolsets.list` | `toolsets` |  | `handled` | JR-STUB-M039 / JR-005 | `true` |
| SERVER_REQUESTS | `plugin.request` | `plugins` |  | `referenced_in_source` | — | `true` |
| Web routes | `DELETE /api/mcp/oauth/flows/{flow_id}` | `mcp` |  | `registered` | — | `true` |
| Web routes | `DELETE /api/mcp/servers/{name}` | `mcp` |  | `registered` | — | `true` |
| Web routes | `GET /api/mcp/catalog` | `mcp` |  | `registered` | — | `true` |
| Web routes | `GET /api/mcp/oauth/callback/{server_name:path}` | `mcp` |  | `registered` | — | `true` |
| Web routes | `GET /api/mcp/oauth/flows/{flow_id}` | `mcp` |  | `registered` | — | `true` |
| Web routes | `GET /api/mcp/servers` | `mcp` |  | `registered` | — | `true` |
| Web routes | `GET /api/skills` | `skills` | yes | `registered` | — | `true` |
| Web routes | `GET /api/skills/content` | `skills` |  | `registered` | — | `true` |
| Web routes | `GET /api/skills/hub/official` | `skills` |  | `registered` | — | `true` |
| Web routes | `GET /api/skills/hub/preview` | `skills` |  | `registered` | — | `true` |
| Web routes | `GET /api/skills/hub/scan` | `skills` |  | `registered` | — | `true` |
| Web routes | `GET /api/skills/hub/search` | `skills` |  | `registered` | — | `true` |
| Web routes | `GET /api/skills/hub/sources` | `skills` |  | `registered` | — | `true` |
| Web routes | `GET /api/skills/hub/updates` | `skills` |  | `registered` | — | `true` |
| Web routes | `GET /api/tools/computer-use/status` | `tools` |  | `registered` | — | `true` |
| Web routes | `GET /api/tools/terminal/backends` | `tools` |  | `registered` | — | `true` |
| Web routes | `GET /api/tools/toolsets` | `tools` |  | `registered` | — | `true` |
| Web routes | `GET /api/tools/toolsets/{name}/config` | `tools` |  | `registered` | — | `true` |
| Web routes | `GET /api/tools/toolsets/{name}/models` | `tools` |  | `registered` | — | `true` |
| Web routes | `POST /api/mcp/catalog/install` | `mcp` |  | `registered` | — | `true` |
| Web routes | `POST /api/mcp/servers` | `mcp` |  | `registered` | — | `true` |
| Web routes | `POST /api/mcp/servers/{name:path}/auth` | `mcp` |  | `registered` | — | `true` |
| Web routes | `POST /api/mcp/servers/{name}/test` | `mcp` |  | `registered` | — | `true` |
| Web routes | `POST /api/skills` | `skills` |  | `registered` | — | `true` |
| Web routes | `POST /api/skills/hub/install` | `skills` |  | `registered` | — | `true` |
| Web routes | `POST /api/skills/hub/uninstall` | `skills` |  | `registered` | — | `true` |
| Web routes | `POST /api/skills/hub/update` | `skills` |  | `registered` | — | `true` |
| Web routes | `POST /api/tools/computer-use/permissions/grant` | `tools` |  | `registered` | — | `true` |
| Web routes | `POST /api/tools/toolsets/{name}/post-setup` | `tools` |  | `registered` | — | `true` |
| Web routes | `PUT /api/mcp/servers` | `mcp` |  | `registered` | — | `true` |
| Web routes | `PUT /api/mcp/servers/{name}/enabled` | `mcp` |  | `registered` | — | `true` |
| Web routes | `PUT /api/mcp/servers/{name}/tools` | `mcp` |  | `registered` | — | `true` |
| Web routes | `PUT /api/skills/content` | `skills` |  | `registered` | — | `true` |
| Web routes | `PUT /api/skills/lock` | `skills` |  | `registered` | — | `true` |
| Web routes | `PUT /api/skills/toggle` | `skills` |  | `registered` | — | `true` |
| Web routes | `PUT /api/tools/terminal/backend` | `tools` |  | `registered` | — | `true` |
| Web routes | `PUT /api/tools/toolsets/{name}` | `tools` |  | `registered` | — | `true` |
| Web routes | `PUT /api/tools/toolsets/{name}/env` | `tools` |  | `registered` | — | `true` |
| Web routes | `PUT /api/tools/toolsets/{name}/model` | `tools` |  | `registered` | — | `true` |
| Web routes | `PUT /api/tools/toolsets/{name}/provider` | `tools` |  | `registered` | — | `true` |

## Automation (21)

| Surface | Operation | Feature | iOS | Repo Status | Stub / Packet | Verified |
| --- | --- | --- | :---: | --- | --- | :---: |
| EVENTS | `cron.changed` | `cron` |  | `referenced_in_source` | — | `true` |
| METHODS | `cron.manage` | `cron` | yes | `handled` | — | `true` |
| METHODS | `process.kill` | `process` | yes | `unsupported` | — | `true` |
| METHODS | `process.list` | `process` | yes | `handled` | — | `true` |
| METHODS | `process.stop` | `process` |  | `handled` | JR-STUB-M025 / JR-048 | `true` |
| Web routes | `DELETE /api/cron/jobs/{job_id}` | `cron` |  | `registered` | — | `true` |
| Web routes | `GET /api/cron/blueprints` | `cron` |  | `registered` | — | `true` |
| Web routes | `GET /api/cron/delivery-targets` | `cron` |  | `registered` | — | `true` |
| Web routes | `GET /api/cron/jobs` | `cron` | yes | `registered` | — | `true` |
| Web routes | `GET /api/cron/jobs/paused/{draft_id}` | `cron` |  | `registered` | — | `true` |
| Web routes | `GET /api/cron/jobs/{job_id}` | `cron` |  | `registered` | — | `true` |
| Web routes | `GET /api/cron/jobs/{job_id}/runs` | `cron` |  | `registered` | — | `true` |
| Web routes | `POST /api/cron/blueprints/instantiate` | `cron` |  | `registered` | — | `true` |
| Web routes | `POST /api/cron/fire` | `cron` |  | `registered` | — | `true` |
| Web routes | `POST /api/cron/jobs` | `cron` |  | `registered` | — | `true` |
| Web routes | `POST /api/cron/jobs/paused/{draft_id}` | `cron` |  | `registered` | — | `true` |
| Web routes | `POST /api/cron/jobs/{job_id}/cancel` | `cron` |  | `registered` | — | `true` |
| Web routes | `POST /api/cron/jobs/{job_id}/pause` | `cron` |  | `registered` | — | `true` |
| Web routes | `POST /api/cron/jobs/{job_id}/resume` | `cron` |  | `registered` | — | `true` |
| Web routes | `POST /api/cron/jobs/{job_id}/trigger` | `cron` |  | `registered` | — | `true` |
| Web routes | `PUT /api/cron/jobs/{job_id}` | `cron` |  | `registered` | — | `true` |

## Motor control (0)

_No Hermes compatibility API doors assigned to this domain (native Jaeger hardware/motor surfaces)._

## Hardware (4)

| Surface | Operation | Feature | iOS | Repo Status | Stub / Packet | Verified |
| --- | --- | --- | :---: | --- | --- | :---: |
| SERVER_REQUESTS | `device.authorize` | `device-bridge` |  | `referenced_in_source` | — | `true` |
| SERVER_REQUESTS | `device.cancel` | `device-bridge` |  | `referenced_in_source` | — | `true` |
| SERVER_REQUESTS | `device.exec` | `device-bridge` |  | `referenced_in_source` | — | `true` |
| SERVER_REQUESTS | `device.release` | `device-bridge` |  | `referenced_in_source` | — | `true` |

## Interfaces (307)

| Surface | Operation | Feature | iOS | Repo Status | Stub / Packet | Verified |
| --- | --- | --- | :---: | --- | --- | :---: |
| EVENTS | `agent.print` | `agent` |  | `referenced_in_source` | — | `true` |
| EVENTS | `agent.terminal.output` | `agent` |  | `referenced_in_source` | — | `true` |
| EVENTS | `background.complete` | `background` |  | `referenced_in_source` | — | `true` |
| EVENTS | `bot_relay.outbox.pending` | `bot_relay` |  | `referenced_in_source` | — | `true` |
| EVENTS | `browser.progress` | `browser` |  | `referenced_in_source` | — | `true` |
| EVENTS | `btw.complete` | `btw` |  | `referenced_in_source` | — | `true` |
| EVENTS | `connection.request` | `connection` |  | `referenced_in_source` | — | `true` |
| EVENTS | `connection.update` | `connection` |  | `referenced_in_source` | — | `true` |
| EVENTS | `display.install.done` | `display` |  | `absent` | — | `false` |
| EVENTS | `display.install.log` | `display` |  | `absent` | — | `false` |
| EVENTS | `display.lease` | `display` |  | `referenced_in_source` | — | `true` |
| EVENTS | `display.status` | `display` | yes | `referenced_in_source` | — | `true` |
| EVENTS | `error` | `error` |  | `referenced_in_source` | — | `true` |
| EVENTS | `free_tier.challenge` | `free_tier` |  | `absent` | — | `false` |
| EVENTS | `gateway.ready` | `gateway` |  | `referenced_in_source` | — | `true` |
| EVENTS | `message.complete` | `message` |  | `referenced_in_source` | — | `true` |
| EVENTS | `message.delta` | `message` |  | `referenced_in_source` | — | `true` |
| EVENTS | `message.interim` | `message` |  | `referenced_in_source` | — | `true` |
| EVENTS | `message.reaction` | `message` |  | `referenced_in_source` | — | `true` |
| EVENTS | `message.start` | `message` |  | `referenced_in_source` | — | `true` |
| EVENTS | `moa.aggregating` | `moa` |  | `absent` | — | `false` |
| EVENTS | `moa.phase` | `moa` |  | `absent` | — | `false` |
| EVENTS | `moa.progress` | `moa` |  | `absent` | — | `false` |
| EVENTS | `moa.reference` | `moa` |  | `absent` | — | `false` |
| EVENTS | `model_catalog.changed` | `model_catalog` |  | `referenced_in_source` | — | `true` |
| EVENTS | `notice` | `notice` |  | `referenced_in_source` | — | `true` |
| EVENTS | `notification.clear` | `notification` |  | `referenced_in_source` | — | `true` |
| EVENTS | `notification.show` | `notification` |  | `referenced_in_source` | — | `true` |
| EVENTS | `onboarding.ended` | `onboarding` |  | `referenced_in_source` | — | `true` |
| EVENTS | `pairing.changed` | `pairing` |  | `referenced_in_source` | — | `true` |
| EVENTS | `pane.reveal` | `pane` |  | `referenced_in_source` | — | `true` |
| EVENTS | `platforms.changed` | `platforms` |  | `referenced_in_source` | — | `true` |
| EVENTS | `plugin.card` | `plugin` |  | `referenced_in_source` | — | `true` |
| EVENTS | `preview.close` | `preview` |  | `referenced_in_source` | — | `true` |
| EVENTS | `preview.open` | `preview` |  | `referenced_in_source` | — | `true` |
| EVENTS | `preview.restart.complete` | `preview` |  | `referenced_in_source` | — | `true` |
| EVENTS | `preview.restart.progress` | `preview` |  | `referenced_in_source` | — | `true` |
| EVENTS | `prompt.suggestion` | `prompt` |  | `absent` | — | `false` |
| EVENTS | `reaction` | `reaction` |  | `referenced_in_source` | — | `true` |
| EVENTS | `reasoning.available` | `reasoning` |  | `referenced_in_source` | — | `true` |
| EVENTS | `reasoning.delta` | `reasoning` |  | `referenced_in_source` | — | `true` |
| EVENTS | `request.cancel` | `request` |  | `referenced_in_source` | — | `true` |
| EVENTS | `review.summary` | `review` |  | `referenced_in_source` | — | `true` |
| EVENTS | `setup.ready` | `setup` |  | `referenced_in_source` | — | `true` |
| EVENTS | `skin.changed` | `skin` |  | `absent` | — | `false` |
| EVENTS | `status.update` | `status` |  | `referenced_in_source` | — | `true` |
| EVENTS | `subagent.complete` | `subagent` |  | `referenced_in_source` | — | `true` |
| EVENTS | `subagent.progress` | `subagent` |  | `referenced_in_source` | — | `true` |
| EVENTS | `subagent.spawn_requested` | `subagent` |  | `referenced_in_source` | — | `true` |
| EVENTS | `subagent.start` | `subagent` |  | `referenced_in_source` | — | `true` |
| EVENTS | `subagent.thinking` | `subagent` |  | `referenced_in_source` | — | `true` |
| EVENTS | `subagent.tool` | `subagent` |  | `referenced_in_source` | — | `true` |
| EVENTS | `terminal.close` | `terminal` |  | `referenced_in_source` | — | `true` |
| EVENTS | `thinking.delta` | `thinking` |  | `referenced_in_source` | — | `true` |
| EVENTS | `tip.show` | `tip` |  | `absent` | — | `false` |
| EVENTS | `todo.updated` | `todo` |  | `referenced_in_source` | — | `true` |
| EVENTS | `tool.complete` | `tool` |  | `referenced_in_source` | — | `true` |
| EVENTS | `tool.generating` | `tool` |  | `referenced_in_source` | — | `true` |
| EVENTS | `tool.output_risk` | `tool` |  | `referenced_in_source` | — | `true` |
| EVENTS | `tool.progress` | `tool` |  | `referenced_in_source` | — | `true` |
| EVENTS | `tool.start` | `tool` |  | `referenced_in_source` | — | `true` |
| EVENTS | `voice.interrupted` | `voice` |  | `referenced_in_source` | — | `true` |
| EVENTS | `voice.partial` | `voice` |  | `referenced_in_source` | — | `true` |
| EVENTS | `voice.status` | `voice` |  | `referenced_in_source` | — | `true` |
| EVENTS | `voice.transcript` | `voice` |  | `referenced_in_source` | — | `true` |
| EVENTS | `wake.detected` | `wake` |  | `referenced_in_source` | — | `true` |
| METHODS | `bot_delivery.list` | `bot_delivery` | yes | `handled` | — | `true` |
| METHODS | `bot_relay.deliver` | `bot_relay` | yes | `handled` | — | `true` |
| METHODS | `bot_relay.outbox.drain` | `bot_relay` | yes | `handled` | — | `true` |
| METHODS | `bot_relay.reply` | `bot_relay` | yes | `handled` | — | `true` |
| METHODS | `bot_relay.roster.sync` | `bot_relay` | yes | `handled` | — | `true` |
| METHODS | `browser.manage` | `browser` | yes | `unsupported` | — | `true` |
| METHODS | `clarify.lock` | `clarify` | yes | `handled` | — | `true` |
| METHODS | `cli.exec` | `cli` | yes | `unsupported` | — | `true` |
| METHODS | `client.activity` | `client` | yes | `handled` | — | `true` |
| METHODS | `client.capabilities` | `client` | yes | `handled` | — | `true` |
| METHODS | `clipboard.paste` | `clipboard` | yes | `handled` | — | `true` |
| METHODS | `command.dispatch` | `command` | yes | `handled` | — | `true` |
| METHODS | `command.resolve` | `command` | yes | `handled` | — | `true` |
| METHODS | `commands.catalog` | `commands` | yes | `handled` | — | `true` |
| METHODS | `complete.path` | `complete` | yes | `handled` | — | `true` |
| METHODS | `complete.slash` | `complete` | yes | `handled` | — | `true` |
| METHODS | `connection.respond` | `connection` | yes | `unsupported` | — | `true` |
| METHODS | `connectors.accounts` | `connectors` | yes | `handled` | — | `true` |
| METHODS | `connectors.accounts.remove` | `connectors` | yes | `handled` | — | `true` |
| METHODS | `connectors.accounts.rename` | `connectors` | yes | `handled` | — | `true` |
| METHODS | `connectors.catalog` | `connectors` | yes | `handled` | — | `true` |
| METHODS | `connectors.connect` | `connectors` | yes | `policy_blocked` | — | `true` |
| METHODS | `connectors.list` | `connectors` | yes | `handled` | — | `true` |
| METHODS | `connectors.operation.status` | `connectors` | yes | `handled` | — | `true` |
| METHODS | `connectors.operation.wake` | `connectors` | yes | `handled` | — | `true` |
| METHODS | `connectors.policy.get` | `connectors` | yes | `handled` | — | `true` |
| METHODS | `connectors.policy.set` | `connectors` | yes | `handled` | — | `true` |
| METHODS | `connectors.tools` | `connectors` | yes | `handled` | — | `true` |
| METHODS | `delegation.pause` | `delegation` | yes | `handled` | — | `true` |
| METHODS | `delegation.status` | `delegation` | yes | `handled` | — | `true` |
| METHODS | `diagnostics.share_nous` | `diagnostics` | yes | `unsupported` | — | `true` |
| METHODS | `display.install` | `display` | yes | `unsupported` | — | `true` |
| METHODS | `display.lease.acquire` | `display` | yes | `handled` | — | `true` |
| METHODS | `display.lease.release` | `display` | yes | `handled` | — | `true` |
| METHODS | `display.observe` | `display` | yes | `unsupported` | — | `true` |
| METHODS | `display.start` | `display` | yes | `unsupported` | — | `true` |
| METHODS | `display.status` | `display` | yes | `handled` | — | `true` |
| METHODS | `display.stop` | `display` | yes | `unsupported` | — | `true` |
| METHODS | `display.switchSandboxImage` | `display` | yes | `unsupported` | — | `true` |
| METHODS | `display.thumbnail` | `display` | yes | `unsupported` | — | `true` |
| METHODS | `file.attach` | `file` | yes | `handled` | — | `true` |
| METHODS | `free_tier.ack_notice` | `free_tier` | yes | `unsupported` | — | `true` |
| METHODS | `free_tier.challenge_result` | `free_tier` | yes | `unsupported` | — | `true` |
| METHODS | `free_tier.claim_nudge` | `free_tier` | yes | `unsupported` | — | `true` |
| METHODS | `free_tier.provision` | `free_tier` | yes | `unsupported` | — | `true` |
| METHODS | `free_tier.status` | `free_tier` | yes | `unsupported` | — | `true` |
| METHODS | `gateway.capabilities` | `gateway` | yes | `handled` | — | `true` |
| METHODS | `handoff.fail` | `handoff` | yes | `unsupported` | — | `true` |
| METHODS | `handoff.request` | `handoff` | yes | `unsupported` | — | `true` |
| METHODS | `handoff.state` | `handoff` | yes | `unsupported` | — | `true` |
| METHODS | `i18n.catalog` | `i18n` | yes | `handled` | — | `true` |
| METHODS | `i18n.languages` | `i18n` | yes | `handled` | — | `true` |
| METHODS | `image.attach` | `image` | yes | `handled` | — | `true` |
| METHODS | `image.attach_bytes` | `image` | yes | `handled` | — | `true` |
| METHODS | `image.detach` | `image` | yes | `handled` | — | `true` |
| METHODS | `image.generate` | `image` | yes | `unsupported` | — | `true` |
| METHODS | `image.render` | `image` | yes | `handled` | — | `true` |
| METHODS | `input.detect_drop` | `input` | yes | `handled` | — | `true` |
| METHODS | `insights.get` | `insights` | yes | `handled` | — | `true` |
| METHODS | `llm.oneshot` | `llm` | yes | `handled` | — | `true` |
| METHODS | `machine.facts` | `machine` | yes | `handled` | — | `true` |
| METHODS | `media.attach` | `media` | yes | `handled` | — | `true` |
| METHODS | `media.attach_bytes` | `media` | yes | `handled` | — | `true` |
| METHODS | `message.react` | `message` | yes | `handled` | — | `true` |
| METHODS | `model.disconnect` | `model` | yes | `policy_blocked` | — | `true` |
| METHODS | `model.options` | `model` | yes | `handled` | — | `true` |
| METHODS | `model.save_key` | `model` | yes | `policy_blocked` | — | `true` |
| METHODS | `onboarding.set_run` | `onboarding` | yes | `handled` | — | `true` |
| METHODS | `onboarding.skip` | `onboarding` | yes | `handled` | — | `true` |
| METHODS | `onboarding.start` | `onboarding` | yes | `handled` | — | `true` |
| METHODS | `onboarding.state` | `onboarding` | yes | `handled` | — | `true` |
| METHODS | `paste.collapse` | `paste` | yes | `handled` | — | `true` |
| METHODS | `pdf.attach` | `pdf` | yes | `handled` | — | `true` |
| METHODS | `ping` | `ping` | yes | `handled` | — | `true` |
| METHODS | `preview.restart` | `preview` | yes | `unsupported` | — | `true` |
| METHODS | `project.facts` | `project` | yes | `handled` | — | `true` |
| METHODS | `prompt.background` | `prompt` | yes | `handled` | — | `true` |
| METHODS | `prompt.btw` | `prompt` | yes | `handled` | — | `true` |
| METHODS | `prompt.submit` | `prompt` | yes | `handled` | — | `true` |
| METHODS | `reload.env` | `reload` |  | `handled` | JR-STUB-M030 / JR-050 | `true` |
| METHODS | `reload.mcp` | `reload` | yes | `handled` | — | `true` |
| METHODS | `request.answer` | `request` | yes | `handled` | — | `true` |
| METHODS | `rollback.diff` | `rollback` | yes | `handled` | — | `true` |
| METHODS | `rollback.list` | `rollback` | yes | `handled` | — | `true` |
| METHODS | `rollback.restore` | `rollback` | yes | `handled` | — | `true` |
| METHODS | `setup.runtime_check` | `setup` | yes | `handled` | — | `true` |
| METHODS | `setup.status` | `setup` | yes | `handled` | — | `true` |
| METHODS | `shared_metrics.desktop_connections` | `shared_metrics` | yes | `unsupported` | — | `true` |
| METHODS | `shared_metrics.desktop_daily` | `shared_metrics` | yes | `unsupported` | — | `true` |
| METHODS | `shared_metrics.desktop_dislike` | `shared_metrics` | yes | `unsupported` | — | `true` |
| METHODS | `shared_metrics.desktop_feature_use` | `shared_metrics` | yes | `unsupported` | — | `true` |
| METHODS | `shared_metrics.desktop_friction` | `shared_metrics` | yes | `unsupported` | — | `true` |
| METHODS | `shared_metrics.desktop_long_frames` | `shared_metrics` | yes | `unsupported` | — | `true` |
| METHODS | `shared_metrics.desktop_onboarding` | `shared_metrics` | yes | `unsupported` | — | `true` |
| METHODS | `shared_metrics.set` | `shared_metrics` | yes | `unsupported` | — | `true` |
| METHODS | `shared_metrics.slash_command` | `shared_metrics` | yes | `unsupported` | — | `true` |
| METHODS | `shared_metrics.startup_latency` | `shared_metrics` | yes | `unsupported` | — | `true` |
| METHODS | `shared_metrics.status` | `shared_metrics` | yes | `unsupported` | — | `true` |
| METHODS | `shared_metrics.update_run` | `shared_metrics` | yes | `unsupported` | — | `true` |
| METHODS | `shell.exec` | `shell` | yes | `unsupported` | — | `true` |
| METHODS | `slash.exec` | `slash` | yes | `handled` | — | `true` |
| METHODS | `spawn_tree.list` | `spawn_tree` | yes | `handled` | — | `true` |
| METHODS | `spawn_tree.load` | `spawn_tree` | yes | `handled` | — | `true` |
| METHODS | `spawn_tree.save` | `spawn_tree` | yes | `handled` | — | `true` |
| METHODS | `subagent.interrupt` | `subagent` | yes | `handled` | — | `true` |
| METHODS | `subagent.list` | `subagent` | yes | `handled` | — | `true` |
| METHODS | `subagent.roster` | `subagent` | yes | `handled` | — | `true` |
| METHODS | `subagent.steer` | `subagent` | yes | `handled` | — | `true` |
| METHODS | `subagent.tail` | `subagent` | yes | `handled` | — | `true` |
| METHODS | `system.battery` | `system` | yes | `handled` | — | `true` |
| METHODS | `terminal.resize` | `terminal` | yes | `handled` | — | `true` |
| METHODS | `vault.add` | `vault` | yes | `policy_blocked` | — | `true` |
| METHODS | `vault.list` | `vault` | yes | `policy_blocked` | — | `true` |
| METHODS | `vault.lock` | `vault` | yes | `policy_blocked` | — | `true` |
| METHODS | `vault.preview.fill` | `vault` | yes | `policy_blocked` | — | `true` |
| METHODS | `vault.remove` | `vault` | yes | `policy_blocked` | — | `true` |
| METHODS | `vault.source.set` | `vault` | yes | `policy_blocked` | — | `true` |
| METHODS | `vault.sources` | `vault` | yes | `policy_blocked` | — | `true` |
| METHODS | `vault.unlock` | `vault` | yes | `policy_blocked` | — | `true` |
| METHODS | `vault.update` | `vault` | yes | `policy_blocked` | — | `true` |
| METHODS | `verification.status` | `verification` | yes | `handled` | — | `true` |
| METHODS | `voice.record` | `voice` | yes | `handled` | — | `true` |
| METHODS | `voice.toggle` | `voice` | yes | `handled` | — | `true` |
| METHODS | `voice.tts` | `voice` | yes | `handled` | — | `true` |
| METHODS | `wake.feed` | `wake` | yes | `handled` | — | `true` |
| METHODS | `wake.pause` | `wake` | yes | `handled` | — | `true` |
| METHODS | `wake.resume` | `wake` | yes | `handled` | — | `true` |
| METHODS | `wake.start` | `wake` | yes | `handled` | — | `true` |
| METHODS | `wake.status` | `wake` | yes | `handled` | — | `true` |
| METHODS | `wake.stop` | `wake` | yes | `handled` | — | `true` |
| SERVER_REQUESTS | `display.install.sudo` | `display` |  | `referenced_in_source` | — | `true` |
| SERVER_REQUESTS | `terminal.read` | `terminal` |  | `referenced_in_source` | — | `true` |
| Web routes | `DELETE /api/dashboard/agent-plugins/{name:path}` | `dashboard` |  | `registered` | JR-STUB-H001 / JR-011 | `true` |
| Web routes | `DELETE /api/env` | `env` |  | `honest_error` | — | `true` |
| Web routes | `GET /` | `root` |  | `registered` | — | `true` |
| Web routes | `GET /api/actions/{name}/status` | `actions` |  | `registered` | — | `true` |
| Web routes | `GET /api/chat/workspaces` | `chat` | yes | `registered` | — | `true` |
| Web routes | `GET /api/cloud/agents` | `cloud` |  | `honest_error` | — | `true` |
| Web routes | `GET /api/cloud/machines` | `cloud` |  | `honest_error` | — | `true` |
| Web routes | `GET /api/curator` | `curator` |  | `registered` | — | `true` |
| Web routes | `GET /api/dashboard/font` | `dashboard` |  | `registered` | — | `true` |
| Web routes | `GET /api/dashboard/plugins` | `dashboard` |  | `registered` | — | `true` |
| Web routes | `GET /api/dashboard/plugins/auto-update` | `dashboard` |  | `registered` | JR-STUB-H013 / JR-011 | `true` |
| Web routes | `GET /api/dashboard/plugins/catalog` | `dashboard` |  | `registered` | — | `true` |
| Web routes | `GET /api/dashboard/plugins/hub` | `dashboard` | yes | `registered` | — | `true` |
| Web routes | `GET /api/dashboard/plugins/rescan` | `dashboard` |  | `registered` | JR-STUB-H014 / JR-011 | `true` |
| Web routes | `GET /api/dashboard/themes` | `dashboard` |  | `registered` | — | `true` |
| Web routes | `GET /api/delegation/routing` | `delegation` |  | `registered` | — | `true` |
| Web routes | `GET /api/desktop-plugins/list` | `desktop-plugins` |  | `registered` | — | `true` |
| Web routes | `GET /api/desktop-plugins/read` | `desktop-plugins` |  | `registered` | — | `true` |
| Web routes | `GET /api/desktop-plugins/root` | `desktop-plugins` |  | `registered` | — | `true` |
| Web routes | `GET /api/egress/status` | `egress` |  | `registered` | — | `true` |
| Web routes | `GET /api/env` | `env` |  | `registered` | — | `true` |
| Web routes | `GET /api/gateway/migrate/backends/plan` | `gateway` |  | `registered` | — | `true` |
| Web routes | `GET /api/gateway/migrate/backends/status` | `gateway` |  | `registered` | — | `true` |
| Web routes | `GET /api/gateway/migrate/plan` | `gateway` |  | `registered` | — | `true` |
| Web routes | `GET /api/hermes/update/active-work` | `hermes` |  | `registered` | — | `true` |
| Web routes | `GET /api/hermes/update/check` | `hermes` |  | `registered` | — | `true` |
| Web routes | `GET /api/hermes/update/receipt` | `hermes` |  | `registered` | — | `true` |
| Web routes | `GET /api/host/identity` | `host` |  | `registered` | — | `true` |
| Web routes | `GET /api/linear/issue` | `linear` |  | `honest_error` | — | `true` |
| Web routes | `GET /api/logs` | `logs` |  | `registered` | — | `true` |
| Web routes | `GET /api/media` | `media` |  | `registered` | — | `true` |
| Web routes | `GET /api/media/proxy` | `media` |  | `registered` | — | `true` |
| Web routes | `GET /api/model/auxiliary` | `model` |  | `registered` | — | `true` |
| Web routes | `GET /api/model/info` | `model` |  | `registered` | — | `true` |
| Web routes | `GET /api/model/moa` | `model` |  | `registered` | — | `true` |
| Web routes | `GET /api/model/options` | `model` |  | `registered` | — | `true` |
| Web routes | `GET /api/model/recommended-default` | `model` |  | `registered` | — | `true` |
| Web routes | `GET /api/pairing` | `pairing` |  | `registered` | — | `true` |
| Web routes | `GET /api/portal` | `portal` |  | `honest_error` | — | `true` |
| Web routes | `GET /api/shared-metrics/consent` | `shared-metrics` |  | `registered` | — | `true` |
| Web routes | `GET /api/ssh/ownership` | `ssh` |  | `registered` | — | `true` |
| Web routes | `GET /api/status` | `status` | yes | `registered` | — | `true` |
| Web routes | `GET /api/system/stats` | `system` |  | `registered` | — | `true` |
| Web routes | `GET /api/ui-preferences` | `ui-preferences` |  | `registered` | — | `true` |
| Web routes | `GET /api/webapp-access/status` | `webapp-access` |  | `registered` | — | `true` |
| Web routes | `GET /dashboard-plugins/@{profile}/{plugin_name}/{file_path:path}` | `dashboard-plugins` |  | `registered` | JR-STUB-H036 / JR-006 | `true` |
| Web routes | `GET /dashboard-plugins/{plugin_name}/{file_path:path}` | `dashboard-plugins` |  | `registered` | JR-STUB-H037 / JR-006 | `true` |
| Web routes | `GET /login` | `login` |  | `registered` | — | `true` |
| Web routes | `GET /webapp/launch` | `webapp` |  | `registered` | — | `true` |
| Web routes | `GET /webapp/window` | `webapp` |  | `registered` | — | `true` |
| Web routes | `HEAD /api/files/stream` | `HEAD /api/files/stream` |  | `registered` | — | `true` |
| Web routes | `HEAD /api/fs/download` | `HEAD /api/fs/download` |  | `registered` | — | `true` |
| Web routes | `PATCH /api/ui-preferences` | `ui-preferences` |  | `registered` | — | `true` |
| Web routes | `POST /api/chat/file-upload` | `chat` |  | `registered` | — | `true` |
| Web routes | `POST /api/chat/image-upload` | `chat` |  | `registered` | — | `true` |
| Web routes | `POST /api/chat/media-upload` | `chat` |  | `registered` | — | `true` |
| Web routes | `POST /api/cloud/agents/{agent_id}/connect` | `cloud` |  | `honest_error` | — | `true` |
| Web routes | `POST /api/cloud/agents/{agent_id}/start` | `cloud` |  | `honest_error` | — | `true` |
| Web routes | `POST /api/cloud/agents/{agent_id}/token` | `cloud` |  | `honest_error` | — | `true` |
| Web routes | `POST /api/cloud/machines/refresh` | `cloud` |  | `honest_error` | — | `true` |
| Web routes | `POST /api/curator/run` | `curator` |  | `registered` | — | `true` |
| Web routes | `POST /api/dashboard/agent-plugins/activate` | `dashboard` |  | `registered` | — | `true` |
| Web routes | `POST /api/dashboard/agent-plugins/install` | `dashboard` |  | `registered` | — | `true` |
| Web routes | `POST /api/dashboard/agent-plugins/update-all` | `dashboard` |  | `registered` | — | `true` |
| Web routes | `POST /api/dashboard/agent-plugins/{name:path}/disable` | `dashboard` |  | `registered` | — | `true` |
| Web routes | `POST /api/dashboard/agent-plugins/{name:path}/enable` | `dashboard` |  | `registered` | — | `true` |
| Web routes | `POST /api/dashboard/agent-plugins/{name:path}/update` | `dashboard` |  | `registered` | — | `true` |
| Web routes | `POST /api/dashboard/plugins/{name:path}/visibility` | `dashboard` |  | `registered` | JR-STUB-H041 / JR-012 | `true` |
| Web routes | `POST /api/desktop-plugins/adopt` | `desktop-plugins` |  | `registered` | — | `true` |
| Web routes | `POST /api/desktop-plugins/reconcile` | `desktop-plugins` |  | `registered` | — | `true` |
| Web routes | `POST /api/env/reveal` | `env` |  | `honest_error` | — | `true` |
| Web routes | `POST /api/gateway/drain` | `gateway` |  | `registered` | — | `true` |
| Web routes | `POST /api/gateway/migrate` | `gateway` |  | `honest_error` | — | `true` |
| Web routes | `POST /api/gateway/migrate/backends/apply` | `gateway` |  | `honest_error` | — | `true` |
| Web routes | `POST /api/gateway/migrate/backends/restore` | `gateway` |  | `honest_error` | — | `true` |
| Web routes | `POST /api/gateway/restart` | `gateway` |  | `registered` | — | `true` |
| Web routes | `POST /api/gateway/start` | `gateway` |  | `registered` | — | `true` |
| Web routes | `POST /api/gateway/stop` | `gateway` |  | `registered` | — | `true` |
| Web routes | `POST /api/hermes/update` | `hermes` |  | `honest_error` | — | `true` |
| Web routes | `POST /api/hermes/update/cancel` | `hermes` |  | `honest_error` | — | `true` |
| Web routes | `POST /api/hermes/update/channel` | `hermes` |  | `registered` | — | `true` |
| Web routes | `POST /api/model/set` | `model` |  | `registered` | — | `true` |
| Web routes | `POST /api/pairing/approve` | `pairing` |  | `registered` | — | `true` |
| Web routes | `POST /api/pairing/clear-pending` | `pairing` |  | `registered` | — | `true` |
| Web routes | `POST /api/pairing/revoke` | `pairing` |  | `registered` | — | `true` |
| Web routes | `POST /api/webapp-access/restart` | `webapp-access` |  | `registered` | — | `true` |
| Web routes | `POST /api/webapp-access/start` | `webapp-access` |  | `registered` | — | `true` |
| Web routes | `POST /api/webapp-access/stop` | `webapp-access` |  | `registered` | — | `true` |
| Web routes | `POST /api/webapp/socket-ticket` | `webapp` |  | `registered` | — | `true` |
| Web routes | `POST /api/webapp/window-ticket` | `webapp` |  | `registered` | — | `true` |
| Web routes | `POST /webapp/window-session` | `webapp` |  | `registered` | — | `true` |
| Web routes | `PUT /api/curator/paused` | `curator` |  | `registered` | — | `true` |
| Web routes | `PUT /api/dashboard/font` | `dashboard` |  | `registered` | — | `true` |
| Web routes | `PUT /api/dashboard/plugin-providers` | `dashboard` |  | `registered` | JR-STUB-H063 / JR-012 | `true` |
| Web routes | `PUT /api/dashboard/plugins/auto-update` | `dashboard` |  | `registered` | — | `true` |
| Web routes | `PUT /api/dashboard/theme` | `dashboard` |  | `registered` | — | `true` |
| Web routes | `PUT /api/delegation/backend` | `delegation` |  | `registered` | — | `true` |
| Web routes | `PUT /api/delegation/backends/model_map` | `delegation` |  | `registered` | — | `true` |
| Web routes | `PUT /api/delegation/backends/profile_routes` | `delegation` |  | `registered` | — | `true` |
| Web routes | `PUT /api/env` | `env` |  | `honest_error` | — | `true` |
| Web routes | `PUT /api/model/moa` | `model` |  | `registered` | — | `true` |
| Web routes | `PUT /api/shared-metrics/consent` | `shared-metrics` |  | `registered` | — | `true` |
| Web routes | `WS /api/console` | `console` |  | `registered` | — | `true` |
| Web routes | `WS /api/display/ws` | `display` |  | `registered` | — | `true` |
| Web routes | `WS /api/events` | `events` |  | `registered` | — | `true` |
| Web routes | `WS /api/host-terminal` | `host-terminal` |  | `registered` | — | `true` |
| Web routes | `WS /api/pty` | `pty` |  | `registered` | — | `true` |
| Web routes | `WS /api/pub` | `pub` |  | `registered` | — | `true` |
| Web routes | `WS /api/ws` | `ws` | yes | `registered` | — | `true` |

## Connectivity (34)

| Surface | Operation | Feature | iOS | Repo Status | Stub / Packet | Verified |
| --- | --- | --- | :---: | --- | --- | :---: |
| Web routes | `DELETE /api/gateway-connections/{connection_id}` | `gateway-connections` |  | `registered` | — | `true` |
| Web routes | `DELETE /api/gateway-connections/{connection_id}/oauth` | `gateway-connections` |  | `honest_error` | JR-STUB-H002 / JR-014 | `true` |
| Web routes | `DELETE /api/gateway-connections/{connection_id}/ssh` | `gateway-connections` |  | `honest_error` | JR-STUB-H003 / JR-014 | `true` |
| Web routes | `DELETE /api/providers/custom-endpoints/{endpoint_id}` | `providers` |  | `registered` | — | `true` |
| Web routes | `DELETE /api/providers/oauth/sessions/{session_id}` | `providers` |  | `honest_error` | JR-STUB-H011 / JR-049 | `true` |
| Web routes | `DELETE /api/providers/oauth/{provider_id}` | `providers` |  | `honest_error` | JR-STUB-H012 / JR-049 | `true` |
| Web routes | `DELETE /api/providers/oauth/{provider_id}/accounts/{entry_id}` | `providers` |  | `honest_error` | — | `true` |
| Web routes | `DELETE /api/webhooks/{name}` | `webhooks` |  | `registered` | — | `true` |
| Web routes | `GET /api/gateway-connections` | `gateway-connections` |  | `registered` | — | `true` |
| Web routes | `GET /api/gateway-connections/{connection_id}/oauth` | `gateway-connections` |  | `honest_error` | — | `true` |
| Web routes | `GET /api/gateway-connections/{connection_id}/ssh` | `gateway-connections` |  | `honest_error` | JR-STUB-H016 / JR-014 | `true` |
| Web routes | `GET /api/providers/custom-endpoints` | `providers` |  | `registered` | — | `true` |
| Web routes | `GET /api/providers/oauth` | `providers` |  | `honest_error` | — | `true` |
| Web routes | `GET /api/providers/oauth/nous/handoff` | `providers` |  | `honest_error` | JR-STUB-H034 / JR-049 | `true` |
| Web routes | `GET /api/providers/oauth/{provider_id}/accounts` | `providers` |  | `honest_error` | — | `true` |
| Web routes | `GET /api/providers/oauth/{provider_id}/poll/{session_id}` | `providers` |  | `honest_error` | — | `true` |
| Web routes | `GET /api/webhooks` | `webhooks` |  | `registered` | — | `true` |
| Web routes | `POST /api/gateway-connections` | `gateway-connections` |  | `registered` | — | `true` |
| Web routes | `POST /api/gateway-connections/last-used` | `gateway-connections` |  | `registered` | JR-STUB-H042 / JR-015 | `true` |
| Web routes | `POST /api/gateway-connections/launch-mode` | `gateway-connections` |  | `registered` | JR-STUB-H043 / JR-015 | `true` |
| Web routes | `POST /api/gateway-connections/{connection_id}/oauth/complete` | `gateway-connections` |  | `honest_error` | — | `true` |
| Web routes | `POST /api/gateway-connections/{connection_id}/oauth/start` | `gateway-connections` |  | `honest_error` | — | `true` |
| Web routes | `POST /api/gateway-connections/{connection_id}/primary` | `gateway-connections` |  | `registered` | — | `true` |
| Web routes | `POST /api/gateway-connections/{connection_id}/ssh` | `gateway-connections` |  | `honest_error` | — | `true` |
| Web routes | `POST /api/gateway-connections/{connection_id}/test` | `gateway-connections` |  | `registered` | — | `true` |
| Web routes | `POST /api/providers/custom-endpoints` | `providers` |  | `registered` | — | `true` |
| Web routes | `POST /api/providers/custom-endpoints/validate` | `providers` |  | `honest_error` | — | `true` |
| Web routes | `POST /api/providers/custom-endpoints/{endpoint_id}/activate` | `providers` |  | `registered` | — | `true` |
| Web routes | `POST /api/providers/oauth/{provider_id}/start` | `providers` |  | `honest_error` | — | `true` |
| Web routes | `POST /api/providers/oauth/{provider_id}/submit` | `providers` |  | `honest_error` | — | `true` |
| Web routes | `POST /api/providers/validate` | `providers` |  | `honest_error` | — | `true` |
| Web routes | `POST /api/webhooks` | `webhooks` |  | `registered` | — | `true` |
| Web routes | `POST /api/webhooks/enable` | `webhooks` |  | `registered` | JR-STUB-H061 / JR-055 | `true` |
| Web routes | `PUT /api/webhooks/{name}/enabled` | `webhooks` |  | `registered` | — | `true` |

## Storage (71)

| Surface | Operation | Feature | iOS | Repo Status | Stub / Packet | Verified |
| --- | --- | --- | :---: | --- | --- | :---: |
| EVENTS | `projects.changed` | `projects` |  | `referenced_in_source` | — | `true` |
| METHODS | `projects.add_folder` | `projects` |  | `handled` | JR-STUB-M026 / JR-002 | `true` |
| METHODS | `projects.archive` | `projects` | yes | `handled` | — | `true` |
| METHODS | `projects.create` | `projects` | yes | `handled` | — | `true` |
| METHODS | `projects.delete` | `projects` | yes | `handled` | — | `true` |
| METHODS | `projects.discover_repos` | `projects` | yes | `handled` | — | `true` |
| METHODS | `projects.for_cwd` | `projects` | yes | `handled` | — | `true` |
| METHODS | `projects.get` | `projects` | yes | `handled` | — | `true` |
| METHODS | `projects.list` | `projects` | yes | `handled` | — | `true` |
| METHODS | `projects.project_sessions` | `projects` | yes | `handled` | — | `true` |
| METHODS | `projects.record_repos` | `projects` | yes | `handled` | — | `true` |
| METHODS | `projects.remove_folder` | `projects` |  | `handled` | JR-STUB-M027 / JR-002 | `true` |
| METHODS | `projects.set_active` | `projects` | yes | `handled` | — | `true` |
| METHODS | `projects.set_primary` | `projects` |  | `handled` | JR-STUB-M028 / JR-002 | `true` |
| METHODS | `projects.tree` | `projects` | yes | `handled` | — | `true` |
| METHODS | `projects.update` | `projects` |  | `handled` | JR-STUB-M029 / JR-003 | `true` |
| SERVER_REQUESTS | `clarify` | `clarifications` |  | `referenced_in_source` | — | `true` |
| SERVER_REQUESTS | `preview.act` | `preview` |  | `referenced_in_source` | — | `true` |
| SERVER_REQUESTS | `preview.read` | `preview` |  | `referenced_in_source` | — | `true` |
| SERVER_REQUESTS | `secret` | `secrets` |  | `referenced_in_source` | — | `true` |
| SERVER_REQUESTS | `setup_beat` | `setup` |  | `referenced_in_source` | — | `true` |
| SERVER_REQUESTS | `sudo` | `sudo` |  | `referenced_in_source` | — | `true` |
| SERVER_REQUESTS | `theme.apply` | `theme` |  | `referenced_in_source` | — | `true` |
| SERVER_REQUESTS | `theme.pick` | `theme` |  | `referenced_in_source` | — | `true` |
| SERVER_REQUESTS | `tour` | `tour` |  | `referenced_in_source` | — | `true` |
| SERVER_REQUESTS | `vault.code` | `vault` |  | `referenced_in_source` | — | `true` |
| SERVER_REQUESTS | `vault.save_login` | `vault` |  | `referenced_in_source` | — | `true` |
| SERVER_REQUESTS | `vault.unlock_prompt` | `vault` |  | `referenced_in_source` | — | `true` |
| SERVER_REQUESTS | `window.read` | `server-requests` |  | `referenced_in_source` | — | `true` |
| Web routes | `DELETE /api/files` | `files` |  | `registered` | — | `true` |
| Web routes | `GET /api/files` | `files` |  | `registered` | — | `true` |
| Web routes | `GET /api/files/download` | `files` |  | `registered` | — | `true` |
| Web routes | `GET /api/files/read` | `files` |  | `registered` | — | `true` |
| Web routes | `GET /api/files/stream` | `files` |  | `registered` | — | `true` |
| Web routes | `GET /api/fs/default-cwd` | `fs` |  | `registered` | — | `true` |
| Web routes | `GET /api/fs/download` | `fs` |  | `registered` | — | `true` |
| Web routes | `GET /api/fs/export-report/preflight` | `fs` |  | `registered` | JR-STUB-H015 / JR-013 | `true` |
| Web routes | `GET /api/fs/git-root` | `fs` |  | `registered` | — | `true` |
| Web routes | `GET /api/fs/list` | `fs` |  | `registered` | — | `true` |
| Web routes | `GET /api/fs/read-data-url` | `fs` |  | `registered` | — | `true` |
| Web routes | `GET /api/fs/read-text` | `fs` |  | `registered` | — | `true` |
| Web routes | `GET /api/fs/stat` | `fs` |  | `registered` | — | `true` |
| Web routes | `GET /api/git/base-branches` | `git` |  | `registered` | — | `true` |
| Web routes | `GET /api/git/branches` | `git` |  | `registered` | — | `true` |
| Web routes | `GET /api/git/file-diff` | `git` |  | `registered` | — | `true` |
| Web routes | `GET /api/git/gh-auth` | `git` |  | `registered` | — | `true` |
| Web routes | `GET /api/git/github-pr` | `git` |  | `registered` | — | `true` |
| Web routes | `GET /api/git/review/commit-context` | `git` |  | `registered` | — | `true` |
| Web routes | `GET /api/git/review/diff` | `git` |  | `registered` | — | `true` |
| Web routes | `GET /api/git/review/list` | `git` |  | `registered` | — | `true` |
| Web routes | `GET /api/git/review/rev-parse` | `git` |  | `registered` | — | `true` |
| Web routes | `GET /api/git/review/ship-info` | `git` |  | `registered` | — | `true` |
| Web routes | `GET /api/git/status` | `git` |  | `registered` | — | `true` |
| Web routes | `GET /api/git/worktrees` | `git` |  | `registered` | — | `true` |
| Web routes | `POST /api/files/mkdir` | `files` |  | `registered` | — | `true` |
| Web routes | `POST /api/files/ticket` | `files` |  | `registered` | — | `true` |
| Web routes | `POST /api/files/upload` | `files` |  | `registered` | — | `true` |
| Web routes | `POST /api/files/upload-stream` | `files` |  | `registered` | — | `true` |
| Web routes | `POST /api/fs/export-report` | `fs` |  | `registered` | — | `true` |
| Web routes | `POST /api/fs/rename` | `fs` |  | `registered` | — | `true` |
| Web routes | `POST /api/fs/write-text` | `fs` |  | `registered` | — | `true` |
| Web routes | `POST /api/git/branch/switch` | `git` |  | `registered` | — | `true` |
| Web routes | `POST /api/git/review/commit` | `git` |  | `registered` | — | `true` |
| Web routes | `POST /api/git/review/create-pr` | `git` |  | `registered` | — | `true` |
| Web routes | `POST /api/git/review/pr-list` | `git` |  | `registered` | — | `true` |
| Web routes | `POST /api/git/review/push` | `git` |  | `registered` | — | `true` |
| Web routes | `POST /api/git/review/revert` | `git` |  | `registered` | — | `true` |
| Web routes | `POST /api/git/review/stage` | `git` |  | `registered` | — | `true` |
| Web routes | `POST /api/git/review/unstage` | `git` |  | `registered` | — | `true` |
| Web routes | `POST /api/git/worktree/add` | `git` |  | `registered` | — | `true` |
| Web routes | `POST /api/git/worktree/remove` | `git` |  | `registered` | — | `true` |

## Security (35)

| Surface | Operation | Feature | iOS | Repo Status | Stub / Packet | Verified |
| --- | --- | --- | :---: | --- | --- | :---: |
| EVENTS | `billing.step_up.verification` | `billing` |  | `absent` | — | `false` |
| METHODS | `billing.auto_reload` | `billing` |  | `unsupported` | JR-STUB-M002 / JR-007 | `true` |
| METHODS | `billing.charge` | `billing` |  | `unsupported` | JR-STUB-M003 / JR-007 | `true` |
| METHODS | `billing.charge_status` | `billing` |  | `unsupported` | JR-STUB-M004 / JR-007 | `true` |
| METHODS | `billing.keep_going_on_credits` | `billing` |  | `unsupported` | JR-STUB-M005 / JR-008 | `true` |
| METHODS | `billing.state` | `billing` | yes | `unsupported` | — | `true` |
| METHODS | `billing.step_up` | `billing` | yes | `unsupported` | — | `true` |
| METHODS | `config.get` | `config` | yes | `handled` | — | `true` |
| METHODS | `config.set` | `config` | yes | `handled` | — | `true` |
| METHODS | `config.show` | `config` | yes | `handled` | — | `true` |
| METHODS | `subscription.change` | `subscription` |  | `unsupported` | JR-STUB-M034 / JR-052 | `true` |
| METHODS | `subscription.preview` | `subscription` | yes | `unsupported` | — | `true` |
| METHODS | `subscription.resume` | `subscription` |  | `unsupported` | JR-STUB-M035 / JR-052 | `true` |
| METHODS | `subscription.state` | `subscription` |  | `handled` | JR-STUB-M036 / JR-052 | `true` |
| METHODS | `subscription.upgrade` | `subscription` |  | `unsupported` | JR-STUB-M037 / JR-053 | `true` |
| Web routes | `DELETE /api/credentials/pool/{provider}/{index}` | `credentials` |  | `honest_error` | — | `true` |
| Web routes | `GET /api/auth/me` | `auth` | yes | `registered` | — | `true` |
| Web routes | `GET /api/auth/providers` | `auth` |  | `registered` | — | `true` |
| Web routes | `GET /api/config` | `config` |  | `registered` | — | `true` |
| Web routes | `GET /api/config/defaults` | `config` |  | `registered` | — | `true` |
| Web routes | `GET /api/config/issues` | `config` |  | `registered` | — | `true` |
| Web routes | `GET /api/config/raw` | `config` |  | `registered` | — | `true` |
| Web routes | `GET /api/config/schema` | `config` |  | `registered` | — | `true` |
| Web routes | `GET /api/credentials/pool` | `credentials` |  | `registered` | — | `true` |
| Web routes | `GET /auth/callback` | `auth` |  | `registered` | JR-STUB-H035 / JR-006 | `true` |
| Web routes | `GET /auth/login` | `auth` |  | `registered` | — | `true` |
| Web routes | `GET /auth/native/authorize` | `auth` |  | `registered` | — | `true` |
| Web routes | `POST /api/auth/ws-ticket` | `auth` | yes | `registered` | — | `true` |
| Web routes | `POST /api/credentials/pool` | `credentials` |  | `honest_error` | JR-STUB-H040 / JR-010 | `true` |
| Web routes | `POST /auth/logout` | `auth` |  | `registered` | — | `true` |
| Web routes | `POST /auth/native/refresh` | `auth` |  | `registered` | — | `true` |
| Web routes | `POST /auth/native/token` | `auth` |  | `registered` | — | `true` |
| Web routes | `POST /auth/password-login` | `auth` | yes | `registered` | — | `true` |
| Web routes | `PUT /api/config` | `config` |  | `registered` | JR-STUB-H062 / JR-009 | `true` |
| Web routes | `PUT /api/config/raw` | `config` |  | `honest_error` | — | `true` |

## Observability (24)

| Surface | Operation | Feature | iOS | Repo Status | Stub / Packet | Verified |
| --- | --- | --- | :---: | --- | --- | :---: |
| METHODS | `usage.bars` | `usage` |  | `handled` | JR-STUB-M040 / JR-054 | `true` |
| Web routes | `DELETE /api/ops/hooks` | `ops` |  | `registered` | — | `true` |
| Web routes | `GET /api/analytics/models` | `analytics` |  | `registered` | — | `true` |
| Web routes | `GET /api/analytics/usage` | `analytics` |  | `registered` | — | `true` |
| Web routes | `GET /api/health` | `health` |  | `registered` | — | `true` |
| Web routes | `GET /api/health/idle` | `health` |  | `registered` | — | `true` |
| Web routes | `GET /api/ops/backup/chunk` | `ops` |  | `registered` | — | `true` |
| Web routes | `GET /api/ops/backup/download` | `ops` |  | `registered` | — | `true` |
| Web routes | `GET /api/ops/checkpoints` | `ops` |  | `registered` | — | `true` |
| Web routes | `GET /api/ops/hooks` | `ops` |  | `registered` | — | `true` |
| Web routes | `POST /api/health/retirement` | `health` |  | `registered` | — | `true` |
| Web routes | `POST /api/ops/backup` | `ops` |  | `registered` | — | `true` |
| Web routes | `POST /api/ops/checkpoints/prune` | `ops` |  | `registered` | — | `true` |
| Web routes | `POST /api/ops/config-migrate` | `ops` |  | `registered` | — | `true` |
| Web routes | `POST /api/ops/debug-share` | `ops` |  | `registered` | — | `true` |
| Web routes | `POST /api/ops/doctor` | `ops` |  | `registered` | — | `true` |
| Web routes | `POST /api/ops/dump` | `ops` |  | `registered` | — | `true` |
| Web routes | `POST /api/ops/hooks` | `ops` |  | `registered` | — | `true` |
| Web routes | `POST /api/ops/import` | `ops` |  | `registered` | — | `true` |
| Web routes | `POST /api/ops/import-upload` | `ops` |  | `registered` | — | `true` |
| Web routes | `POST /api/ops/prompt-size` | `ops` |  | `registered` | — | `true` |
| Web routes | `POST /api/ops/security-audit` | `ops` |  | `registered` | — | `true` |
| Web routes | `POST /api/ops/transfer/chunk` | `ops` |  | `registered` | — | `true` |
| Web routes | `POST /api/ops/transfer/restore` | `ops` |  | `registered` | — | `true` |
