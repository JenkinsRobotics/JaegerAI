import { useEffect, useMemo, useState } from 'react';
import type { ChatController } from './controller.ts';
import type { ChatState } from './state.ts';
import { GroupRoomBar, GroupSettingsDrawer } from './GroupRoomControls.tsx';
import type { NavigationAgent } from '../gateway/types.ts';
import type { ReplyTargetInfo } from './Transcript.tsx';

export function useChatGroup(controller: ChatController, state: ChatState, name: string) {
  const { gateway } = controller;
  const activeSession = useMemo(
    () => state.sessions.find((s) => s.sessionId === state.sessionId) ?? null,
    [state.sessions, state.sessionId],
  );
  const [groupSettingsOpen, setGroupSettingsOpen] = useState(false);
  const [replyTo, setReplyTo] = useState<ReplyTargetInfo | null>(null);
  const [directoryAgents, setDirectoryAgents] = useState<NavigationAgent[]>([]);
  const [room, setRoom] = useState<{ id: string; members: Array<{id: string; name: string}> }>();
  const [revision, refreshRoom] = useState(0);

  const activeGroupId = useMemo(() => {
    if (!activeSession?.isGroup) return '';
    if (activeSession.groupId) return activeSession.groupId;
    if (activeSession.sessionId.startsWith('sess_group_')) return activeSession.sessionId.slice('sess_group_'.length);
    if (activeSession.sessionId.startsWith('group:')) return activeSession.sessionId.slice('group:'.length);
    return '';
  }, [activeSession]);

  useEffect(() => {
    setReplyTo(null);
    setGroupSettingsOpen(false);
    setRoom(undefined);
  }, [state.sessionId, activeGroupId]);

  useEffect(() => {
    if (!activeSession?.isGroup) return;
    let live = true;
    void gateway.navigation?.agents?.().then((rows) => {
      if (live && Array.isArray(rows)) setDirectoryAgents(rows);
    }).catch(() => {});
    void controller.loadGroupSettings(activeGroupId, state.sessionId).then((group) => {
      if (!live || !Array.isArray(group?.members)) return;
      const members = group.members.flatMap((m) => {
        const id = String(m?.member_id || '').trim();
        return id ? [{ id, name: String(m.display_name || '') }] : [];
      });
      setRoom({ id: activeGroupId, members });
    });
    return () => { live = false; };
  }, [state.sessionId, activeSession?.isGroup, activeGroupId, controller, gateway, revision]);

  const effectiveGroupMembers = useMemo(() => {
    if (!activeSession?.isGroup) return [];
    const rows = room?.id === activeGroupId ? room.members
      : (activeSession.agentIds ?? []).map(id => ({ id, name: '' }));
    return rows.map(({ id, name: label }) => {
      if (id === 'jaeger') return { id, name };
      const found = directoryAgents.find((a) => a.id.toLowerCase() === id.toLowerCase());
      return { id, name: found?.callsign || found?.name || label || id };
    });
  }, [activeSession, activeGroupId, room, directoryAgents, name]);
  const activeSessionTitle = activeSession?.title || 'Jaeger Session';
  const activeSessionWorkspace = activeSession?.workspace ?? null;
  const activeAgentName = useMemo(() => {
    if (activeSession?.isGroup) return activeSession.title || 'Group Chat';
    const aid = (activeSession?.agentId || '').trim();
    if (!aid || aid === 'jaeger' || aid === 'default') return name;
    return aid.replace(/[_-]+/g, ' ').replace(/\b\w/g, (ch) => ch.toUpperCase());
  }, [activeSession, name]);
  const activeWorkspaceShort = useMemo(() => {
    const p = (activeSessionWorkspace || state.health?.workspaceCwd || '').trim();
    if (!p) return '';
    const parts = p.replace(/\/+$/, '').split('/');
    return parts[parts.length - 1] || p;
  }, [activeSessionWorkspace, state.health?.workspaceCwd]);

  const groupControls = <>
    {activeSession?.isGroup && activeGroupId ? (
      <GroupRoomBar
        members={effectiveGroupMembers}
        settings={state.groupSettings}
        typingAgents={state.groupTyping}
        streaming={Boolean(state.pending) || state.turnState === 'running'}
        onChangeMode={(mode) => { void controller.patchGroupSettings(activeGroupId, { conversation_mode: mode }); }}
        onToggleMuteMember={(memberId, muted) => {
          void controller.patchGroupSettings(activeGroupId, { agent_configs: { [memberId]: { muted } } });
        }}
        onTogglePause={(paused) => {
          if (!gateway.groups) return;
          const call = paused ? gateway.groups.pause(activeGroupId) : gateway.groups.resume(activeGroupId);
          void call.then(() => controller.loadGroupSettings(activeGroupId, state.sessionId)).catch(() => {});
        }}
        onStopAll={() => {
          void controller.stop();
          void gateway.groups?.stop(activeGroupId, true).catch(() => {});
        }}
        onOpenSettings={() => setGroupSettingsOpen(true)}
      />
    ) : null}
    {groupSettingsOpen && activeSession?.isGroup && activeGroupId ? (
      <GroupSettingsDrawer
        groupId={activeGroupId}
        groupTitle={activeSessionTitle}
        members={effectiveGroupMembers}
        availableAgents={[
          { id: 'jaeger', name, kind: 'agent' },
          ...directoryAgents.filter((a) => a.id.toLowerCase() !== 'jaeger'),
        ]}
        models={state.models}
        initialSettings={state.groupSettings}
        gateway={gateway}
        onSaved={(_next, newTitle) => {
          if (newTitle && state.sessionId) void controller.renameSession(state.sessionId, newTitle);
          void controller.loadGroupSettings(activeGroupId, state.sessionId);
        }}
        onMembersChanged={() => {
          refreshRoom(n => n + 1);
          void controller.refreshSessions();
        }}
        onClose={() => setGroupSettingsOpen(false)}
      />
    ) : null}

  </>;
  return { activeSession, activeSessionTitle, activeSessionWorkspace, activeAgentName,
    activeWorkspaceShort, activeGroupId, effectiveGroupMembers, replyTo, setReplyTo, groupControls };
}
