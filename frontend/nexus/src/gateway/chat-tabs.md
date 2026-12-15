# Pending Jaeger gateway connections — chat header and Market sidebar

- GET /v1/market/sidebar → {ids:string[]}. PUT /v1/market/sidebar {id,added:boolean} must echo id and added after saving. Only known Market items render. Local visibility is saved separately; showing a tab does not install or execute a package.
- PUT /v1/sessions/{encoded session id}/pin {pinned:boolean} → {pinned:boolean}. Include pinned in GET /v1/sessions summaries. Do not mark a chat pinned on failure.
- Chat creation, selection, rename and deletion reuse the existing session client. Closing a tab is a local view change, not deletion.
## Sidebar interactions

- Browser: logo toggles persisted navigation width. Chats toggles the session rail on wide screens and a transient sheet on smaller screens. The right edge is agent details in Simple and workspace tools in Advanced. Search uses the existing listSessions call (most recent 100), known views and local actions.
- Existing: GET /v1/agents → agents[{agent_id,name}] for target and group pickers. The session list remains the existing Jaeger conversation list, not a directory of every worker.
- Pending: GET /v1/navigation/status → inbox_unread (nonnegative integer), routine_alert (boolean). Hide missing indicators. POST /v1/agents {name} → agent {agent_id,name}. POST /v1/sessions/groups {title,agent_ids} → session. POST /v1/sessions/with-agent {agent_id} → session including matching agent_id. Do not fall back to a generic session on failed selection.
- Existing: GET /v1/workspace/fs/default-cwd, /v1/workspace/fs/list?path=… and /v1/workspace/fs/read-text?path=… . Pending: &show_ignored=true must confirm show_ignored:true with the file list. Never relax workspace access checks.
