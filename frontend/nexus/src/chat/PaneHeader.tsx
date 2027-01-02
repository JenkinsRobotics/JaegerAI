import { PanelActions } from '../layout-editor/PanelActions.tsx';
import { Columns2, Folder, X } from 'lucide-react';
import { currentModel } from './Composer.tsx';
import { ChatTabs } from './ChatTabs.tsx';
import { WorkspaceWorktreeBar } from './WorkspaceWorktreeBar.tsx';
import { ContextMeter } from './ContextMeter.tsx';
import type { ChatPane } from './useChatPane.tsx';

export function PaneHeader({ pane }: { pane: ChatPane }) {
  const { state, controller, gateway, simple, isSplitChild, coverWorkspaceOpen, setCoverWorkspaceOpen,
    sessionDiff, setSessionDiff, offline, setDrawer, handleOpenReview, onTogglePane, leftOpen, toggleLeft,
    toggleRight, setRewindOpen, setReviewOpen, setTasksOpen, splitOpen, setSplitOpen, closeDrawer,
    onCloseSplit, leftControl, rightControl, rightOpen, openSetup, setContextOpen, contextOpen } = pane;
  const { activeSessionTitle, activeAgentName, activeWorkspaceShort, activeSessionWorkspace } = pane.group;
  return <>
    {/* External Cover Soft-Fade Top Conversation Title (Reference 2; hidden automatically on Studio >= 600px) */}
    {!isSplitChild && (
      <header className="nx-cover-top-title">
        <button
          type="button"
          className="nx-cover-title-btn"
          aria-label="Workspace and session options"
          aria-expanded={coverWorkspaceOpen}
          onClick={() => setCoverWorkspaceOpen((o) => !o)}
        >
          <span className="nx-cover-h1">{activeSessionTitle}</span>
          <span className="nx-cover-sub">
            <Folder size={11} aria-hidden="true" />
            <span>{activeAgentName}{activeWorkspaceShort ? ` · ${activeWorkspaceShort}` : ''}</span>
          </span>
        </button>
      </header>
    )}

    {coverWorkspaceOpen && !isSplitChild && (
      <div className="nx-cover-ws-sheet jg-glass-popover" role="dialog" aria-label="Workspace and branch">
        <div className="nx-cover-ws-head">
          <strong>Workspace &amp; Session</strong>
          <button type="button" className="nx-chat-icon-button" aria-label="Close workspace options" onClick={() => setCoverWorkspaceOpen(false)}>
            <X size={15} />
          </button>
        </div>
        <button type="button" className="nx-cover-model" aria-label="Change chat model"
          aria-haspopup="dialog" onClick={() => {
            setCoverWorkspaceOpen(false);
            pane.modelPicker.current?.();
          }}>
          Model · {currentModel(state.models, state.routing)}
        </button>
        <WorkspaceWorktreeBar
          gateway={gateway}
          sessionId={state.sessionId}
          sessionWorkspace={activeSessionWorkspace}
          sessionDiff={sessionDiff}
          offline={offline}
          placement="top"
          onOpenFiles={() => {
            setCoverWorkspaceOpen(false);
            setDrawer('files');
          }}
          onOpenReview={() => {
            setCoverWorkspaceOpen(false);
            handleOpenReview();
          }}
          onToggleBrowser={!simple ? onTogglePane : undefined}
          onWorkspaceChanged={() => {
            void controller.refreshSessions();
            if (state.sessionId) {
              void controller.getSessionDiff(state.sessionId).then(setSessionDiff).catch(() => {});
            }
          }}
        />
      </div>
    )}

    <header className="nx-chat-bar" data-window-drag="">
      <ChatTabs state={state} controller={controller} chats={()=>{if(!leftOpen)toggleLeft();}} agent={toggleRight} rewind={()=>setRewindOpen(true)} review={()=>setReviewOpen(true)} tasks={()=>setTasksOpen(true)}/>
      <div data-slot="portal-chat-bar-tools">
        {!isSplitChild && gateway.createSessionClient && (
          <button
            type="button"
            className="nx-split-chat-btn"
            aria-label={splitOpen ? 'Close split chat' : 'Split dual chat view'}
            title={splitOpen ? 'Close Split View' : 'Split Dual-Agent View'}
            aria-pressed={splitOpen}
            onClick={() => {
              const next = !splitOpen;
              setSplitOpen(next);
              if (next) closeDrawer();
            }}
          >
            <Columns2 size={14} aria-hidden="true" />
            <span>Split</span>
          </button>
        )}
        {isSplitChild && onCloseSplit ? (
          <button
            type="button"
            className="nx-split-chat-btn"
            aria-label="Close split pane"
            title="Close split pane"
            onClick={onCloseSplit}
          >
            <X size={14} aria-hidden="true" />
          </button>
        ) : (
          <>
            {leftControl}{rightControl}
            <PanelActions label="View" sidebar={toggleRight} sideOpen={rightOpen} setup={openSetup}
              context={state.sessionId ? () => setContextOpen(true) : undefined}
              review={state.sessionId ? () => setReviewOpen(true) : undefined}
              tasks={() => setTasksOpen(true)} pending={!!state.pending} attention={!!state.openRequest}/>
          </>
        )}
      </div>
      <ContextMeter state={state} controller={controller} disabled={offline} open={contextOpen}
        setOpen={setContextOpen} onOpenRewind={() => setRewindOpen(true)} />
    </header>
  </>;
}
