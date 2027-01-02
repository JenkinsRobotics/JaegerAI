import { StudioCard } from '../studios/StudioLinks.tsx';
import { Composer } from './Composer.tsx';
import { WorkspaceWorktreeBar } from './WorkspaceWorktreeBar.tsx';
import { LivePlanBar } from './LivePlanBar.tsx';
import { Transcript } from './Transcript.tsx';
import { Welcome } from './Welcome.tsx';
import { triggerIOSHaptic } from '../shell/iosBridge.ts';
import type { ChatPane } from './useChatPane.tsx';

export function PaneConversation({ pane }: { pane: ChatPane }) {
  const { state, controller, gateway, simple, isSplitChild, startBlank, empty, showWelcome,
    sessionDiff, setSessionDiff, handleOpenReview, setRewindCheckpointId, setRewindOpen, handlePopOutCode,
    composer, offline, initialRequest, livePlan, estopActive, view, setDrawer, onTogglePane } = pane;
  const { activeAgentName, activeSession, activeGroupId, setReplyTo, replyTo, effectiveGroupMembers,
    activeSessionWorkspace } = pane.group;
  const { activeSubagents, stopSubagent, slashCommands, slashSkills, proposedPlan,
    planBusy, handleMovePlan } = pane.services;
  return <>
    {pane.services.workerError && <div role="alert">{pane.services.workerError}</div>}
    {!state.sessionId && !state.sessionsLoaded && !startBlank ? (
      <div role="status" className="nx-chat-empty">Opening workspace…</div>
    ) : empty && state.loadingHistory ? (
      <div role="status" className="nx-chat-empty">Loading conversation…</div>
    ) : showWelcome ? (
      <Welcome name={activeAgentName} />
    ) : (
      <Transcript
        onOpenBotSession={(botId, targetSessionId) => { void controller.openPersistentAgentSession(botId, targetSessionId); }}
        agentName={activeAgentName}
        state={state}
        activeSubagents={activeSubagents}
        completedWorkers={pane.services.completedWorkers}
        workerGateway={gateway}
        onStopSubagent={stopSubagent}
        onInspectWorkers={() => pane.setTasksOpen(true)}
        onRetry={(rowId) => void controller.retry(rowId)}
        onRespond={(requestId, decision, value, selectedIds) => {
          triggerIOSHaptic(decision === 'deny' ? 'warning' : 'success');
          void controller.respond(requestId, decision, value, selectedIds);
        }}
        sessionDiff={sessionDiff}
        onOpenReview={handleOpenReview}
        onOpenRewind={(checkpointId) => {
          setRewindCheckpointId(checkpointId || '');
          setRewindOpen(true);
        }}
        onPopOutCode={handlePopOutCode}
        isGroup={Boolean(activeSession?.isGroup)}
        onReplyTo={activeSession?.isGroup ? (target) => {
          setReplyTo(target);
          composer.current?.focus({ preventScroll: true });
        } : undefined}
        onToggleReaction={activeSession?.isGroup && activeGroupId ? (msgId, coreMsgId, emoji) => {
          void gateway.groups?.toggleReaction(activeGroupId, {
            message_id: coreMsgId,
            session_message_id: msgId,
            emoji,
            actor_id: 'owner',
            actor_name: 'Owner',
          }).then(() => {
            if (state.sessionId) void controller.openSession(state.sessionId);
          }).catch(() => {});
        } : undefined}
      />
    )}
    <div className="nx-composer-fade" aria-hidden="true" />
    <StudioCard session={state.sessionId} tool={state.pending?.tools.find(t => t.tool === 'extension_call' && t.status === 'running')?.callId} />
    <Composer
      agentName={activeAgentName}
      focusRef={composer}
      modelPicker={pane.modelPicker}
      simple={simple}
      api={controller.gateway.composer}
      onRefresh={() => controller.refreshModels(true)}
      onDefault={() => controller.followDefault()}
      state={state}
      disabled={offline}
      holdSend={!state.sessionId && !state.sessionsLoaded && !(initialRequest.current || startBlank)}
      onSend={(text, images, inputId) => {
        triggerIOSHaptic('light');
        return controller.send(text, images, inputId);
      }}
      onStop={() => {
        triggerIOSHaptic('medium');
        void controller.stop();
      }}
      onPickModel={(id, effort, pair) => controller.setPrimary(id, effort, pair).then((r) => !!r && (r.primary === id || (id === 'auto' && !r.primaryPinned)))}
      onOpenModels={() => controller.models()}
      onSetEffort={(effort) => controller.setEffort(effort)}
      onSetSessionMode={(mode) => controller.setSessionMode(mode)}
      commands={slashCommands}
      skills={slashSkills}
      groupMembers={effectiveGroupMembers}
      replyTo={replyTo}
      onClearReplyTo={() => setReplyTo(null)}
      planBar={
        <LivePlanBar
          plan={livePlan}
          proposedPlan={proposedPlan}
          planBusy={planBusy}
          onProceedPlan={(planId) => handleMovePlan(planId, 'run')}
          onDismissPlan={(planId) => handleMovePlan(planId, 'dismiss')}
          estopActive={estopActive}
        />
      }
      workspaceBar={
        isSplitChild ? undefined : (
          <WorkspaceWorktreeBar
            gateway={gateway}
            sessionId={state.sessionId}
            sessionWorkspace={activeSessionWorkspace}
            sessionDiff={sessionDiff}
            offline={offline}
            placement="composer"
            onOpenFiles={() => {
              if (view?.openPanel && view.wide) view.openPanel('files');
              else setDrawer('files');
            }}
            onOpenReview={handleOpenReview}
            onToggleBrowser={!simple ? onTogglePane : undefined}
            onWorkspaceChanged={() => {
              void controller.refreshSessions();
              if (state.sessionId) {
                void controller.getSessionDiff(state.sessionId).then(setSessionDiff).catch(() => {});
              }
            }}
          />
        )
      }
    />
  </>;
}
