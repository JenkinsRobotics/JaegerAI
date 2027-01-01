import { Intelligence } from '../Intelligence.tsx';
import { Drawer, Routines } from './AgentPanel.tsx';
// Nexus chat as a standalone module. The host mounts <ChatModule gateway={Gateway} initialSessionId? /> or calls mountChat().
// Everything the screen knows comes from one ChatController, which is the only code in this module that touches the gateway.
import { createRoot } from 'react-dom/client';
import {createPortal} from 'react-dom';
import {EdgeSheet} from './EdgeSheet.tsx';
import {WorkspaceTool} from '../layout-editor/Tools.tsx';
import type { Gateway } from '../gateway/index.ts';
import { ChatController } from './controller.ts';
import { matchShortcut } from './shortcuts.ts';
import { currentModel } from './Composer.tsx';
import { ConversationDetails } from './ConversationDetails.tsx';
import { ConversationRail } from './ConversationRail.tsx';
import { useLiveWorkFeed } from '../work/useLiveWorkFeed.ts';
import { railActivity } from './rail-helpers.ts';
import { OfflineBanner } from './OfflineBanner.tsx';
import { ShortcutHelp } from './ShortcutHelp.tsx';
import { RewindDialog } from './RewindDialog.tsx';
import { ReviewPane } from './ReviewPane.tsx';
import { TaskRoster } from './TaskRoster.tsx';
import { WelcomeOptions } from './Welcome.tsx';
import { SetupChecklist } from './SetupChecklist.tsx';
import type { ChatState } from './state.ts';
import './chat.css';
import './conversation.css';
import { useCallback, useMemo } from 'react';
import { workerKeys } from './handoffs.ts';
import { useChatPane } from './useChatPane.tsx';
import { PaneHeader } from './PaneHeader.tsx';
import { rememberSecondarySession } from './splitSession.ts';
import { SplitBrowser } from './SplitBrowser.tsx';
import { PaneConversation } from './PaneConversation.tsx';

export type ChatModuleProps = {
  /** The gateway client from src/gateway (createGateway()). */
  gateway: Gateway;
  /** Open this conversation on start; otherwise the most recently updated one. */
  initialSessionId?: string;
  /** An existing controller, e.g. from mountChat(). One is created otherwise. */
  controller?: ChatController;
  /** Where shortcuts listen: the whole document (default), only inside the module, or nowhere. */
  shortcuts?: 'document' | 'root' | 'none';
  /** Called after the controller has loaded sessions for the first time. */
  onReady?: (controller: ChatController) => void;
  name?: string;
  simple?: boolean;
  estopActive?: boolean;
  startBlank?: boolean;
  onRoutines?: () => void;
  suggestions?: string[];
  /** Toggles the side pane the shell hosts next to the chat (optional). */
  onTogglePane?: () => void;
  /** Opens the layout editor (optional). */
  chatRequest?:{sid?:string};
  tourRequest?:number;
  onSessionChange?: (sid:string|null)=>void;
  onOpenLayouts?: () => void;
  /** Opens Nexus Settings, optionally focused on a specific tab (e.g. 'models' or 'connectors'). */
  onOpenSettings?: (tab?: string) => void;
  onOpenMachine?: () => void;
  /** Internal flag when mounted as the secondary side-by-side Split Chat pane. */
  isSplitChild?: boolean;
  onCloseSplit?: () => void;
};

export function ChatModule(props: ChatModuleProps) {
  const pane = useChatPane(props);
  const { controller, state, gateway, root, simple, splitOpen, setSplitOpen, splitSecondarySessionId,
    isSplitChild, status, name, railOverlay, view, drawer, setDrawer, closeDrawer, offline, items,
    onOpenLayouts, onRoutines, setHelp, openSetup, onTogglePane, suggestions, suggest, onOpenSettings,
    estopActive, rewindOpen, rewindCheckpointId, setRewindOpen, setRewindCheckpointId, reviewOpen,
    setReviewOpen, tasksOpen, setTasksOpen, help, empty } = pane;
  const loadArchived = useCallback(() => controller.listArchivedSessions(), [controller]);
  const { machineName, idleHideHours, workers } = pane.services;
  const { showSetup, setupSteps, handleCompleteSetup, handleDismissSetup } = pane.setup;
  const { snapshot: liveWork } = useLiveWorkFeed();
  const { runningSessionIds, needsInputSessionIds } = useMemo(() => railActivity(
    liveWork?.runs ?? [], workers, state.sessionId, Boolean(state.pending),
    state.turnState, Boolean(state.openRequest),
  ), [liveWork, workers, state.sessionId, state.pending, state.turnState, state.openRequest]);
  const activeAgentIds = useMemo(() => {
    const ids = workerKeys(workers);
    for (const s of state.sessions) {
      if (!runningSessionIds.has(s.sessionId)) continue;
      const rawAgent = (s as { agentId?: string | null }).agentId;
      const key = typeof rawAgent === 'string' && rawAgent.trim() ? rawAgent.trim().toLowerCase() : 'jaeger';
      ids.add(key);
      if (typeof rawAgent === 'string' && rawAgent.trim()) ids.add(rawAgent.trim());
    }
    return ids;
  }, [workers, runningSessionIds, state.sessions]);

  const closeCoverTree = () => {
    window.dispatchEvent(new CustomEvent('jaeger:cover-tree-set', { detail: { open: false } }));
  };

  const railNode = (
      <ConversationRail details={!simple && <ConversationDetails key={state.sessionId} state={state} controller={controller}
          dismiss={closeDrawer} context={() => { closeDrawer(); pane.setContextOpen(true); }} />} api={controller.gateway.navigation} onDetails={()=>setDrawer('agent')}
        onDirect={async(id,title)=>{await controller.startDirectSession(id,title);if(railOverlay)closeDrawer();closeCoverTree();}}
        loadRoomModels={controller.gateway.listModels}
        onStart={async(ids,title,locks,mode)=>{await controller.startWithAgent(ids,title,locks,mode);if(railOverlay)closeDrawer();closeCoverTree();}}
        onOpenPersistent={async(agentId)=>{await controller.openPersistentAgentSession(agentId);if(railOverlay)closeDrawer();closeCoverTree();}}
        connection={state.connection}
        agentName={name}
        machineName={machineName}
        idleHideHours={idleHideHours}
        activeAgentIds={activeAgentIds}
        sessions={state.sessions}
        needsInputSessionIds={needsInputSessionIds}
        runningSessionIds={runningSessionIds}
        selectedId={state.sessionId}
        loaded={state.sessionsLoaded}
        onNew={async () => { if (await controller.newSession()) { if (railOverlay) closeDrawer(); closeCoverTree(); } }}
        onSelect={(id) => { void controller.selectSession(id); if(railOverlay) closeDrawer(); closeCoverTree(); }}
        onSearchMessages={(query) => controller.searchChats(query)}
        onRename={(id, title) => void controller.renameSession(id, title)}
        onDelete={(id) => void controller.deleteSession(id)}
        onPin={(id, pinned) => void controller.pinChat(id, pinned)}
        onBranch={(id) => void controller.branchSession(id)}
        onArchiveHome={async (sessionId) => {
          const next = await controller.archivePrimaryHome(sessionId);
          if (next && railOverlay) closeDrawer();
          if (next) closeCoverTree();
          return next;
        }}
        onLoadArchived={loadArchived}
      />
  );
  return (
    <div className="nx-chat" data-simple={!!simple} data-split-open={splitOpen || undefined} data-split-child={isSplitChild || undefined} data-rail-open={railOverlay} data-nx-chat-session={state.sessionId ?? undefined} data-nx-chat-state={status}>
      {isSplitChild ? null : railOverlay
        ? <EdgeSheet left close={closeDrawer}>{railNode}</EdgeSheet>
        : view?.sessions ? createPortal(railNode, view.sessions) : <div className="nx-chat-rail-host">{railNode}</div>}
      {drawer==='files'&&<EdgeSheet close={closeDrawer}>{gateway.workspace?<WorkspaceTool api={gateway.workspace} sid={state.sessionId} review={false}/>:<p>Workspace not connected.</p>}</EdgeSheet>}
      {drawer==='tour' && <Drawer label="Introduction" close={closeDrawer}>
        <h2>Welcome to Jaeger</h2><p>Open the chat list to start or resume a conversation. Use the plus in the message bar to attach images.</p>
        <p>Open Agent details for routines and files. Click the Jaeger mark to collapse or expand navigation.</p>
        <button onClick={()=>{closeDrawer();onOpenLayouts?.();}}>Explore layouts</button></Drawer>}
      {drawer==='agent' && <Drawer label="agent details" close={closeDrawer}>
        <img className="nx-agent-photo" src="jaeger-mark.svg" alt=""/><h2>{name}</h2>
        <div className="nx-agent-status" data-online={!offline}>{status}</div>
        <Routines gateway={gateway} onOpen={onRoutines}/>
        <section className="nx-items"><strong>Items</strong>
          {items.length ? items.map((url,i)=><img key={i} src={url} alt={`Attachment ${i+1}`}/>) : <p>Files from this chat show up here.</p>}
        </section>
        <div className="nx-panel-tools">
          <button onClick={()=>{closeDrawer();onOpenLayouts?.();}}>Layouts</button>
          <button onClick={()=>{closeDrawer();setHelp(true);}}>Keyboard shortcuts</button>
          <button onClick={openSetup}>Setup and suggestions</button>
          {!simple && <button onClick={()=>{closeDrawer();onTogglePane?.();}}>Toggle browser</button>}
        </div>
      </Drawer>}
      {drawer === 'setup' && (
        <WelcomeOptions name={name} suggestions={suggestions} onSuggestion={suggest}
          onTour={() => setDrawer('tour')} onClose={closeDrawer}>
          <Intelligence gateway={gateway} onStart={text => {
            if (!offline) { closeDrawer(); void controller.send(text); }
          }} />
          {showSetup && <details>
            <summary>Setup checklist</summary>
            <SetupChecklist name={name} steps={setupSteps} disabled={offline}
              onSendPrompt={suggest} onOpenSettings={tab => { closeDrawer(); onOpenSettings?.(tab); }}
              onComplete={handleCompleteSetup} onDismiss={handleDismissSetup} />
          </details>}
        </WelcomeOptions>
      )}
      <main className={`nx-chat-main${empty ? ' nx-chat-main-empty' : ''}`} data-empty={empty || undefined} ref={root}>
        {isSplitChild && !pane.ready ? (
          <div role="status" className="nx-chat-empty">Opening conversation…</div>
        ) : <>
          <PaneHeader pane={pane} />
          <OfflineBanner state={state} onReconnect={() => void controller.reconnect()} />
          {pane.group.groupControls}
          {isSplitChild
            ? <SplitBrowser key={state.sessionId} pane={pane}><PaneConversation pane={pane} /></SplitBrowser>
            : <PaneConversation pane={pane} />}
        </>}
      </main>
      {splitOpen && !isSplitChild && pane.ready && state.sessionsLoaded && (
        <section className="nx-chat-split-secondary" aria-label="Secondary split chat session">
          <ChatModule
            gateway={gateway}
            initialSessionId={splitSecondarySessionId}
            onSessionChange={rememberSecondarySession}
            startBlank={!splitSecondarySessionId}
            simple
            isSplitChild
            name={name}
            shortcuts={props.shortcuts === 'none' ? 'none' : 'root'}
            estopActive={estopActive}
            onCloseSplit={() => setSplitOpen(false)}
          />
        </section>
      )}
      {rewindOpen && (
        <RewindDialog
          state={state}
          controller={controller}
          initialCheckpointId={rewindCheckpointId}
          onClose={() => {
            setRewindOpen(false);
            setRewindCheckpointId('');
          }}
        />
      )}
      {reviewOpen && (
        <ReviewPane
          state={state}
          controller={controller}
          onClose={() => setReviewOpen(false)}
          onOpenRewind={() => setRewindOpen(true)}
          onSendComments={async (prompt) => {
            if (!offline) await controller.send(prompt);
          }}
        />
      )}
      {tasksOpen && (
        <TaskRoster
          state={state}
          controller={controller}
          gateway={gateway}
          offline={offline}
          onClose={() => setTasksOpen(false)}
        />
      )}
      <ShortcutHelp open={help} onClose={() => setHelp(false)} />
    </div>
  );
}

export type ChatMount = { unmount: () => void; controller: ChatController; getState: () => ChatState };

/**
 * Mount the chat module into a container element without React ceremony.
 *   const chat = mountChat(document.getElementById('chat')!, { gateway });
 *   chat.unmount();
 */
export function mountChat(container: HTMLElement, props: Omit<ChatModuleProps, 'controller'>): ChatMount {
  const controller = new ChatController(props.gateway, { initialSessionId: props.initialSessionId });
  const root = createRoot(container);
  root.render(<ChatModule {...props} controller={controller} />);
  return { unmount: () => root.unmount(), controller, getState: controller.getState };
}

export { ChatController } from './controller.ts';
export type { ChatState } from './state.ts';
export { currentModel };
// Re-exported so a host can check a keydown itself (e.g. to avoid double-handling in a wider app).
export { matchShortcut as matchChatShortcut };
export type { KeyLike as ChatKey } from './shortcuts.ts';
