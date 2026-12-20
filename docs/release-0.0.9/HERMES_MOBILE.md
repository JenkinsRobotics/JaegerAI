# Hermes Direct on iPhone · JaegerAI 0.0.9

**Experimental.** The [official iPhone app](https://apps.apple.com/us/app/hermes-agent-by-nous-research/id6807440627) connects to the Webapp listener as described in [Hermes Mobile](https://hermesagent.com/docs/user-guide/mobile). The trial uses a private HTTPS route to the isolated Jaeger phone listener. Use Direct with the exact configured HTTPS port. Removing the port can select another service.

The 2026-12-20 trial recorded 16 HTTP or WebSocket routes and 23 RPC names during iOS activity. The attached iPhone had version 1.0.0 build 54. Request timing and user agent identify mobile traffic, without determining which physical phone sent every request. No private Swift decoder source was available. The [Gateway contracts](https://github.com/NousResearch/hermes-agent/tree/2e0157dd930767521e3f9ed1a7f61a7b59a0576d/tui_gateway/contracts) describe the server. They do not establish that every feature is used by this build of iOS.

## What the phone requested

| Step | Requests | Jaeger response |
| --- | --- | --- |
| Sign in | GET /api/status, POST /auth/password-login, GET /api/auth/me | Basic credentials, bearer or protected cookie, expiry and stable installation ID. See [Webapp authentication](https://hermesagent.com/docs/user-guide/features/webapp-auth). |
| Start socket | POST /api/auth/ws-ticket, WS /api/ws | Single-use ticket, 30 second lifetime, hermes-gateway-v1. Preserve numeric and string request IDs including zero. |
| Find the agent | GET /api/profiles, /api/profiles/active, /api/profiles/projects/tree, /api/chat/workspaces | One default JaegerAI profile. The card opens the canonical session. The most recent chat is listed separately. Mac paths stay private. |
| Read chats | GET /api/sessions, /api/sessions/{session_id}/messages, /api/sessions/{session_id}/mutation-snapshot | IDs, timestamps, ordered pagination, integer message flags, revision and existence. An unknown chat cannot redirect to another conversation. |
| Dashboard | GET /api/plugins/kanban/boards, /api/skills, /api/cron/jobs, /api/dashboard/plugins/hub | Authenticated empty phone catalogs. Skills and cron return arrays. Kanban and the hub return objects. |
| Negotiate | client.capabilities, gateway.capabilities, ping | Phone format selected on client.capabilities. No remote device bridge or Hermes server requests negotiated. |
| Select chat | profiles.list, session.active_list, model.options | Visible attached or running chats and configured model. |
| Reconnect | session.resume, session.events.since, session.close | Deferred history retains count. Replay uses the same projection as live events. Close detaches this socket only. |
| Chat panel | process.list, rollback.list, session.usage, delegation.status, session.control.read, commands.catalog, config.get | Model only for usage. No invented costs. Empty process and command catalogs, disabled rollback and delegation, nullable goal, loop and heartbeat, limited display preferences. |
| Other panels | projects.list, projects.tree, display.status, groups.capabilities, groups.list, mcp.servers.list, connectors.accounts | Explicit unavailable state or empty collection for the chat pairing. No account details, remote desktop or Mac administration. |

## Format failures and fixes

* A real resume response failed the upstream validator with an array in `queued`. Omit it when idle. With waiting input, send one object such as `{"user":"next message"}`. The full queue remains in Jaeger.
* Keep internal session handles, queue IDs and authority fields out of the Hermes result. Preserve the Mac chat protocol. For deferred reads, send `messages_omitted: true`, an empty message array and the stored count.
* After reconnect the phone queried additional panels. Missing methods returned 4003 and missing web routes returned 404. The tables above list the bounded responses. A chat close used to return 4003 and a write to an already closing socket generated an internal error.
* For plain text, session.create, prompt.submit and session.history are separately tested. Streaming uses message.delta and reasoning.delta with text, message.complete with text and status, status.update, tool.start and tool.complete. An interrupted message is distinct from a successful one. A retry using the same creation key on one device resolves to the same chat.

## Reproduce

Use a trusted Hermes source tree with its Python dependencies available. From the Jaeger checkout, expose the package sources on PYTHONPATH as for Gateway tests. Keep outputs outside the repository.

```sh
export PYTHONPATH="$(printf '%s:' "$PWD"/packages/*/src)$PWD"
export HERMES_CONTRACT_SOURCE="$HOME/GitHub/hermes-agent"
"$HOME/.jaeger/venv/bin/python" -B scripts/hermes_phone_inventory.py "$HERMES_CONTRACT_SOURCE" "$HOME/Jaeger-phone-audit"
"$HOME/.jaeger/venv/bin/python" -B -m pytest -p no:cacheprovider -q tests/test_release_connections.py
```

For an installed source bundle without Git, add `--version "Hermes Agent 1.0.7"` to the generator. The HTML opens with the observed calls selected. Choose All entries for JSON schemas including nested types, enums and required fields. The JSON stores each schema independently with local references. Web routes come from static decorators in the web routers, server, dashboard auth and Kanban plugin, plus the Jaeger listener. Dynamically mounted plugins can add routes.

| Source | RPC methods | Canonical methods | Dynamic namespaces | Events | Server requests | Combined web route rows |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 2e0157dd9307 | 268 | 59 | 1 | 80 | 20 | 418 |
| Installed Hermes 1.0.7 | 271 | 62 | 1 | 82 | 21 | 429 |

## Remaining release checks

The Mac test client authenticated over the private beta URL, validated the observed RPC results, closed and reopened both test chats and verified a streamed local model reply against the stored transcript. The test pairing was revoked. iOS itself retrieved the transcript, then requested session.close before the final patch. Verify a fresh phone send, visible streamed response, close and reopen on home Wi-Fi and away over the private network. Keep the beta gate open until both pass. Push pairing, attachments, voice, live video and mobile approval UI remain unqualified. See [the release decision](RELEASE_DECISION_REPORT.md).
