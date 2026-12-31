# Archived Agents Tab & LayoutZones UI (Workstream F)

Archived before removal per ARCHITECTURE §9.2 during the Workstream F Agents tab redesign and Nexus TabBar standardization pass.

## Archived files

| File | Original location | Reason | Replacement / data preservation |
| --- | --- | --- | --- |
| `TaskLedgerSection.archived.tsx.txt` | `frontend/nexus/src/destinations/agents.tsx` (lines 954–2132) | Dead/unreachable component (1,179 lines) | Replaced by Work > Board / Live Work and `WorkerHistory.tsx`. |
| `RemovedDmAndBotToBot.archived.tsx.txt` | `frontend/nexus/src/destinations/agents.tsx` (lines 510–605) | Duplicate DM composer and Bot-to-Bot tab in Agents | Direct chat lives in the Chat roster (Workstream D), reached via **Open chat** on any Teammate. Bot-to-Bot exchange records remain visible read-only in `AgentHistory.tsx`. No stored messages or exchanges are deleted. |
| `RemovedMachineProfiles.archived.tsx.txt` | `frontend/nexus/src/destinations/agents.tsx` (lines 2255–2309) | Duplicate "Machine profiles" list and second create flow | Merged into the single Teammates list and single **Create Teammate** flow in `TeammateManager.tsx`. No stored profiles are deleted. |
| `LayoutZones.archived.tsx.txt` | `frontend/nexus/src/layout-editor/LayoutZones.tsx` | Unreachable component at HEAD | Used `EventLog` export was moved to `frontend/nexus/src/layout-editor/EventLog.tsx`. |
