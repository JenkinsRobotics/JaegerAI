# Archived Home Overview Brief (`Home.tsx.archive`)

This directory preserves the previous 65-line `frontend/nexus/src/overview/Home.tsx` work brief prior to Workstream H (Avatar Home tab) replacing Home with the full-screen Avatar Slate (`frontend/nexus/src/avatar-home/AvatarSlate.tsx`).

## Where each section moved

- **Attention items and assignments** (`Needs your attention`, `Waiting, failed or in review`, `Assignments`, `Running agents`): moved to Workstream D in `frontend/nexus/src/chat/roster/RosterAttention.tsx` (Chat tab Active / Cockpit view), backed by `GET /v1/work/live`, `GET /v1/assignments`, and `work.*` SSE events.
- **Active objectives & recently completed work**: remain in the **Work** destination (`frontend/nexus/src/Work.tsx`).
- **Gateway health & runtime diagnostics**: remain in the global **Status Sheet** (`frontend/nexus/src/status/statusEvents.ts`).
