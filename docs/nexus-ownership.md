# Nexus ownership contracts

Frontend paths relative to frontend/nexus/src. Gateway paths relative to packages/jaeger-gateway/src/jaeger_gateway. These are ownership boundaries, not a claim that every underlying store has been migrated.

| Domain | Authoritative interface | Consumers and conflict rule |
|---|---|---|
| Navigation | registry/destinations.ts | Both shells, palette, Market and overlapping panels derive labels. Panel geometry belongs to registry/panels.ts. |
| Artifacts | work/WorkView.tsx | Work sections use Chat’s secondary sidebar and narrow drawer. Only opened records get closable tabs. Reload restores the section from `#/work/<id>`. Open records stay in memory. |
| Pins and capabilities | routes_market_sidebar.py; plugin_runtime.py | Pins are not installs. app-shell/useMarketTabs.ts caches locally; server list wins on successful reload. Old mac/creator keys map to System/Studio. Device tab order belongs to registry/PhoneTabs.tsx. |
| Agent profiles | routes_agent_profiles.py | A profile is not a running agent. |
| Chats | routes_sessions.py and session_repo.py | Session ID, not visible title or tab, identifies a conversation. |
| Goals | routes_memory_research.py | Goal status is not inferred from completed cards. |
| Assignments | routes_autonomy_board.py | /v1/autonomy/board is the assignment ledger; /v1/board cards are not a substitute. |
| Running agents | /v1/autonomy/subagents via gateway/work.ts | Do not count a ready task or enabled profile as running. |
| Approvals | routes_runs_ws.py | Digest is read-only; decisions go through approval resolution, not a local dismissal. |
| Memory | routes_memory_transparency.py | Library and Settings reuse settings/memory.tsx; no second wiki database. |
| Schedules | routes_jobs_routines.py | Routines and Automations refer to the same service. |
| Providers | routes_models.py | Do not infer provider availability from saved preferences. |
| Health | routes_system_admin.py | /health, independent of individual feature availability. |
| Robotics | routes_droid_os.py | Robotics links to existing controls; opening the workspace issues no hardware commands. |
| Settings | routes_settings.py | Server preferences and device layout have separate scopes. |

Home and Work use gateway/work.ts for the same four reads. Home samples every 30 seconds, not transactionally. Missing data is not a zero count. A gap means no matching ready/working item in the returned snapshot, not proof of a stopped project. Legacy consumers such as LiveOffice and WorkReview remain outside the general network boundary check; their reads are not evidence of independent storage.
