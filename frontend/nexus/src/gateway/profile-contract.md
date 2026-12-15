# New agent — pending gateway support

`RestClient.navigation.createAgent` sends one `POST /v1/agent-profiles` with
`{"name":"Test"}` in the authenticated caller’s scope. This supersedes the
creation note in `chat-tabs.md`. Never use `POST /v1/agents`: it upserts a
Business Office role, not a chat profile.

The server must authorize profile creation, create only the requested profile,
and make it visible in `GET /v1/agents` under `agents` before confirming with
2xx JSON `{"ok":true,"agent":{"agent_id":"profile-1","name":"Test"}}`.
The ID must be a stable nonblank string and the name must match exactly.
Do not change the Office team, replace an existing profile or switch defaults.

Missing routes, redirects, errors, unsupported responses, role replies and
unconfirmed results reject without automatic retry or fallback. The current
backend lacks this POST and lists built-in specialists; creation remains
unavailable until both creation and roster visibility are supported.
