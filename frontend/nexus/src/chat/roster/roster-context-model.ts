// Pure context menu action definitions for Workstream D.
export type RosterContextActionId = 'pin' | 'open_chat' | 'see_work' | 'retire' | 'archive';

export interface RosterContextTarget {
  kind: 'lead' | 'teammate' | 'worker' | 'group' | 'thread' | 'active';
  id: string;
  label: string;
  sessionId: string | null;
  assignmentId: string | null;
  runId: string | null;
  agentId: string | null;
  pinned: boolean;
  archived?: boolean;
  canPin?: boolean;
  canRetire?: boolean;
  canArchive?: boolean;
}

export interface RosterContextActionItem {
  id: RosterContextActionId;
  label: string;
  disabled: boolean;
  destructive?: boolean;
}

export function buildContextActions(target: RosterContextTarget): RosterContextActionItem[] {
  const actions: RosterContextActionItem[] = [];
  if (target.canPin !== false && target.kind !== 'lead') {
    actions.push({
      id: 'pin',
      label: target.pinned ? 'Unpin' : 'Pin',
      disabled: !target.sessionId && !target.agentId,
    });
  }
  actions.push({
    id: 'open_chat',
    label: 'Open chat',
    disabled: !target.sessionId && !target.agentId,
  });
  actions.push({
    id: 'see_work',
    label: 'See work',
    disabled: !target.assignmentId && !target.runId && !target.agentId,
  });
  if (target.canRetire !== false && target.kind !== 'lead') {
    actions.push({
      id: 'retire',
      label: 'Retire',
      disabled: !target.sessionId,
      destructive: true,
    });
  }
  if (target.canArchive !== false && target.kind !== 'lead') {
    actions.push({
      id: 'archive',
      label: target.archived ? 'Unarchive' : 'Archive',
      disabled: !target.sessionId,
    });
  }
  return actions;
}
