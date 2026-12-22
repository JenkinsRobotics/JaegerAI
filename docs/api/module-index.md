# JaegerAI 803-API Complete Surface Index

Generated against `0.0.9-dev` commit `a1a2cbc7b` from [`registry.json`](registry.json).

> **Honesty rule:** `repo_status` is static source matching only. `verified` stays `false` until an operation passes a real runtime behavior test against Jaeger Gateway.

## Intelligence (18)

| Surface | Operation | Feature | iOS | Repo Status | Stub / Packet | Verified |
| --- | --- | --- | :---: | --- | --- | :---: |
| Web routes | `DELETE /api/local-models/models/{model_id}` | `local-models` |  | `honest_error` | — | `false` |
| Web routes | `GET /api/local-models/catalog` | `local-models` |  | `registered` | — | `false` |
| Web routes | `GET /api/local-models/hardware` | `local-models` |  | `registered` | — | `false` |
| Web routes | `GET /api/local-models/jobs` | `local-models` |  | `registered` | — | `false` |
| Web routes | `GET /api/local-models/jobs/{job_id}` | `local-models` |  | `registered` | — | `false` |
| Web routes | `GET /api/local-models/search` | `local-models` |  | `registered` | — | `false` |
| Web routes | `GET /api/local-models/search/files` | `local-models` |  | `registered` | — | `false` |
| Web routes | `GET /api/local-models/status` | `local-models` |  | `registered` | — | `false` |
| Web routes | `POST /api/local-models/activate` | `local-models` |  | `registered` | — | `false` |
| Web routes | `POST /api/local-models/download` | `local-models` |  | `registered` | — | `false` |
| Web routes | `POST /api/local-models/download-browsed` | `local-models` |  | `registered` | — | `false` |
| Web routes | `POST /api/local-models/download/pause` | `local-models` |  | `registered` | — | `false` |
| Web routes | `POST /api/local-models/download/resume` | `local-models` |  | `registered` | — | `false` |
| Web routes | `POST /api/local-models/eject` | `local-models` |  | `registered` | — | `false` |
| Web routes | `POST /api/local-models/quickstart` | `local-models` |  | `registered` | — | `false` |
| Web routes | `POST /api/local-models/runtime/install` | `local-models` |  | `registered` | — | `false` |
| Web routes | `POST /api/local-models/server` | `local-models` |  | `registered` | — | `false` |
| Web routes | `POST /api/local-models/sideload` | `local-models` |  | `registered` | — | `false` |

## Perception (12)

| Surface | Operation | Feature | iOS | Repo Status | Stub / Packet | Verified |
| --- | --- | --- | :---: | --- | --- | :---: |
| Web routes | `GET /api/audio/elevenlabs/voices` | `audio` |  | `honest_error` | — | `false` |
| Web routes | `GET /api/audio/voice-config` | `audio` |  | `registered` | — | `false` |
| Web routes | `GET /api/audio/voice-live/gemini/models` | `audio` |  | `honest_error` | — | `false` |
| Web routes | `GET /api/audio/voice-live/status` | `audio` |  | `registered` | — | `false` |
| Web routes | `POST /api/audio/speak` | `audio` |  | `registered` | — | `false` |
| Web routes | `POST /api/audio/stt-lease` | `audio` |  | `registered` | — | `false` |
| Web routes | `POST /api/audio/transcribe` | `audio` |  | `registered` | — | `false` |
| Web routes | `POST /api/audio/tts-lease` | `audio` |  | `registered` | — | `false` |
| Web routes | `POST /api/audio/voice-live/release` | `audio` |  | `honest_error` | — | `false` |
| Web routes | `POST /api/audio/voice-live/session` | `audio` |  | `honest_error` | — | `false` |
| Web routes | `WS /api/audio/speak-stream` | `audio` |  | `registered` | — | `false` |
| Web routes | `WS /api/audio/transcribe-stream` | `audio` |  | `registered` | — | `false` |

## Memory (65)

| Surface | Operation | Feature | iOS | Repo Status | Stub / Packet | Verified |
| --- | --- | --- | :---: | --- | --- | :---: |
| EVENTS | `session.control.update` | `session` |  | `absent` | — | `false` |
| EVENTS | `session.info` | `session` |  | `absent` | — | `false` |
| EVENTS | `session.reclaimed` | `session` |  | `absent` | — | `false` |
| EVENTS | `session.resume_progress` | `session` |  | `absent` | — | `false` |
| EVENTS | `session.title` | `session` |  | `referenced_in_source` | — | `false` |
| EVENTS | `session.usage` | `session` | yes | `referenced_in_source` | — | `false` |
| EVENTS | `sessions.changed` | `sessions` |  | `absent` | — | `false` |
| METHODS | `session.activate` | `session` | yes | `handled` | — | `false` |
| METHODS | `session.active_list` | `session` | yes | `handled` | — | `false` |
| METHODS | `session.archive` | `session` |  | `handled` | — | `false` |
| METHODS | `session.branch` | `session` | yes | `handled` | — | `false` |
| METHODS | `session.branch_stored` | `session` | yes | `handled` | — | `false` |
| METHODS | `session.branch_whole` | `session` | yes | `handled` | — | `false` |
| METHODS | `session.close` | `session` | yes | `handled` | — | `false` |
| METHODS | `session.compress` | `session` | yes | `handled` | — | `false` |
| METHODS | `session.context_breakdown` | `session` | yes | `handled` | — | `false` |
| METHODS | `session.control` | `session` | yes | `handled` | — | `false` |
| METHODS | `session.control.read` | `session` | yes | `handled` | — | `false` |
| METHODS | `session.create` | `session` | yes | `handled` | — | `false` |
| METHODS | `session.cwd.set` | `session` | yes | `handled` | — | `false` |
| METHODS | `session.delete` | `session` |  | `handled` | JR-STUB-M031 / JR-051 | `false` |
| METHODS | `session.events.since` | `session` | yes | `handled` | — | `false` |
| METHODS | `session.events.stats` | `session` | yes | `handled` | — | `false` |
| METHODS | `session.foreign.import` | `session` | yes | `handled` | — | `false` |
| METHODS | `session.foreign.list` | `session` | yes | `handled` | — | `false` |
| METHODS | `session.foreign.preview` | `session` | yes | `handled` | — | `false` |
| METHODS | `session.history` | `session` | yes | `handled` | — | `false` |
| METHODS | `session.interrupt` | `session` | yes | `handled` | — | `false` |
| METHODS | `session.list` | `session` | yes | `handled` | — | `false` |
| METHODS | `session.most_recent` | `session` | yes | `handled` | — | `false` |
| METHODS | `session.redirect` | `session` |  | `absent` | JR-STUB-M032 / JR-051 | `false` |
| METHODS | `session.resume` | `session` | yes | `handled` | — | `false` |
| METHODS | `session.save` | `session` | yes | `handled` | — | `false` |
| METHODS | `session.set_hidden` | `session` | yes | `handled` | — | `false` |
| METHODS | `session.status` | `session` | yes | `handled` | — | `false` |
| METHODS | `session.steer` | `session` |  | `absent` | JR-STUB-M033 / JR-051 | `false` |
| METHODS | `session.title` | `session` |  | `handled` | — | `false` |
| METHODS | `session.undo` | `session` | yes | `handled` | — | `false` |
| METHODS | `session.usage` | `session` | yes | `handled` | — | `false` |
| METHODS | `session.workspace.move` | `session` | yes | `handled` | — | `false` |
| Web routes | `DELETE /api/sessions/empty` | `sessions` |  | `registered` | — | `false` |
| Web routes | `DELETE /api/sessions/{session_id}` | `sessions` |  | `registered` | — | `false` |
| Web routes | `GET /api/memory` | `memory` |  | `registered` | — | `false` |
| Web routes | `GET /api/memory/providers/{name}/config` | `memory` |  | `registered` | — | `false` |
| Web routes | `GET /api/sessions` | `sessions` | yes | `registered` | — | `false` |
| Web routes | `GET /api/sessions/empty/count` | `sessions` |  | `registered` | — | `false` |
| Web routes | `GET /api/sessions/search` | `sessions` |  | `registered` | — | `false` |
| Web routes | `GET /api/sessions/stats` | `sessions` |  | `registered` | — | `false` |
| Web routes | `GET /api/sessions/{session_id}` | `sessions` |  | `registered` | — | `false` |
| Web routes | `GET /api/sessions/{session_id}/export` | `sessions` |  | `registered` | — | `false` |
| Web routes | `GET /api/sessions/{session_id}/latest-descendant` | `sessions` |  | `registered` | — | `false` |
| Web routes | `GET /api/sessions/{session_id}/messages` | `sessions` | yes | `registered` | — | `false` |
| Web routes | `GET /api/sessions/{session_id}/messages/around` | `sessions` |  | `registered` | — | `false` |
| Web routes | `GET /api/sessions/{session_id}/messages/{message_id}` | `sessions` |  | `registered` | — | `false` |
| Web routes | `GET /api/sessions/{session_id}/mutation-snapshot` | `sessions` | yes | `registered` | — | `false` |
| Web routes | `GET /api/sessions/{session_id}/timeline` | `sessions` |  | `registered` | — | `false` |
| Web routes | `PATCH /api/sessions/{session_id}` | `sessions` |  | `registered` | — | `false` |
| Web routes | `POST /api/memory/providers/{name}/setup` | `memory` |  | `registered` | — | `false` |
| Web routes | `POST /api/memory/reset` | `memory` |  | `registered` | — | `false` |
| Web routes | `POST /api/sessions/bulk-delete` | `sessions` |  | `registered` | — | `false` |
| Web routes | `POST /api/sessions/import` | `sessions` |  | `registered` | — | `false` |
| Web routes | `POST /api/sessions/owner-backfill` | `sessions` |  | `registered` | — | `false` |
| Web routes | `POST /api/sessions/prune` | `sessions` |  | `registered` | — | `false` |
| Web routes | `PUT /api/memory/provider` | `memory` |  | `method_mismatch` | JR-STUB-H064 / JR-045 | `false` |
| Web routes | `PUT /api/memory/providers/{name}/config` | `memory` |  | `registered` | — | `false` |

## Learning (8)

| Surface | Operation | Feature | iOS | Repo Status | Stub / Packet | Verified |
| --- | --- | --- | :---: | --- | --- | :---: |
| METHODS | `learning.delete` | `learning` |  | `absent` | JR-STUB-M012 / JR-041 | `false` |
| METHODS | `learning.detail` | `learning` |  | `absent` | JR-STUB-M013 / JR-041 | `false` |
| METHODS | `learning.edit` | `learning` |  | `absent` | JR-STUB-M014 / JR-041 | `false` |
| METHODS | `learning.frames` | `learning` | yes | `handled` | — | `false` |
| Web routes | `DELETE /api/learning/node` | `learning` |  | `registered` | — | `false` |
| Web routes | `GET /api/learning/graph` | `learning` |  | `registered` | — | `false` |
| Web routes | `GET /api/learning/node` | `learning` |  | `registered` | — | `false` |
| Web routes | `PUT /api/learning/node` | `learning` |  | `registered` | — | `false` |

## Communication (43)

| Surface | Operation | Feature | iOS | Repo Status | Stub / Packet | Verified |
| --- | --- | --- | :---: | --- | --- | :---: |
| EVENTS | `groups.changed` | `groups` |  | `absent` | — | `false` |
| METHODS | `groups.approve` | `groups` | yes | `handled` | — | `false` |
| METHODS | `groups.attachment.download` | `groups` | yes | `handled` | — | `false` |
| METHODS | `groups.attachment.upload` | `groups` | yes | `handled` | — | `false` |
| METHODS | `groups.capabilities` | `groups` | yes | `handled` | — | `false` |
| METHODS | `groups.context` | `groups` |  | `absent` | JR-STUB-M006 / JR-016 | `false` |
| METHODS | `groups.continue` | `groups` | yes | `handled` | — | `false` |
| METHODS | `groups.create` | `groups` | yes | `handled` | — | `false` |
| METHODS | `groups.demote` | `groups` |  | `absent` | JR-STUB-M007 / JR-016 | `false` |
| METHODS | `groups.disband` | `groups` | yes | `handled` | — | `false` |
| METHODS | `groups.discard` | `groups` | yes | `handled` | — | `false` |
| METHODS | `groups.list` | `groups` | yes | `handled` | — | `false` |
| METHODS | `groups.list_all` | `groups` | yes | `handled` | — | `false` |
| METHODS | `groups.log` | `groups` |  | `absent` | JR-STUB-M008 / JR-016 | `false` |
| METHODS | `groups.members.update` | `groups` | yes | `handled` | — | `false` |
| METHODS | `groups.peer.invite` | `groups` | yes | `handled` | — | `false` |
| METHODS | `groups.peer.register` | `groups` | yes | `handled` | — | `false` |
| METHODS | `groups.peer.revoke` | `groups` | yes | `handled` | — | `false` |
| METHODS | `groups.promote` | `groups` | yes | `handled` | — | `false` |
| METHODS | `groups.rename` | `groups` |  | `absent` | JR-STUB-M009 / JR-017 | `false` |
| METHODS | `groups.replica_state` | `groups` |  | `absent` | JR-STUB-M010 / JR-017 | `false` |
| METHODS | `groups.replicate` | `groups` |  | `absent` | JR-STUB-M011 / JR-017 | `false` |
| METHODS | `groups.retry` | `groups` | yes | `handled` | — | `false` |
| METHODS | `groups.send` | `groups` | yes | `handled` | — | `false` |
| METHODS | `groups.state` | `groups` | yes | `handled` | — | `false` |
| METHODS | `groups.stop` | `groups` | yes | `handled` | — | `false` |
| Web routes | `DELETE /api/messaging/relay/{platform}/accounts/{platform_user_id}` | `messaging` |  | `registered` | — | `false` |
| Web routes | `DELETE /api/messaging/telegram/onboarding/{pairing_id}` | `messaging` |  | `method_mismatch` | JR-STUB-H004 / JR-046 | `false` |
| Web routes | `DELETE /api/messaging/whatsapp/onboarding/{pairing_id}` | `messaging` |  | `method_mismatch` | JR-STUB-H005 / JR-046 | `false` |
| Web routes | `GET /api/messaging/platforms` | `messaging` |  | `registered` | — | `false` |
| Web routes | `GET /api/messaging/platforms/signature` | `messaging` |  | `registered` | — | `false` |
| Web routes | `GET /api/messaging/relay` | `messaging` |  | `registered` | — | `false` |
| Web routes | `GET /api/messaging/relay/link/{code}` | `messaging` |  | `method_mismatch` | JR-STUB-H017 / JR-046 | `false` |
| Web routes | `GET /api/messaging/telegram/onboarding/{pairing_id}` | `messaging` |  | `registered` | — | `false` |
| Web routes | `GET /api/messaging/whatsapp/onboarding/{pairing_id}` | `messaging` |  | `registered` | — | `false` |
| Web routes | `POST /api/messaging/catalog/{name}/install` | `messaging` |  | `registered` | — | `false` |
| Web routes | `POST /api/messaging/platforms/{platform_id}/test` | `messaging` |  | `registered` | — | `false` |
| Web routes | `POST /api/messaging/relay/{platform}/link` | `messaging` |  | `registered` | — | `false` |
| Web routes | `POST /api/messaging/telegram/onboarding/start` | `messaging` |  | `registered` | — | `false` |
| Web routes | `POST /api/messaging/telegram/onboarding/{pairing_id}/apply` | `messaging` |  | `registered` | — | `false` |
| Web routes | `POST /api/messaging/whatsapp/onboarding/start` | `messaging` |  | `registered` | — | `false` |
| Web routes | `POST /api/messaging/whatsapp/onboarding/{pairing_id}/apply` | `messaging` |  | `registered` | — | `false` |
| Web routes | `PUT /api/messaging/platforms/{platform_id}` | `messaging` |  | `registered` | — | `false` |

## Personality (46)

| Surface | Operation | Feature | iOS | Repo Status | Stub / Packet | Verified |
| --- | --- | --- | :---: | --- | --- | :---: |
| EVENTS | `pet.changed` | `pet` |  | `absent` | — | `false` |
| EVENTS | `pet.generate.progress` | `pet` |  | `absent` | — | `false` |
| EVENTS | `pet.hatch.progress` | `pet` |  | `absent` | — | `false` |
| METHODS | `agents.list` | `agents` |  | `absent` | JR-STUB-M001 / JR-001 | `false` |
| METHODS | `pet.cancel` | `pet` | yes | `unsupported` | — | `false` |
| METHODS | `pet.cells` | `pet` | yes | `unsupported` | — | `false` |
| METHODS | `pet.disable` | `pet` | yes | `unsupported` | — | `false` |
| METHODS | `pet.export` | `pet` | yes | `unsupported` | — | `false` |
| METHODS | `pet.gallery` | `pet` | yes | `unsupported` | — | `false` |
| METHODS | `pet.generate` | `pet` | yes | `unsupported` | — | `false` |
| METHODS | `pet.generate.status` | `pet` | yes | `unsupported` | — | `false` |
| METHODS | `pet.hatch` | `pet` | yes | `unsupported` | — | `false` |
| METHODS | `pet.info` | `pet` | yes | `unsupported` | — | `false` |
| METHODS | `pet.info.meta` | `pet` | yes | `unsupported` | — | `false` |
| METHODS | `pet.remove` | `pet` | yes | `unsupported` | — | `false` |
| METHODS | `pet.rename` | `pet` | yes | `unsupported` | — | `false` |
| METHODS | `pet.scale` | `pet` | yes | `unsupported` | — | `false` |
| METHODS | `pet.select` | `pet` | yes | `unsupported` | — | `false` |
| METHODS | `pet.thumb` | `pet` | yes | `unsupported` | — | `false` |
| METHODS | `profiles.configure` | `profiles` | yes | `handled` | — | `false` |
| METHODS | `profiles.create` | `profiles` | yes | `handled` | — | `false` |
| METHODS | `profiles.describe` | `profiles` | yes | `handled` | — | `false` |
| METHODS | `profiles.get_asset` | `profiles` | yes | `handled` | — | `false` |
| METHODS | `profiles.list` | `profiles` | yes | `handled` | — | `false` |
| METHODS | `profiles.set_asset` | `profiles` | yes | `handled` | — | `false` |
| Web routes | `DELETE /api/profiles/{name}` | `profiles` |  | `registered` | — | `false` |
| Web routes | `GET /api/profiles` | `profiles` | yes | `registered` | — | `false` |
| Web routes | `GET /api/profiles/active` | `profiles` | yes | `registered` | — | `false` |
| Web routes | `GET /api/profiles/projects/tree` | `profiles` | yes | `registered` | — | `false` |
| Web routes | `GET /api/profiles/sessions` | `profiles` |  | `registered` | — | `false` |
| Web routes | `GET /api/profiles/sessions/sidebar` | `profiles` |  | `registered` | — | `false` |
| Web routes | `GET /api/profiles/{name}/desktop-overlay` | `profiles` |  | `registered` | — | `false` |
| Web routes | `GET /api/profiles/{name}/setup-command` | `profiles` |  | `registered` | — | `false` |
| Web routes | `GET /api/profiles/{name}/soul` | `profiles` |  | `registered` | — | `false` |
| Web routes | `PATCH /api/profiles/{name}` | `profiles` |  | `registered` | — | `false` |
| Web routes | `POST /api/profiles` | `profiles` |  | `registered` | — | `false` |
| Web routes | `POST /api/profiles/active` | `profiles` |  | `registered` | — | `false` |
| Web routes | `POST /api/profiles/import` | `profiles` |  | `registered` | — | `false` |
| Web routes | `POST /api/profiles/sessions/pull-requests` | `profiles` |  | `registered` | — | `false` |
| Web routes | `POST /api/profiles/{name}/describe-auto` | `profiles` |  | `registered` | — | `false` |
| Web routes | `POST /api/profiles/{name}/export` | `profiles` |  | `registered` | — | `false` |
| Web routes | `POST /api/profiles/{name}/export/download` | `profiles` |  | `registered` | — | `false` |
| Web routes | `POST /api/profiles/{name}/open-terminal` | `profiles` |  | `registered` | — | `false` |
| Web routes | `PUT /api/profiles/{name}/description` | `profiles` |  | `registered` | — | `false` |
| Web routes | `PUT /api/profiles/{name}/model` | `profiles` |  | `registered` | — | `false` |
| Web routes | `PUT /api/profiles/{name}/soul` | `profiles` |  | `registered` | — | `false` |

## Decision-making (53)

| Surface | Operation | Feature | iOS | Repo Status | Stub / Packet | Verified |
| --- | --- | --- | :---: | --- | --- | :---: |
| EVENTS | `approval.cancelled` | `approval` |  | `absent` | — | `false` |
| METHODS | `approval.pending` | `approval` | yes | `handled` | — | `false` |
| METHODS | `approval.received` | `approval` | yes | `handled` | — | `false` |
| METHODS | `approval.respond` | `approval` | yes | `handled` | — | `false` |
| SERVER_REQUESTS | `approval` | `approvals` |  | `referenced_in_source` | — | `false` |
| Web routes | `DELETE /api/plugins/kanban/attachments/{attachment_id}` | `kanban` |  | `unregistered` | JR-STUB-H006 / JR-019 | `false` |
| Web routes | `DELETE /api/plugins/kanban/boards/{slug}` | `kanban` |  | `unregistered` | JR-STUB-H007 / JR-020 | `false` |
| Web routes | `DELETE /api/plugins/kanban/links` | `kanban` |  | `unregistered` | JR-STUB-H008 / JR-028 | `false` |
| Web routes | `DELETE /api/plugins/kanban/tasks/{task_id}` | `kanban` |  | `unregistered` | JR-STUB-H009 / JR-035 | `false` |
| Web routes | `DELETE /api/plugins/kanban/tasks/{task_id}/home-subscribe/{platform}` | `kanban` |  | `unregistered` | JR-STUB-H010 / JR-035 | `false` |
| Web routes | `GET /api/plugins/kanban/assignees` | `kanban` |  | `unregistered` | JR-STUB-H018 / JR-018 | `false` |
| Web routes | `GET /api/plugins/kanban/attachments/{attachment_id}` | `kanban` |  | `unregistered` | JR-STUB-H019 / JR-019 | `false` |
| Web routes | `GET /api/plugins/kanban/board` | `kanban` |  | `unregistered` | — | `false` |
| Web routes | `GET /api/plugins/kanban/boards` | `kanban` | yes | `registered` | — | `false` |
| Web routes | `GET /api/plugins/kanban/config` | `kanban` |  | `unregistered` | JR-STUB-H020 / JR-022 | `false` |
| Web routes | `GET /api/plugins/kanban/diagnostics` | `kanban` |  | `unregistered` | JR-STUB-H021 / JR-023 | `false` |
| Web routes | `GET /api/plugins/kanban/home-channels` | `kanban` |  | `unregistered` | JR-STUB-H022 / JR-027 | `false` |
| Web routes | `GET /api/plugins/kanban/model-options` | `kanban` |  | `unregistered` | JR-STUB-H023 / JR-029 | `false` |
| Web routes | `GET /api/plugins/kanban/orchestration` | `kanban` |  | `unregistered` | JR-STUB-H024 / JR-030 | `false` |
| Web routes | `GET /api/plugins/kanban/profiles` | `kanban` |  | `unregistered` | JR-STUB-H025 / JR-031 | `false` |
| Web routes | `GET /api/plugins/kanban/projects` | `kanban` |  | `unregistered` | JR-STUB-H026 / JR-032 | `false` |
| Web routes | `GET /api/plugins/kanban/runs/{run_id}` | `kanban` |  | `unregistered` | JR-STUB-H027 / JR-033 | `false` |
| Web routes | `GET /api/plugins/kanban/runs/{run_id}/inspect` | `kanban` |  | `unregistered` | JR-STUB-H028 / JR-033 | `false` |
| Web routes | `GET /api/plugins/kanban/stats` | `kanban` |  | `unregistered` | JR-STUB-H029 / JR-034 | `false` |
| Web routes | `GET /api/plugins/kanban/tasks/{task_id}` | `kanban` |  | `unregistered` | — | `false` |
| Web routes | `GET /api/plugins/kanban/tasks/{task_id}/attachments` | `kanban` |  | `unregistered` | JR-STUB-H030 / JR-035 | `false` |
| Web routes | `GET /api/plugins/kanban/tasks/{task_id}/log` | `kanban` |  | `unregistered` | JR-STUB-H031 / JR-036 | `false` |
| Web routes | `GET /api/plugins/kanban/workers/active` | `kanban` |  | `unregistered` | JR-STUB-H032 / JR-039 | `false` |
| Web routes | `GET /api/plugins/kanban/workflow` | `kanban` |  | `unregistered` | JR-STUB-H033 / JR-040 | `false` |
| Web routes | `PATCH /api/plugins/kanban/boards/{slug}` | `kanban` |  | `unregistered` | JR-STUB-H038 / JR-020 | `false` |
| Web routes | `PATCH /api/plugins/kanban/profiles/{profile_name}` | `kanban` |  | `unregistered` | JR-STUB-H039 / JR-031 | `false` |
| Web routes | `PATCH /api/plugins/kanban/tasks/{task_id}` | `kanban` |  | `unregistered` | — | `false` |
| Web routes | `POST /api/plugins/kanban/boards` | `kanban` |  | `method_mismatch` | JR-STUB-H044 / JR-020 | `false` |
| Web routes | `POST /api/plugins/kanban/boards/import` | `kanban` |  | `unregistered` | JR-STUB-H045 / JR-021 | `false` |
| Web routes | `POST /api/plugins/kanban/boards/{slug}/export` | `kanban` |  | `unregistered` | JR-STUB-H046 / JR-021 | `false` |
| Web routes | `POST /api/plugins/kanban/boards/{slug}/switch` | `kanban` |  | `unregistered` | JR-STUB-H047 / JR-021 | `false` |
| Web routes | `POST /api/plugins/kanban/dispatch` | `kanban` |  | `unregistered` | JR-STUB-H048 / JR-024 | `false` |
| Web routes | `POST /api/plugins/kanban/estimate` | `kanban` |  | `unregistered` | JR-STUB-H049 / JR-025 | `false` |
| Web routes | `POST /api/plugins/kanban/links` | `kanban` |  | `unregistered` | JR-STUB-H050 / JR-028 | `false` |
| Web routes | `POST /api/plugins/kanban/profiles/{profile_name}/describe-auto` | `kanban` |  | `unregistered` | JR-STUB-H051 / JR-031 | `false` |
| Web routes | `POST /api/plugins/kanban/runs/{run_id}/terminate` | `kanban` |  | `unregistered` | JR-STUB-H052 / JR-033 | `false` |
| Web routes | `POST /api/plugins/kanban/tasks` | `kanban` |  | `unregistered` | — | `false` |
| Web routes | `POST /api/plugins/kanban/tasks/bulk` | `kanban` |  | `unregistered` | JR-STUB-H053 / JR-036 | `false` |
| Web routes | `POST /api/plugins/kanban/tasks/{task_id}/attachments` | `kanban` |  | `unregistered` | JR-STUB-H054 / JR-036 | `false` |
| Web routes | `POST /api/plugins/kanban/tasks/{task_id}/comments` | `kanban` |  | `unregistered` | — | `false` |
| Web routes | `POST /api/plugins/kanban/tasks/{task_id}/decompose` | `kanban` |  | `unregistered` | JR-STUB-H055 / JR-037 | `false` |
| Web routes | `POST /api/plugins/kanban/tasks/{task_id}/estimate` | `kanban` |  | `unregistered` | JR-STUB-H056 / JR-037 | `false` |
| Web routes | `POST /api/plugins/kanban/tasks/{task_id}/home-subscribe/{platform}` | `kanban` |  | `unregistered` | JR-STUB-H057 / JR-037 | `false` |
| Web routes | `POST /api/plugins/kanban/tasks/{task_id}/reassign` | `kanban` |  | `unregistered` | JR-STUB-H058 / JR-038 | `false` |
| Web routes | `POST /api/plugins/kanban/tasks/{task_id}/reclaim` | `kanban` |  | `unregistered` | JR-STUB-H059 / JR-038 | `false` |
| Web routes | `POST /api/plugins/kanban/tasks/{task_id}/specify` | `kanban` |  | `unregistered` | JR-STUB-H060 / JR-038 | `false` |
| Web routes | `PUT /api/plugins/kanban/orchestration` | `kanban` |  | `unregistered` | JR-STUB-H065 / JR-030 | `false` |
| Web routes | `WS /api/plugins/kanban/events` | `kanban` |  | `unregistered` | JR-STUB-H066 / JR-026 | `false` |

## Skills & Tools (62)

| Surface | Operation | Feature | iOS | Repo Status | Stub / Packet | Verified |
| --- | --- | --- | :---: | --- | --- | :---: |
| EVENTS | `skills.changed` | `skills` |  | `absent` | — | `false` |
| METHODS | `mcp.catalog` | `mcp` | yes | `handled` | — | `false` |
| METHODS | `mcp.servers.add` | `mcp` |  | `absent` | JR-STUB-M015 / JR-042 | `false` |
| METHODS | `mcp.servers.list` | `mcp` | yes | `handled` | — | `false` |
| METHODS | `mcp.servers.oauth.callback` | `mcp` |  | `absent` | JR-STUB-M016 / JR-042 | `false` |
| METHODS | `mcp.servers.oauth.cancel` | `mcp` |  | `absent` | JR-STUB-M017 / JR-042 | `false` |
| METHODS | `mcp.servers.oauth.poll` | `mcp` |  | `absent` | JR-STUB-M018 / JR-043 | `false` |
| METHODS | `mcp.servers.oauth.start` | `mcp` |  | `absent` | JR-STUB-M019 / JR-043 | `false` |
| METHODS | `mcp.servers.remove` | `mcp` |  | `absent` | JR-STUB-M020 / JR-043 | `false` |
| METHODS | `mcp.servers.set_api_key` | `mcp` |  | `absent` | JR-STUB-M021 / JR-044 | `false` |
| METHODS | `mcp.servers.status` | `mcp` |  | `absent` | JR-STUB-M022 / JR-044 | `false` |
| METHODS | `mcp.servers.test` | `mcp` |  | `absent` | JR-STUB-M023 / JR-044 | `false` |
| METHODS | `plugins.catalog.lookup` | `plugins` | yes | `handled` | — | `false` |
| METHODS | `plugins.list` | `plugins` |  | `absent` | JR-STUB-M024 / JR-047 | `false` |
| METHODS | `plugins.manage` | `plugins` | yes | `handled` | — | `false` |
| METHODS | `skills.manage` | `skills` | yes | `handled` | — | `false` |
| METHODS | `skills.reload` | `skills` | yes | `handled` | — | `false` |
| METHODS | `tools.configure` | `tools` | yes | `handled` | — | `false` |
| METHODS | `tools.list` | `tools` |  | `absent` | JR-STUB-M038 / JR-004 | `false` |
| METHODS | `tools.show` | `tools` | yes | `handled` | — | `false` |
| METHODS | `toolsets.list` | `toolsets` |  | `absent` | JR-STUB-M039 / JR-005 | `false` |
| SERVER_REQUESTS | `plugin.request` | `plugins` |  | `absent` | — | `false` |
| Web routes | `DELETE /api/mcp/oauth/flows/{flow_id}` | `mcp` |  | `registered` | — | `false` |
| Web routes | `DELETE /api/mcp/servers/{name}` | `mcp` |  | `registered` | — | `false` |
| Web routes | `GET /api/mcp/catalog` | `mcp` |  | `registered` | — | `false` |
| Web routes | `GET /api/mcp/oauth/callback/{server_name:path}` | `mcp` |  | `registered` | — | `false` |
| Web routes | `GET /api/mcp/oauth/flows/{flow_id}` | `mcp` |  | `registered` | — | `false` |
| Web routes | `GET /api/mcp/servers` | `mcp` |  | `registered` | — | `false` |
| Web routes | `GET /api/skills` | `skills` | yes | `registered` | — | `false` |
| Web routes | `GET /api/skills/content` | `skills` |  | `registered` | — | `false` |
| Web routes | `GET /api/skills/hub/official` | `skills` |  | `registered` | — | `false` |
| Web routes | `GET /api/skills/hub/preview` | `skills` |  | `registered` | — | `false` |
| Web routes | `GET /api/skills/hub/scan` | `skills` |  | `registered` | — | `false` |
| Web routes | `GET /api/skills/hub/search` | `skills` |  | `registered` | — | `false` |
| Web routes | `GET /api/skills/hub/sources` | `skills` |  | `registered` | — | `false` |
| Web routes | `GET /api/skills/hub/updates` | `skills` |  | `registered` | — | `false` |
| Web routes | `GET /api/tools/computer-use/status` | `tools` |  | `registered` | — | `false` |
| Web routes | `GET /api/tools/terminal/backends` | `tools` |  | `registered` | — | `false` |
| Web routes | `GET /api/tools/toolsets` | `tools` |  | `registered` | — | `false` |
| Web routes | `GET /api/tools/toolsets/{name}/config` | `tools` |  | `registered` | — | `false` |
| Web routes | `GET /api/tools/toolsets/{name}/models` | `tools` |  | `registered` | — | `false` |
| Web routes | `POST /api/mcp/catalog/install` | `mcp` |  | `registered` | — | `false` |
| Web routes | `POST /api/mcp/servers` | `mcp` |  | `registered` | — | `false` |
| Web routes | `POST /api/mcp/servers/{name:path}/auth` | `mcp` |  | `registered` | — | `false` |
| Web routes | `POST /api/mcp/servers/{name}/test` | `mcp` |  | `registered` | — | `false` |
| Web routes | `POST /api/skills` | `skills` |  | `registered` | — | `false` |
| Web routes | `POST /api/skills/hub/install` | `skills` |  | `registered` | — | `false` |
| Web routes | `POST /api/skills/hub/uninstall` | `skills` |  | `registered` | — | `false` |
| Web routes | `POST /api/skills/hub/update` | `skills` |  | `registered` | — | `false` |
| Web routes | `POST /api/tools/computer-use/permissions/grant` | `tools` |  | `registered` | — | `false` |
| Web routes | `POST /api/tools/toolsets/{name}/post-setup` | `tools` |  | `registered` | — | `false` |
| Web routes | `PUT /api/mcp/servers` | `mcp` |  | `registered` | — | `false` |
| Web routes | `PUT /api/mcp/servers/{name}/enabled` | `mcp` |  | `registered` | — | `false` |
| Web routes | `PUT /api/mcp/servers/{name}/tools` | `mcp` |  | `registered` | — | `false` |
| Web routes | `PUT /api/skills/content` | `skills` |  | `registered` | — | `false` |
| Web routes | `PUT /api/skills/lock` | `skills` |  | `registered` | — | `false` |
| Web routes | `PUT /api/skills/toggle` | `skills` |  | `registered` | — | `false` |
| Web routes | `PUT /api/tools/terminal/backend` | `tools` |  | `registered` | — | `false` |
| Web routes | `PUT /api/tools/toolsets/{name}` | `tools` |  | `registered` | — | `false` |
| Web routes | `PUT /api/tools/toolsets/{name}/env` | `tools` |  | `registered` | — | `false` |
| Web routes | `PUT /api/tools/toolsets/{name}/model` | `tools` |  | `registered` | — | `false` |
| Web routes | `PUT /api/tools/toolsets/{name}/provider` | `tools` |  | `registered` | — | `false` |

## Automation (21)

| Surface | Operation | Feature | iOS | Repo Status | Stub / Packet | Verified |
| --- | --- | --- | :---: | --- | --- | :---: |
| EVENTS | `cron.changed` | `cron` |  | `absent` | — | `false` |
| METHODS | `cron.manage` | `cron` | yes | `handled` | — | `false` |
| METHODS | `process.kill` | `process` | yes | `unsupported` | — | `false` |
| METHODS | `process.list` | `process` | yes | `handled` | — | `false` |
| METHODS | `process.stop` | `process` |  | `absent` | JR-STUB-M025 / JR-048 | `false` |
| Web routes | `DELETE /api/cron/jobs/{job_id}` | `cron` |  | `registered` | — | `false` |
| Web routes | `GET /api/cron/blueprints` | `cron` |  | `registered` | — | `false` |
| Web routes | `GET /api/cron/delivery-targets` | `cron` |  | `registered` | — | `false` |
| Web routes | `GET /api/cron/jobs` | `cron` | yes | `registered` | — | `false` |
| Web routes | `GET /api/cron/jobs/paused/{draft_id}` | `cron` |  | `registered` | — | `false` |
| Web routes | `GET /api/cron/jobs/{job_id}` | `cron` |  | `registered` | — | `false` |
| Web routes | `GET /api/cron/jobs/{job_id}/runs` | `cron` |  | `registered` | — | `false` |
| Web routes | `POST /api/cron/blueprints/instantiate` | `cron` |  | `registered` | — | `false` |
| Web routes | `POST /api/cron/fire` | `cron` |  | `registered` | — | `false` |
| Web routes | `POST /api/cron/jobs` | `cron` |  | `registered` | — | `false` |
| Web routes | `POST /api/cron/jobs/paused/{draft_id}` | `cron` |  | `registered` | — | `false` |
| Web routes | `POST /api/cron/jobs/{job_id}/cancel` | `cron` |  | `registered` | — | `false` |
| Web routes | `POST /api/cron/jobs/{job_id}/pause` | `cron` |  | `registered` | — | `false` |
| Web routes | `POST /api/cron/jobs/{job_id}/resume` | `cron` |  | `registered` | — | `false` |
| Web routes | `POST /api/cron/jobs/{job_id}/trigger` | `cron` |  | `registered` | — | `false` |
| Web routes | `PUT /api/cron/jobs/{job_id}` | `cron` |  | `registered` | — | `false` |

## Motor control (0)

_No Hermes compatibility API doors assigned to this domain (native Jaeger hardware/motor surfaces)._

## Hardware (4)

| Surface | Operation | Feature | iOS | Repo Status | Stub / Packet | Verified |
| --- | --- | --- | :---: | --- | --- | :---: |
| SERVER_REQUESTS | `device.authorize` | `device-bridge` |  | `absent` | — | `false` |
| SERVER_REQUESTS | `device.cancel` | `device-bridge` |  | `absent` | — | `false` |
| SERVER_REQUESTS | `device.exec` | `device-bridge` |  | `absent` | — | `false` |
| SERVER_REQUESTS | `device.release` | `device-bridge` |  | `absent` | — | `false` |

## Interfaces (307)

| Surface | Operation | Feature | iOS | Repo Status | Stub / Packet | Verified |
| --- | --- | --- | :---: | --- | --- | :---: |
| EVENTS | `agent.print` | `agent` |  | `absent` | — | `false` |
| EVENTS | `agent.terminal.output` | `agent` |  | `absent` | — | `false` |
| EVENTS | `background.complete` | `background` |  | `absent` | — | `false` |
| EVENTS | `bot_relay.outbox.pending` | `bot_relay` |  | `absent` | — | `false` |
| EVENTS | `browser.progress` | `browser` |  | `absent` | — | `false` |
| EVENTS | `btw.complete` | `btw` |  | `absent` | — | `false` |
| EVENTS | `connection.request` | `connection` |  | `absent` | — | `false` |
| EVENTS | `connection.update` | `connection` |  | `absent` | — | `false` |
| EVENTS | `display.install.done` | `display` |  | `absent` | — | `false` |
| EVENTS | `display.install.log` | `display` |  | `absent` | — | `false` |
| EVENTS | `display.lease` | `display` |  | `absent` | — | `false` |
| EVENTS | `display.status` | `display` | yes | `referenced_in_source` | — | `false` |
| EVENTS | `error` | `error` |  | `referenced_in_source` | — | `false` |
| EVENTS | `free_tier.challenge` | `free_tier` |  | `absent` | — | `false` |
| EVENTS | `gateway.ready` | `gateway` |  | `referenced_in_source` | — | `false` |
| EVENTS | `message.complete` | `message` |  | `referenced_in_source` | — | `false` |
| EVENTS | `message.delta` | `message` |  | `referenced_in_source` | — | `false` |
| EVENTS | `message.interim` | `message` |  | `absent` | — | `false` |
| EVENTS | `message.reaction` | `message` |  | `absent` | — | `false` |
| EVENTS | `message.start` | `message` |  | `absent` | — | `false` |
| EVENTS | `moa.aggregating` | `moa` |  | `absent` | — | `false` |
| EVENTS | `moa.phase` | `moa` |  | `absent` | — | `false` |
| EVENTS | `moa.progress` | `moa` |  | `absent` | — | `false` |
| EVENTS | `moa.reference` | `moa` |  | `absent` | — | `false` |
| EVENTS | `model_catalog.changed` | `model_catalog` |  | `absent` | — | `false` |
| EVENTS | `notice` | `notice` |  | `referenced_in_source` | — | `false` |
| EVENTS | `notification.clear` | `notification` |  | `absent` | — | `false` |
| EVENTS | `notification.show` | `notification` |  | `absent` | — | `false` |
| EVENTS | `onboarding.ended` | `onboarding` |  | `absent` | — | `false` |
| EVENTS | `pairing.changed` | `pairing` |  | `absent` | — | `false` |
| EVENTS | `pane.reveal` | `pane` |  | `absent` | — | `false` |
| EVENTS | `platforms.changed` | `platforms` |  | `absent` | — | `false` |
| EVENTS | `plugin.card` | `plugin` |  | `absent` | — | `false` |
| EVENTS | `preview.close` | `preview` |  | `absent` | — | `false` |
| EVENTS | `preview.open` | `preview` |  | `absent` | — | `false` |
| EVENTS | `preview.restart.complete` | `preview` |  | `absent` | — | `false` |
| EVENTS | `preview.restart.progress` | `preview` |  | `absent` | — | `false` |
| EVENTS | `prompt.suggestion` | `prompt` |  | `absent` | — | `false` |
| EVENTS | `reaction` | `reaction` |  | `referenced_in_source` | — | `false` |
| EVENTS | `reasoning.available` | `reasoning` |  | `absent` | — | `false` |
| EVENTS | `reasoning.delta` | `reasoning` |  | `referenced_in_source` | — | `false` |
| EVENTS | `request.cancel` | `request` |  | `referenced_in_source` | — | `false` |
| EVENTS | `review.summary` | `review` |  | `absent` | — | `false` |
| EVENTS | `setup.ready` | `setup` |  | `absent` | — | `false` |
| EVENTS | `skin.changed` | `skin` |  | `absent` | — | `false` |
| EVENTS | `status.update` | `status` |  | `referenced_in_source` | — | `false` |
| EVENTS | `subagent.complete` | `subagent` |  | `absent` | — | `false` |
| EVENTS | `subagent.progress` | `subagent` |  | `absent` | — | `false` |
| EVENTS | `subagent.spawn_requested` | `subagent` |  | `absent` | — | `false` |
| EVENTS | `subagent.start` | `subagent` |  | `absent` | — | `false` |
| EVENTS | `subagent.thinking` | `subagent` |  | `absent` | — | `false` |
| EVENTS | `subagent.tool` | `subagent` |  | `absent` | — | `false` |
| EVENTS | `terminal.close` | `terminal` |  | `absent` | — | `false` |
| EVENTS | `thinking.delta` | `thinking` |  | `referenced_in_source` | — | `false` |
| EVENTS | `tip.show` | `tip` |  | `absent` | — | `false` |
| EVENTS | `todo.updated` | `todo` |  | `absent` | — | `false` |
| EVENTS | `tool.complete` | `tool` |  | `referenced_in_source` | — | `false` |
| EVENTS | `tool.generating` | `tool` |  | `absent` | — | `false` |
| EVENTS | `tool.output_risk` | `tool` |  | `absent` | — | `false` |
| EVENTS | `tool.progress` | `tool` |  | `absent` | — | `false` |
| EVENTS | `tool.start` | `tool` |  | `referenced_in_source` | — | `false` |
| EVENTS | `voice.interrupted` | `voice` |  | `absent` | — | `false` |
| EVENTS | `voice.partial` | `voice` |  | `absent` | — | `false` |
| EVENTS | `voice.status` | `voice` |  | `absent` | — | `false` |
| EVENTS | `voice.transcript` | `voice` |  | `absent` | — | `false` |
| EVENTS | `wake.detected` | `wake` |  | `absent` | — | `false` |
| METHODS | `bot_delivery.list` | `bot_delivery` | yes | `handled` | — | `false` |
| METHODS | `bot_relay.deliver` | `bot_relay` | yes | `unsupported` | — | `false` |
| METHODS | `bot_relay.outbox.drain` | `bot_relay` | yes | `unsupported` | — | `false` |
| METHODS | `bot_relay.reply` | `bot_relay` | yes | `unsupported` | — | `false` |
| METHODS | `bot_relay.roster.sync` | `bot_relay` | yes | `unsupported` | — | `false` |
| METHODS | `browser.manage` | `browser` | yes | `unsupported` | — | `false` |
| METHODS | `clarify.lock` | `clarify` | yes | `handled` | — | `false` |
| METHODS | `cli.exec` | `cli` | yes | `unsupported` | — | `false` |
| METHODS | `client.activity` | `client` | yes | `handled` | — | `false` |
| METHODS | `client.capabilities` | `client` | yes | `handled` | — | `false` |
| METHODS | `clipboard.paste` | `clipboard` | yes | `handled` | — | `false` |
| METHODS | `command.dispatch` | `command` | yes | `handled` | — | `false` |
| METHODS | `command.resolve` | `command` | yes | `handled` | — | `false` |
| METHODS | `commands.catalog` | `commands` | yes | `handled` | — | `false` |
| METHODS | `complete.path` | `complete` | yes | `handled` | — | `false` |
| METHODS | `complete.slash` | `complete` | yes | `handled` | — | `false` |
| METHODS | `connection.respond` | `connection` | yes | `unsupported` | — | `false` |
| METHODS | `connectors.accounts` | `connectors` | yes | `handled` | — | `false` |
| METHODS | `connectors.accounts.remove` | `connectors` | yes | `handled` | — | `false` |
| METHODS | `connectors.accounts.rename` | `connectors` | yes | `handled` | — | `false` |
| METHODS | `connectors.catalog` | `connectors` | yes | `handled` | — | `false` |
| METHODS | `connectors.connect` | `connectors` | yes | `policy_blocked` | — | `false` |
| METHODS | `connectors.list` | `connectors` | yes | `handled` | — | `false` |
| METHODS | `connectors.operation.status` | `connectors` | yes | `handled` | — | `false` |
| METHODS | `connectors.operation.wake` | `connectors` | yes | `handled` | — | `false` |
| METHODS | `connectors.policy.get` | `connectors` | yes | `handled` | — | `false` |
| METHODS | `connectors.policy.set` | `connectors` | yes | `handled` | — | `false` |
| METHODS | `connectors.tools` | `connectors` | yes | `handled` | — | `false` |
| METHODS | `delegation.pause` | `delegation` | yes | `handled` | — | `false` |
| METHODS | `delegation.status` | `delegation` | yes | `handled` | — | `false` |
| METHODS | `diagnostics.share_nous` | `diagnostics` | yes | `unsupported` | — | `false` |
| METHODS | `display.install` | `display` | yes | `unsupported` | — | `false` |
| METHODS | `display.lease.acquire` | `display` | yes | `handled` | — | `false` |
| METHODS | `display.lease.release` | `display` | yes | `handled` | — | `false` |
| METHODS | `display.observe` | `display` | yes | `unsupported` | — | `false` |
| METHODS | `display.start` | `display` | yes | `unsupported` | — | `false` |
| METHODS | `display.status` | `display` | yes | `handled` | — | `false` |
| METHODS | `display.stop` | `display` | yes | `unsupported` | — | `false` |
| METHODS | `display.switchSandboxImage` | `display` | yes | `unsupported` | — | `false` |
| METHODS | `display.thumbnail` | `display` | yes | `unsupported` | — | `false` |
| METHODS | `file.attach` | `file` | yes | `handled` | — | `false` |
| METHODS | `free_tier.ack_notice` | `free_tier` | yes | `unsupported` | — | `false` |
| METHODS | `free_tier.challenge_result` | `free_tier` | yes | `unsupported` | — | `false` |
| METHODS | `free_tier.claim_nudge` | `free_tier` | yes | `unsupported` | — | `false` |
| METHODS | `free_tier.provision` | `free_tier` | yes | `unsupported` | — | `false` |
| METHODS | `free_tier.status` | `free_tier` | yes | `unsupported` | — | `false` |
| METHODS | `gateway.capabilities` | `gateway` | yes | `handled` | — | `false` |
| METHODS | `handoff.fail` | `handoff` | yes | `unsupported` | — | `false` |
| METHODS | `handoff.request` | `handoff` | yes | `unsupported` | — | `false` |
| METHODS | `handoff.state` | `handoff` | yes | `unsupported` | — | `false` |
| METHODS | `i18n.catalog` | `i18n` | yes | `handled` | — | `false` |
| METHODS | `i18n.languages` | `i18n` | yes | `handled` | — | `false` |
| METHODS | `image.attach` | `image` | yes | `handled` | — | `false` |
| METHODS | `image.attach_bytes` | `image` | yes | `handled` | — | `false` |
| METHODS | `image.detach` | `image` | yes | `handled` | — | `false` |
| METHODS | `image.generate` | `image` | yes | `unsupported` | — | `false` |
| METHODS | `image.render` | `image` | yes | `handled` | — | `false` |
| METHODS | `input.detect_drop` | `input` | yes | `handled` | — | `false` |
| METHODS | `insights.get` | `insights` | yes | `handled` | — | `false` |
| METHODS | `llm.oneshot` | `llm` | yes | `unsupported` | — | `false` |
| METHODS | `machine.facts` | `machine` | yes | `handled` | — | `false` |
| METHODS | `media.attach` | `media` | yes | `handled` | — | `false` |
| METHODS | `media.attach_bytes` | `media` | yes | `handled` | — | `false` |
| METHODS | `message.react` | `message` | yes | `handled` | — | `false` |
| METHODS | `model.disconnect` | `model` | yes | `policy_blocked` | — | `false` |
| METHODS | `model.options` | `model` | yes | `handled` | — | `false` |
| METHODS | `model.save_key` | `model` | yes | `policy_blocked` | — | `false` |
| METHODS | `onboarding.set_run` | `onboarding` | yes | `handled` | — | `false` |
| METHODS | `onboarding.skip` | `onboarding` | yes | `handled` | — | `false` |
| METHODS | `onboarding.start` | `onboarding` | yes | `handled` | — | `false` |
| METHODS | `onboarding.state` | `onboarding` | yes | `handled` | — | `false` |
| METHODS | `paste.collapse` | `paste` | yes | `handled` | — | `false` |
| METHODS | `pdf.attach` | `pdf` | yes | `handled` | — | `false` |
| METHODS | `ping` | `ping` | yes | `handled` | — | `false` |
| METHODS | `preview.restart` | `preview` | yes | `unsupported` | — | `false` |
| METHODS | `project.facts` | `project` | yes | `handled` | — | `false` |
| METHODS | `prompt.background` | `prompt` | yes | `handled` | — | `false` |
| METHODS | `prompt.btw` | `prompt` | yes | `handled` | — | `false` |
| METHODS | `prompt.submit` | `prompt` | yes | `handled` | — | `false` |
| METHODS | `reload.env` | `reload` |  | `absent` | JR-STUB-M030 / JR-050 | `false` |
| METHODS | `reload.mcp` | `reload` | yes | `handled` | — | `false` |
| METHODS | `request.answer` | `request` | yes | `handled` | — | `false` |
| METHODS | `rollback.diff` | `rollback` | yes | `handled` | — | `false` |
| METHODS | `rollback.list` | `rollback` | yes | `handled` | — | `false` |
| METHODS | `rollback.restore` | `rollback` | yes | `handled` | — | `false` |
| METHODS | `setup.runtime_check` | `setup` | yes | `handled` | — | `false` |
| METHODS | `setup.status` | `setup` | yes | `handled` | — | `false` |
| METHODS | `shared_metrics.desktop_connections` | `shared_metrics` | yes | `unsupported` | — | `false` |
| METHODS | `shared_metrics.desktop_daily` | `shared_metrics` | yes | `unsupported` | — | `false` |
| METHODS | `shared_metrics.desktop_dislike` | `shared_metrics` | yes | `unsupported` | — | `false` |
| METHODS | `shared_metrics.desktop_feature_use` | `shared_metrics` | yes | `unsupported` | — | `false` |
| METHODS | `shared_metrics.desktop_friction` | `shared_metrics` | yes | `unsupported` | — | `false` |
| METHODS | `shared_metrics.desktop_long_frames` | `shared_metrics` | yes | `unsupported` | — | `false` |
| METHODS | `shared_metrics.desktop_onboarding` | `shared_metrics` | yes | `unsupported` | — | `false` |
| METHODS | `shared_metrics.set` | `shared_metrics` | yes | `unsupported` | — | `false` |
| METHODS | `shared_metrics.slash_command` | `shared_metrics` | yes | `unsupported` | — | `false` |
| METHODS | `shared_metrics.startup_latency` | `shared_metrics` | yes | `unsupported` | — | `false` |
| METHODS | `shared_metrics.status` | `shared_metrics` | yes | `unsupported` | — | `false` |
| METHODS | `shared_metrics.update_run` | `shared_metrics` | yes | `unsupported` | — | `false` |
| METHODS | `shell.exec` | `shell` | yes | `unsupported` | — | `false` |
| METHODS | `slash.exec` | `slash` | yes | `unsupported` | — | `false` |
| METHODS | `spawn_tree.list` | `spawn_tree` | yes | `handled` | — | `false` |
| METHODS | `spawn_tree.load` | `spawn_tree` | yes | `handled` | — | `false` |
| METHODS | `spawn_tree.save` | `spawn_tree` | yes | `handled` | — | `false` |
| METHODS | `subagent.interrupt` | `subagent` | yes | `handled` | — | `false` |
| METHODS | `subagent.list` | `subagent` | yes | `handled` | — | `false` |
| METHODS | `subagent.roster` | `subagent` | yes | `handled` | — | `false` |
| METHODS | `subagent.steer` | `subagent` | yes | `handled` | — | `false` |
| METHODS | `subagent.tail` | `subagent` | yes | `handled` | — | `false` |
| METHODS | `system.battery` | `system` | yes | `handled` | — | `false` |
| METHODS | `terminal.resize` | `terminal` | yes | `handled` | — | `false` |
| METHODS | `vault.add` | `vault` | yes | `policy_blocked` | — | `false` |
| METHODS | `vault.list` | `vault` | yes | `policy_blocked` | — | `false` |
| METHODS | `vault.lock` | `vault` | yes | `policy_blocked` | — | `false` |
| METHODS | `vault.preview.fill` | `vault` | yes | `policy_blocked` | — | `false` |
| METHODS | `vault.remove` | `vault` | yes | `policy_blocked` | — | `false` |
| METHODS | `vault.source.set` | `vault` | yes | `policy_blocked` | — | `false` |
| METHODS | `vault.sources` | `vault` | yes | `policy_blocked` | — | `false` |
| METHODS | `vault.unlock` | `vault` | yes | `policy_blocked` | — | `false` |
| METHODS | `vault.update` | `vault` | yes | `policy_blocked` | — | `false` |
| METHODS | `verification.status` | `verification` | yes | `handled` | — | `false` |
| METHODS | `voice.record` | `voice` | yes | `unsupported` | — | `false` |
| METHODS | `voice.toggle` | `voice` | yes | `unsupported` | — | `false` |
| METHODS | `voice.tts` | `voice` | yes | `unsupported` | — | `false` |
| METHODS | `wake.feed` | `wake` | yes | `unsupported` | — | `false` |
| METHODS | `wake.pause` | `wake` | yes | `unsupported` | — | `false` |
| METHODS | `wake.resume` | `wake` | yes | `unsupported` | — | `false` |
| METHODS | `wake.start` | `wake` | yes | `unsupported` | — | `false` |
| METHODS | `wake.status` | `wake` | yes | `unsupported` | — | `false` |
| METHODS | `wake.stop` | `wake` | yes | `unsupported` | — | `false` |
| SERVER_REQUESTS | `display.install.sudo` | `display` |  | `absent` | — | `false` |
| SERVER_REQUESTS | `terminal.read` | `terminal` |  | `absent` | — | `false` |
| Web routes | `DELETE /api/dashboard/agent-plugins/{name:path}` | `dashboard` |  | `method_mismatch` | JR-STUB-H001 / JR-011 | `false` |
| Web routes | `DELETE /api/env` | `env` |  | `honest_error` | — | `false` |
| Web routes | `GET /` | `root` |  | `registered` | — | `false` |
| Web routes | `GET /api/actions/{name}/status` | `actions` |  | `registered` | — | `false` |
| Web routes | `GET /api/chat/workspaces` | `chat` | yes | `registered` | — | `false` |
| Web routes | `GET /api/cloud/agents` | `cloud` |  | `honest_error` | — | `false` |
| Web routes | `GET /api/cloud/machines` | `cloud` |  | `honest_error` | — | `false` |
| Web routes | `GET /api/curator` | `curator` |  | `registered` | — | `false` |
| Web routes | `GET /api/dashboard/font` | `dashboard` |  | `registered` | — | `false` |
| Web routes | `GET /api/dashboard/plugins` | `dashboard` |  | `registered` | — | `false` |
| Web routes | `GET /api/dashboard/plugins/auto-update` | `dashboard` |  | `method_mismatch` | JR-STUB-H013 / JR-011 | `false` |
| Web routes | `GET /api/dashboard/plugins/catalog` | `dashboard` |  | `registered` | — | `false` |
| Web routes | `GET /api/dashboard/plugins/hub` | `dashboard` | yes | `registered` | — | `false` |
| Web routes | `GET /api/dashboard/plugins/rescan` | `dashboard` |  | `method_mismatch` | JR-STUB-H014 / JR-011 | `false` |
| Web routes | `GET /api/dashboard/themes` | `dashboard` |  | `registered` | — | `false` |
| Web routes | `GET /api/delegation/routing` | `delegation` |  | `registered` | — | `false` |
| Web routes | `GET /api/desktop-plugins/list` | `desktop-plugins` |  | `registered` | — | `false` |
| Web routes | `GET /api/desktop-plugins/read` | `desktop-plugins` |  | `registered` | — | `false` |
| Web routes | `GET /api/desktop-plugins/root` | `desktop-plugins` |  | `registered` | — | `false` |
| Web routes | `GET /api/egress/status` | `egress` |  | `registered` | — | `false` |
| Web routes | `GET /api/env` | `env` |  | `registered` | — | `false` |
| Web routes | `GET /api/gateway/migrate/backends/plan` | `gateway` |  | `registered` | — | `false` |
| Web routes | `GET /api/gateway/migrate/backends/status` | `gateway` |  | `registered` | — | `false` |
| Web routes | `GET /api/gateway/migrate/plan` | `gateway` |  | `registered` | — | `false` |
| Web routes | `GET /api/hermes/update/active-work` | `hermes` |  | `registered` | — | `false` |
| Web routes | `GET /api/hermes/update/check` | `hermes` |  | `registered` | — | `false` |
| Web routes | `GET /api/hermes/update/receipt` | `hermes` |  | `registered` | — | `false` |
| Web routes | `GET /api/host/identity` | `host` |  | `registered` | — | `false` |
| Web routes | `GET /api/linear/issue` | `linear` |  | `honest_error` | — | `false` |
| Web routes | `GET /api/logs` | `logs` |  | `registered` | — | `false` |
| Web routes | `GET /api/media` | `media` |  | `registered` | — | `false` |
| Web routes | `GET /api/media/proxy` | `media` |  | `registered` | — | `false` |
| Web routes | `GET /api/model/auxiliary` | `model` |  | `registered` | — | `false` |
| Web routes | `GET /api/model/info` | `model` |  | `registered` | — | `false` |
| Web routes | `GET /api/model/moa` | `model` |  | `registered` | — | `false` |
| Web routes | `GET /api/model/options` | `model` |  | `registered` | — | `false` |
| Web routes | `GET /api/model/recommended-default` | `model` |  | `registered` | — | `false` |
| Web routes | `GET /api/pairing` | `pairing` |  | `registered` | — | `false` |
| Web routes | `GET /api/portal` | `portal` |  | `honest_error` | — | `false` |
| Web routes | `GET /api/shared-metrics/consent` | `shared-metrics` |  | `registered` | — | `false` |
| Web routes | `GET /api/ssh/ownership` | `ssh` |  | `registered` | — | `false` |
| Web routes | `GET /api/status` | `status` | yes | `registered` | — | `false` |
| Web routes | `GET /api/system/stats` | `system` |  | `registered` | — | `false` |
| Web routes | `GET /api/ui-preferences` | `ui-preferences` |  | `registered` | — | `false` |
| Web routes | `GET /api/webapp-access/status` | `webapp-access` |  | `registered` | — | `false` |
| Web routes | `GET /dashboard-plugins/@{profile}/{plugin_name}/{file_path:path}` | `dashboard-plugins` |  | `unregistered` | JR-STUB-H036 / JR-006 | `false` |
| Web routes | `GET /dashboard-plugins/{plugin_name}/{file_path:path}` | `dashboard-plugins` |  | `unregistered` | JR-STUB-H037 / JR-006 | `false` |
| Web routes | `GET /login` | `login` |  | `registered` | — | `false` |
| Web routes | `GET /webapp/launch` | `webapp` |  | `registered` | — | `false` |
| Web routes | `GET /webapp/window` | `webapp` |  | `registered` | — | `false` |
| Web routes | `HEAD /api/files/stream` | `HEAD /api/files/stream` |  | `method_mismatch` | — | `false` |
| Web routes | `HEAD /api/fs/download` | `HEAD /api/fs/download` |  | `method_mismatch` | — | `false` |
| Web routes | `PATCH /api/ui-preferences` | `ui-preferences` |  | `registered` | — | `false` |
| Web routes | `POST /api/chat/file-upload` | `chat` |  | `registered` | — | `false` |
| Web routes | `POST /api/chat/image-upload` | `chat` |  | `registered` | — | `false` |
| Web routes | `POST /api/chat/media-upload` | `chat` |  | `registered` | — | `false` |
| Web routes | `POST /api/cloud/agents/{agent_id}/connect` | `cloud` |  | `honest_error` | — | `false` |
| Web routes | `POST /api/cloud/agents/{agent_id}/start` | `cloud` |  | `honest_error` | — | `false` |
| Web routes | `POST /api/cloud/agents/{agent_id}/token` | `cloud` |  | `honest_error` | — | `false` |
| Web routes | `POST /api/cloud/machines/refresh` | `cloud` |  | `honest_error` | — | `false` |
| Web routes | `POST /api/curator/run` | `curator` |  | `registered` | — | `false` |
| Web routes | `POST /api/dashboard/agent-plugins/activate` | `dashboard` |  | `registered` | — | `false` |
| Web routes | `POST /api/dashboard/agent-plugins/install` | `dashboard` |  | `registered` | — | `false` |
| Web routes | `POST /api/dashboard/agent-plugins/update-all` | `dashboard` |  | `registered` | — | `false` |
| Web routes | `POST /api/dashboard/agent-plugins/{name:path}/disable` | `dashboard` |  | `registered` | — | `false` |
| Web routes | `POST /api/dashboard/agent-plugins/{name:path}/enable` | `dashboard` |  | `registered` | — | `false` |
| Web routes | `POST /api/dashboard/agent-plugins/{name:path}/update` | `dashboard` |  | `registered` | — | `false` |
| Web routes | `POST /api/dashboard/plugins/{name:path}/visibility` | `dashboard` |  | `method_mismatch` | JR-STUB-H041 / JR-012 | `false` |
| Web routes | `POST /api/desktop-plugins/adopt` | `desktop-plugins` |  | `registered` | — | `false` |
| Web routes | `POST /api/desktop-plugins/reconcile` | `desktop-plugins` |  | `registered` | — | `false` |
| Web routes | `POST /api/env/reveal` | `env` |  | `honest_error` | — | `false` |
| Web routes | `POST /api/gateway/drain` | `gateway` |  | `registered` | — | `false` |
| Web routes | `POST /api/gateway/migrate` | `gateway` |  | `honest_error` | — | `false` |
| Web routes | `POST /api/gateway/migrate/backends/apply` | `gateway` |  | `honest_error` | — | `false` |
| Web routes | `POST /api/gateway/migrate/backends/restore` | `gateway` |  | `honest_error` | — | `false` |
| Web routes | `POST /api/gateway/restart` | `gateway` |  | `registered` | — | `false` |
| Web routes | `POST /api/gateway/start` | `gateway` |  | `registered` | — | `false` |
| Web routes | `POST /api/gateway/stop` | `gateway` |  | `registered` | — | `false` |
| Web routes | `POST /api/hermes/update` | `hermes` |  | `honest_error` | — | `false` |
| Web routes | `POST /api/hermes/update/cancel` | `hermes` |  | `honest_error` | — | `false` |
| Web routes | `POST /api/hermes/update/channel` | `hermes` |  | `registered` | — | `false` |
| Web routes | `POST /api/model/set` | `model` |  | `registered` | — | `false` |
| Web routes | `POST /api/pairing/approve` | `pairing` |  | `registered` | — | `false` |
| Web routes | `POST /api/pairing/clear-pending` | `pairing` |  | `registered` | — | `false` |
| Web routes | `POST /api/pairing/revoke` | `pairing` |  | `registered` | — | `false` |
| Web routes | `POST /api/webapp-access/restart` | `webapp-access` |  | `registered` | — | `false` |
| Web routes | `POST /api/webapp-access/start` | `webapp-access` |  | `registered` | — | `false` |
| Web routes | `POST /api/webapp-access/stop` | `webapp-access` |  | `registered` | — | `false` |
| Web routes | `POST /api/webapp/socket-ticket` | `webapp` |  | `registered` | — | `false` |
| Web routes | `POST /api/webapp/window-ticket` | `webapp` |  | `registered` | — | `false` |
| Web routes | `POST /webapp/window-session` | `webapp` |  | `registered` | — | `false` |
| Web routes | `PUT /api/curator/paused` | `curator` |  | `registered` | — | `false` |
| Web routes | `PUT /api/dashboard/font` | `dashboard` |  | `registered` | — | `false` |
| Web routes | `PUT /api/dashboard/plugin-providers` | `dashboard` |  | `method_mismatch` | JR-STUB-H063 / JR-012 | `false` |
| Web routes | `PUT /api/dashboard/plugins/auto-update` | `dashboard` |  | `registered` | — | `false` |
| Web routes | `PUT /api/dashboard/theme` | `dashboard` |  | `registered` | — | `false` |
| Web routes | `PUT /api/delegation/backend` | `delegation` |  | `registered` | — | `false` |
| Web routes | `PUT /api/delegation/backends/model_map` | `delegation` |  | `registered` | — | `false` |
| Web routes | `PUT /api/delegation/backends/profile_routes` | `delegation` |  | `registered` | — | `false` |
| Web routes | `PUT /api/env` | `env` |  | `honest_error` | — | `false` |
| Web routes | `PUT /api/model/moa` | `model` |  | `registered` | — | `false` |
| Web routes | `PUT /api/shared-metrics/consent` | `shared-metrics` |  | `registered` | — | `false` |
| Web routes | `WS /api/console` | `console` |  | `registered` | — | `false` |
| Web routes | `WS /api/display/ws` | `display` |  | `registered` | — | `false` |
| Web routes | `WS /api/events` | `events` |  | `registered` | — | `false` |
| Web routes | `WS /api/host-terminal` | `host-terminal` |  | `registered` | — | `false` |
| Web routes | `WS /api/pty` | `pty` |  | `registered` | — | `false` |
| Web routes | `WS /api/pub` | `pub` |  | `registered` | — | `false` |
| Web routes | `WS /api/ws` | `ws` | yes | `registered` | — | `false` |

## Connectivity (34)

| Surface | Operation | Feature | iOS | Repo Status | Stub / Packet | Verified |
| --- | --- | --- | :---: | --- | --- | :---: |
| Web routes | `DELETE /api/gateway-connections/{connection_id}` | `gateway-connections` |  | `registered` | — | `false` |
| Web routes | `DELETE /api/gateway-connections/{connection_id}/oauth` | `gateway-connections` |  | `method_mismatch` | JR-STUB-H002 / JR-014 | `false` |
| Web routes | `DELETE /api/gateway-connections/{connection_id}/ssh` | `gateway-connections` |  | `method_mismatch` | JR-STUB-H003 / JR-014 | `false` |
| Web routes | `DELETE /api/providers/custom-endpoints/{endpoint_id}` | `providers` |  | `registered` | — | `false` |
| Web routes | `DELETE /api/providers/oauth/sessions/{session_id}` | `providers` |  | `method_mismatch` | JR-STUB-H011 / JR-049 | `false` |
| Web routes | `DELETE /api/providers/oauth/{provider_id}` | `providers` |  | `method_mismatch` | JR-STUB-H012 / JR-049 | `false` |
| Web routes | `DELETE /api/providers/oauth/{provider_id}/accounts/{entry_id}` | `providers` |  | `honest_error` | — | `false` |
| Web routes | `DELETE /api/webhooks/{name}` | `webhooks` |  | `registered` | — | `false` |
| Web routes | `GET /api/gateway-connections` | `gateway-connections` |  | `registered` | — | `false` |
| Web routes | `GET /api/gateway-connections/{connection_id}/oauth` | `gateway-connections` |  | `honest_error` | — | `false` |
| Web routes | `GET /api/gateway-connections/{connection_id}/ssh` | `gateway-connections` |  | `method_mismatch` | JR-STUB-H016 / JR-014 | `false` |
| Web routes | `GET /api/providers/custom-endpoints` | `providers` |  | `registered` | — | `false` |
| Web routes | `GET /api/providers/oauth` | `providers` |  | `honest_error` | — | `false` |
| Web routes | `GET /api/providers/oauth/nous/handoff` | `providers` |  | `method_mismatch` | JR-STUB-H034 / JR-049 | `false` |
| Web routes | `GET /api/providers/oauth/{provider_id}/accounts` | `providers` |  | `honest_error` | — | `false` |
| Web routes | `GET /api/providers/oauth/{provider_id}/poll/{session_id}` | `providers` |  | `honest_error` | — | `false` |
| Web routes | `GET /api/webhooks` | `webhooks` |  | `registered` | — | `false` |
| Web routes | `POST /api/gateway-connections` | `gateway-connections` |  | `registered` | — | `false` |
| Web routes | `POST /api/gateway-connections/last-used` | `gateway-connections` |  | `method_mismatch` | JR-STUB-H042 / JR-015 | `false` |
| Web routes | `POST /api/gateway-connections/launch-mode` | `gateway-connections` |  | `method_mismatch` | JR-STUB-H043 / JR-015 | `false` |
| Web routes | `POST /api/gateway-connections/{connection_id}/oauth/complete` | `gateway-connections` |  | `honest_error` | — | `false` |
| Web routes | `POST /api/gateway-connections/{connection_id}/oauth/start` | `gateway-connections` |  | `honest_error` | — | `false` |
| Web routes | `POST /api/gateway-connections/{connection_id}/primary` | `gateway-connections` |  | `registered` | — | `false` |
| Web routes | `POST /api/gateway-connections/{connection_id}/ssh` | `gateway-connections` |  | `honest_error` | — | `false` |
| Web routes | `POST /api/gateway-connections/{connection_id}/test` | `gateway-connections` |  | `registered` | — | `false` |
| Web routes | `POST /api/providers/custom-endpoints` | `providers` |  | `registered` | — | `false` |
| Web routes | `POST /api/providers/custom-endpoints/validate` | `providers` |  | `honest_error` | — | `false` |
| Web routes | `POST /api/providers/custom-endpoints/{endpoint_id}/activate` | `providers` |  | `registered` | — | `false` |
| Web routes | `POST /api/providers/oauth/{provider_id}/start` | `providers` |  | `honest_error` | — | `false` |
| Web routes | `POST /api/providers/oauth/{provider_id}/submit` | `providers` |  | `honest_error` | — | `false` |
| Web routes | `POST /api/providers/validate` | `providers` |  | `honest_error` | — | `false` |
| Web routes | `POST /api/webhooks` | `webhooks` |  | `registered` | — | `false` |
| Web routes | `POST /api/webhooks/enable` | `webhooks` |  | `method_mismatch` | JR-STUB-H061 / JR-055 | `false` |
| Web routes | `PUT /api/webhooks/{name}/enabled` | `webhooks` |  | `registered` | — | `false` |

## Storage (71)

| Surface | Operation | Feature | iOS | Repo Status | Stub / Packet | Verified |
| --- | --- | --- | :---: | --- | --- | :---: |
| EVENTS | `projects.changed` | `projects` |  | `absent` | — | `false` |
| METHODS | `projects.add_folder` | `projects` |  | `absent` | JR-STUB-M026 / JR-002 | `false` |
| METHODS | `projects.archive` | `projects` | yes | `handled` | — | `false` |
| METHODS | `projects.create` | `projects` | yes | `handled` | — | `false` |
| METHODS | `projects.delete` | `projects` | yes | `handled` | — | `false` |
| METHODS | `projects.discover_repos` | `projects` | yes | `handled` | — | `false` |
| METHODS | `projects.for_cwd` | `projects` | yes | `handled` | — | `false` |
| METHODS | `projects.get` | `projects` | yes | `handled` | — | `false` |
| METHODS | `projects.list` | `projects` | yes | `handled` | — | `false` |
| METHODS | `projects.project_sessions` | `projects` | yes | `handled` | — | `false` |
| METHODS | `projects.record_repos` | `projects` | yes | `handled` | — | `false` |
| METHODS | `projects.remove_folder` | `projects` |  | `absent` | JR-STUB-M027 / JR-002 | `false` |
| METHODS | `projects.set_active` | `projects` | yes | `handled` | — | `false` |
| METHODS | `projects.set_primary` | `projects` |  | `absent` | JR-STUB-M028 / JR-002 | `false` |
| METHODS | `projects.tree` | `projects` | yes | `handled` | — | `false` |
| METHODS | `projects.update` | `projects` |  | `absent` | JR-STUB-M029 / JR-003 | `false` |
| SERVER_REQUESTS | `clarify` | `clarifications` |  | `referenced_in_source` | — | `false` |
| SERVER_REQUESTS | `preview.act` | `preview` |  | `absent` | — | `false` |
| SERVER_REQUESTS | `preview.read` | `preview` |  | `absent` | — | `false` |
| SERVER_REQUESTS | `secret` | `secrets` |  | `referenced_in_source` | — | `false` |
| SERVER_REQUESTS | `setup_beat` | `setup` |  | `absent` | — | `false` |
| SERVER_REQUESTS | `sudo` | `sudo` |  | `absent` | — | `false` |
| SERVER_REQUESTS | `theme.apply` | `theme` |  | `absent` | — | `false` |
| SERVER_REQUESTS | `theme.pick` | `theme` |  | `absent` | — | `false` |
| SERVER_REQUESTS | `tour` | `tour` |  | `absent` | — | `false` |
| SERVER_REQUESTS | `vault.code` | `vault` |  | `absent` | — | `false` |
| SERVER_REQUESTS | `vault.save_login` | `vault` |  | `absent` | — | `false` |
| SERVER_REQUESTS | `vault.unlock_prompt` | `vault` |  | `absent` | — | `false` |
| SERVER_REQUESTS | `window.read` | `server-requests` |  | `absent` | — | `false` |
| Web routes | `DELETE /api/files` | `files` |  | `registered` | — | `false` |
| Web routes | `GET /api/files` | `files` |  | `registered` | — | `false` |
| Web routes | `GET /api/files/download` | `files` |  | `registered` | — | `false` |
| Web routes | `GET /api/files/read` | `files` |  | `registered` | — | `false` |
| Web routes | `GET /api/files/stream` | `files` |  | `registered` | — | `false` |
| Web routes | `GET /api/fs/default-cwd` | `fs` |  | `registered` | — | `false` |
| Web routes | `GET /api/fs/download` | `fs` |  | `registered` | — | `false` |
| Web routes | `GET /api/fs/export-report/preflight` | `fs` |  | `method_mismatch` | JR-STUB-H015 / JR-013 | `false` |
| Web routes | `GET /api/fs/git-root` | `fs` |  | `registered` | — | `false` |
| Web routes | `GET /api/fs/list` | `fs` |  | `registered` | — | `false` |
| Web routes | `GET /api/fs/read-data-url` | `fs` |  | `registered` | — | `false` |
| Web routes | `GET /api/fs/read-text` | `fs` |  | `registered` | — | `false` |
| Web routes | `GET /api/fs/stat` | `fs` |  | `registered` | — | `false` |
| Web routes | `GET /api/git/base-branches` | `git` |  | `registered` | — | `false` |
| Web routes | `GET /api/git/branches` | `git` |  | `registered` | — | `false` |
| Web routes | `GET /api/git/file-diff` | `git` |  | `registered` | — | `false` |
| Web routes | `GET /api/git/gh-auth` | `git` |  | `registered` | — | `false` |
| Web routes | `GET /api/git/github-pr` | `git` |  | `registered` | — | `false` |
| Web routes | `GET /api/git/review/commit-context` | `git` |  | `registered` | — | `false` |
| Web routes | `GET /api/git/review/diff` | `git` |  | `registered` | — | `false` |
| Web routes | `GET /api/git/review/list` | `git` |  | `registered` | — | `false` |
| Web routes | `GET /api/git/review/rev-parse` | `git` |  | `registered` | — | `false` |
| Web routes | `GET /api/git/review/ship-info` | `git` |  | `registered` | — | `false` |
| Web routes | `GET /api/git/status` | `git` |  | `registered` | — | `false` |
| Web routes | `GET /api/git/worktrees` | `git` |  | `registered` | — | `false` |
| Web routes | `POST /api/files/mkdir` | `files` |  | `registered` | — | `false` |
| Web routes | `POST /api/files/ticket` | `files` |  | `registered` | — | `false` |
| Web routes | `POST /api/files/upload` | `files` |  | `registered` | — | `false` |
| Web routes | `POST /api/files/upload-stream` | `files` |  | `registered` | — | `false` |
| Web routes | `POST /api/fs/export-report` | `fs` |  | `registered` | — | `false` |
| Web routes | `POST /api/fs/rename` | `fs` |  | `registered` | — | `false` |
| Web routes | `POST /api/fs/write-text` | `fs` |  | `registered` | — | `false` |
| Web routes | `POST /api/git/branch/switch` | `git` |  | `registered` | — | `false` |
| Web routes | `POST /api/git/review/commit` | `git` |  | `registered` | — | `false` |
| Web routes | `POST /api/git/review/create-pr` | `git` |  | `registered` | — | `false` |
| Web routes | `POST /api/git/review/pr-list` | `git` |  | `registered` | — | `false` |
| Web routes | `POST /api/git/review/push` | `git` |  | `registered` | — | `false` |
| Web routes | `POST /api/git/review/revert` | `git` |  | `registered` | — | `false` |
| Web routes | `POST /api/git/review/stage` | `git` |  | `registered` | — | `false` |
| Web routes | `POST /api/git/review/unstage` | `git` |  | `registered` | — | `false` |
| Web routes | `POST /api/git/worktree/add` | `git` |  | `registered` | — | `false` |
| Web routes | `POST /api/git/worktree/remove` | `git` |  | `registered` | — | `false` |

## Security (35)

| Surface | Operation | Feature | iOS | Repo Status | Stub / Packet | Verified |
| --- | --- | --- | :---: | --- | --- | :---: |
| EVENTS | `billing.step_up.verification` | `billing` |  | `absent` | — | `false` |
| METHODS | `billing.auto_reload` | `billing` |  | `absent` | JR-STUB-M002 / JR-007 | `false` |
| METHODS | `billing.charge` | `billing` |  | `absent` | JR-STUB-M003 / JR-007 | `false` |
| METHODS | `billing.charge_status` | `billing` |  | `absent` | JR-STUB-M004 / JR-007 | `false` |
| METHODS | `billing.keep_going_on_credits` | `billing` |  | `absent` | JR-STUB-M005 / JR-008 | `false` |
| METHODS | `billing.state` | `billing` | yes | `unsupported` | — | `false` |
| METHODS | `billing.step_up` | `billing` | yes | `unsupported` | — | `false` |
| METHODS | `config.get` | `config` | yes | `handled` | — | `false` |
| METHODS | `config.set` | `config` | yes | `handled` | — | `false` |
| METHODS | `config.show` | `config` | yes | `handled` | — | `false` |
| METHODS | `subscription.change` | `subscription` |  | `absent` | JR-STUB-M034 / JR-052 | `false` |
| METHODS | `subscription.preview` | `subscription` | yes | `unsupported` | — | `false` |
| METHODS | `subscription.resume` | `subscription` |  | `absent` | JR-STUB-M035 / JR-052 | `false` |
| METHODS | `subscription.state` | `subscription` |  | `absent` | JR-STUB-M036 / JR-052 | `false` |
| METHODS | `subscription.upgrade` | `subscription` |  | `absent` | JR-STUB-M037 / JR-053 | `false` |
| Web routes | `DELETE /api/credentials/pool/{provider}/{index}` | `credentials` |  | `honest_error` | — | `false` |
| Web routes | `GET /api/auth/me` | `auth` | yes | `registered` | — | `false` |
| Web routes | `GET /api/auth/providers` | `auth` |  | `registered` | — | `false` |
| Web routes | `GET /api/config` | `config` |  | `registered` | — | `false` |
| Web routes | `GET /api/config/defaults` | `config` |  | `registered` | — | `false` |
| Web routes | `GET /api/config/issues` | `config` |  | `registered` | — | `false` |
| Web routes | `GET /api/config/raw` | `config` |  | `registered` | — | `false` |
| Web routes | `GET /api/config/schema` | `config` |  | `registered` | — | `false` |
| Web routes | `GET /api/credentials/pool` | `credentials` |  | `registered` | — | `false` |
| Web routes | `GET /auth/callback` | `auth` |  | `registered` | JR-STUB-H035 / JR-006 | `false` |
| Web routes | `GET /auth/login` | `auth` |  | `registered` | — | `false` |
| Web routes | `GET /auth/native/authorize` | `auth` |  | `registered` | — | `false` |
| Web routes | `POST /api/auth/ws-ticket` | `auth` | yes | `registered` | — | `false` |
| Web routes | `POST /api/credentials/pool` | `credentials` |  | `method_mismatch` | JR-STUB-H040 / JR-010 | `false` |
| Web routes | `POST /auth/logout` | `auth` |  | `registered` | — | `false` |
| Web routes | `POST /auth/native/refresh` | `auth` |  | `registered` | — | `false` |
| Web routes | `POST /auth/native/token` | `auth` |  | `registered` | — | `false` |
| Web routes | `POST /auth/password-login` | `auth` | yes | `registered` | — | `false` |
| Web routes | `PUT /api/config` | `config` |  | `method_mismatch` | JR-STUB-H062 / JR-009 | `false` |
| Web routes | `PUT /api/config/raw` | `config` |  | `honest_error` | — | `false` |

## Observability (24)

| Surface | Operation | Feature | iOS | Repo Status | Stub / Packet | Verified |
| --- | --- | --- | :---: | --- | --- | :---: |
| METHODS | `usage.bars` | `usage` |  | `absent` | JR-STUB-M040 / JR-054 | `false` |
| Web routes | `DELETE /api/ops/hooks` | `ops` |  | `registered` | — | `false` |
| Web routes | `GET /api/analytics/models` | `analytics` |  | `registered` | — | `false` |
| Web routes | `GET /api/analytics/usage` | `analytics` |  | `registered` | — | `false` |
| Web routes | `GET /api/health` | `health` |  | `registered` | — | `false` |
| Web routes | `GET /api/health/idle` | `health` |  | `registered` | — | `false` |
| Web routes | `GET /api/ops/backup/chunk` | `ops` |  | `registered` | — | `false` |
| Web routes | `GET /api/ops/backup/download` | `ops` |  | `registered` | — | `false` |
| Web routes | `GET /api/ops/checkpoints` | `ops` |  | `registered` | — | `false` |
| Web routes | `GET /api/ops/hooks` | `ops` |  | `registered` | — | `false` |
| Web routes | `POST /api/health/retirement` | `health` |  | `registered` | — | `false` |
| Web routes | `POST /api/ops/backup` | `ops` |  | `registered` | — | `false` |
| Web routes | `POST /api/ops/checkpoints/prune` | `ops` |  | `registered` | — | `false` |
| Web routes | `POST /api/ops/config-migrate` | `ops` |  | `registered` | — | `false` |
| Web routes | `POST /api/ops/debug-share` | `ops` |  | `registered` | — | `false` |
| Web routes | `POST /api/ops/doctor` | `ops` |  | `registered` | — | `false` |
| Web routes | `POST /api/ops/dump` | `ops` |  | `registered` | — | `false` |
| Web routes | `POST /api/ops/hooks` | `ops` |  | `registered` | — | `false` |
| Web routes | `POST /api/ops/import` | `ops` |  | `registered` | — | `false` |
| Web routes | `POST /api/ops/import-upload` | `ops` |  | `registered` | — | `false` |
| Web routes | `POST /api/ops/prompt-size` | `ops` |  | `registered` | — | `false` |
| Web routes | `POST /api/ops/security-audit` | `ops` |  | `registered` | — | `false` |
| Web routes | `POST /api/ops/transfer/chunk` | `ops` |  | `registered` | — | `false` |
| Web routes | `POST /api/ops/transfer/restore` | `ops` |  | `registered` | — | `false` |
