import { Intelligence } from '../Intelligence.tsx';
import { Drawer, Routines } from './AgentPanel.tsx';
// Nexus chat as a standalone module. The host mounts <ChatModule gateway={Gateway} initialSessionId? /> or calls mountChat().
// Everything the screen knows comes from one ChatController, which is the only code in this module that touches the gateway.
import { useEffect, useMemo, useRef, useSyncExternalStore, useState } from 'react';
import { createRoot } from 'react-dom/client';
import {createPortal} from 'react-dom';
import {useContext} from 'react';
import { PanelActions, View } from '../layout-editor/PanelActions.tsx';
import { ChatTabs } from './ChatTabs.tsx';
import {FooterIcon} from '../status/FooterIcon.tsx';
import {EdgeSheet} from './EdgeSheet.tsx';
import {WorkspaceTool} from '../layout-editor/Tools.tsx';
import type { Gateway } from '../gateway/index.ts';
import { ChatController } from './controller.ts';
import { installShortcuts, matchShortcut } from './shortcuts.ts';
import { Composer, currentModel } from './Composer.tsx';
import { ConversationRail } from './ConversationRail.tsx';
import { OfflineBanner } from './OfflineBanner.tsx';
import { ShortcutHelp } from './ShortcutHelp.tsx';
import type { SubagentRun } from '../gateway/types.ts';
import { selectActiveSubagents } from './handoffs.ts';
import { Transcript } from './Transcript.tsx';
import { Welcome } from './Welcome.tsx';
import type { ChatState } from './state.ts';
import './chat.css';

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
};

export function ChatModule({ gateway, initialSessionId, controller: provided, shortcuts = 'document', onReady, name = 'Jaeger', suggestions = [], simple, startBlank, onRoutines, onTogglePane, onSessionChange, chatRequest, tourRequest, onOpenLayouts }: ChatModuleProps) {
  const initialRequest=useRef(chatRequest);
  const [created] = useState(() => provided ?? new ChatController(gateway, { initialSessionId, startBlank:initialRequest.current?true:startBlank }));
  const controller = created;
  const state = useSyncExternalStore(controller.subscribe, controller.getState, controller.getState);
  const [drawer, setDrawer] = useState<'chats'|'agent'|'tour'|'files'|null>(null);
  useEffect(()=>{if(tourRequest)setDrawer('tour');},[tourRequest]);
  const closeDrawer = () => setDrawer(null);
  const [help, setHelp] = useState(false);
  const [activeSubagents, setActiveSubagents] = useState<SubagentRun[]>([]);
  useEffect(() => {
    const listFn = controller.gateway.listSubagents;
    if (!listFn) return;
    let alive = true;
    const poll = () => {
      void listFn().then((runs) => {
        if (alive) setActiveSubagents(selectActiveSubagents(runs));
      }).catch(() => {});
    };
    poll();
    const timer = setInterval(poll, 5000);
    return () => { alive = false; clearInterval(timer); };
  }, [controller]);
  const stopSubagent = (agentId: string) => {
    const stopFn = controller.gateway.stopSubagent;
    if (!stopFn) return;
    void stopFn(agentId).then(() => {
      setActiveSubagents((prev) => prev.filter((s) => s.agentId !== agentId));
    }).catch(() => {});
  };
  const [welcomeKey, setWelcomeKey] = useState(0);
  const root = useRef<HTMLElement>(null);

  // Start once; stop listening when unmounted.
  useEffect(() => {
    let alive = true;
    void controller.start().then(() => { if (alive) onReady?.(controller); });
    return () => { alive = false; void controller.dispose(); };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [controller]);

  useEffect(()=>{
    if(!chatRequest||controller.getState().pending)return;
    closeDrawer();
    if(chatRequest.sid)void controller.selectSession(chatRequest.sid);
    else void controller.newSession();
  },[chatRequest,controller]);
  const helpOpen = useRefValue(help);

  // Keyboard shortcuts: new chat, focus the composer, stop a streaming reply, show help.
  useEffect(() => {
    if (shortcuts === 'none') return;
    const handlers = {
      'new-chat': () => void controller.newSession(),
      'focus-composer': () => root.current?.querySelector<HTMLTextAreaElement>('textarea.nx-chat-input')?.focus(),
      'toggle-help': () => setHelp((h) => !h),
      stop: () => (helpOpen.current ? setHelp(false) : void controller.stop()),
    };
    const target = shortcuts === 'document' ? document : root.current;
    if (!target) return;
    return installShortcuts(target as unknown as Parameters<typeof installShortcuts>[0], handlers);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [controller, shortcuts]);

  const view = useContext(View);
  const leftOpen=!!view?.rail||drawer==='chats';
  const overlayRight=!simple&&!view?.wide&&!view?.sideOpen;
  const rightOpen=drawer==='files'||drawer==='agent'||!!view?.sideOpen||!!view?.overviewOpen;
  function toggleLeft(){
    if(view?.wide){closeDrawer();view.toggleRail();}
    else setDrawer(old=>old==='chats'?null:'chats');
  }
  function toggleRight(){
    if(!view){setDrawer(old=>old==='agent'?null:'agent');return;}
    if(simple){
      if(view.wide || window.innerWidth >= 960){closeDrawer();view.toggleOverview();}
      else setDrawer(old=>old==='agent'?null:'agent');
      return;
    }
    if(overlayRight)setDrawer(old=>old==='files'?null:'files');
    else {closeDrawer();view.sidebar();}
  }
  const request=useRef(view?.chatToggle);
  useEffect(()=>{
    if(request.current!==view?.chatToggle){request.current=view?.chatToggle;toggleLeft();}
  },[view?.chatToggle]);
  useEffect(()=>{if(view?.wide&&(drawer==='chats'||drawer==='files'))closeDrawer();},[view?.wide]);
  const leftControl=<button className="nx-open-rail" aria-label={leftOpen?'Hide chat list':'Open chat list'} title={leftOpen?'Hide chat list':'Show chat list'} aria-expanded={leftOpen} onClick={toggleLeft}>
    <FooterIcon name={leftOpen?'arrow-bar-left':'arrow-bar-right'}/></button>;
  const rightControl=<button className="nx-side-toggle" aria-label={rightOpen?'Hide Overview sidebar':'Show Overview sidebar'} title={rightOpen?'Hide Overview sidebar':'Show Overview sidebar'} aria-pressed={rightOpen} onClick={toggleRight}><FooterIcon name="sidebar-right"/></button>;
  useEffect(()=>onSessionChange?.(state.sessionId ?? null),[state.sessionId,onSessionChange]);
  const offline = state.connection !== 'open' || state.healthFailed;
  const empty = state.rows.length === 0 && !state.pending;
  const status = state.pending
    ? state.pending.answer || state.pending.reasoning || state.pending.tools.length ? 'Responding' : 'Thinking'
    : offline ? 'Offline' : state.turnState && state.turnState !== 'idle' ? state.turnState : 'Ready';

  // Single persistent ConversationRail instance (Spec §D.3): placed via CSS as docked column or overlay drawer, never rendered twice.
  const railOverlay = drawer === 'chats';
  const railNode = (
      <ConversationRail api={controller.gateway.navigation} onDetails={()=>setDrawer('agent')}
        onStart={async(ids,title)=>{await controller.startWithAgent(ids,title);if(railOverlay)closeDrawer();}}
        connection={state.connection}
        agentName={name}
        sessions={state.sessions}
        selectedId={state.sessionId}
        loaded={state.sessionsLoaded}
        onNew={async () => { if (await controller.newSession() && railOverlay) closeDrawer(); }}
        onSelect={(id) => { void controller.selectSession(id); if(railOverlay) closeDrawer(); }}
        onSearchMessages={(query) => controller.searchChats(query)}
        onRename={(id, title) => void controller.renameSession(id, title)}
        onDelete={(id) => void controller.deleteSession(id)}
      />
  );
  const items = state.rows.flatMap(row => row.kind==='message' ? row.images ?? [] : []);
  return (
    <div className="nx-chat" data-simple={!!simple} data-rail-open={railOverlay} data-nx-chat-session={state.sessionId ?? undefined} data-nx-chat-state={status}>
      {railOverlay && <button type="button" className="nx-chat-rail-shade" aria-label="Close chat list" onClick={closeDrawer} />}
      {view?.sessions ? createPortal(railNode, view.sessions) : <div className="nx-chat-rail-host" data-open={railOverlay}>{railNode}</div>}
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
          {empty && <button onClick={()=>{closeDrawer();setWelcomeKey(k=>k+1);}}>Show welcome suggestions</button>}
          {!simple && <button onClick={()=>{closeDrawer();onTogglePane?.();}}>Toggle browser</button>}
        </div>
      </Drawer>}
      <main className={`nx-chat-main${empty ? ' nx-chat-main-empty' : ''}`} data-empty={empty || undefined} ref={root}>
        <header className="nx-chat-bar" data-window-drag="">
          <ChatTabs state={state} controller={controller} chats={()=>{if(!leftOpen)toggleLeft();}} agent={toggleRight}/>
          <div data-slot="portal-chat-bar-tools">
            {leftControl}{rightControl}
            <PanelActions sidebar={toggleRight} sideOpen={rightOpen}/>
          </div>
        </header>
        {!empty && (
          <div className="nx-chat-agent-pill-wrap">
            <button type="button" className="nx-chat-agent-pill" onClick={toggleRight} title="Toggle agent Overview">
              <img src="jaeger-mark.svg" alt="" width={18} height={18} />
              <span>{name}</span>
            </button>
          </div>
        )}
        <OfflineBanner state={state} onReconnect={() => void controller.reconnect()} />
        {empty && activeSubagents.length === 0 ? <Welcome setup={<Intelligence gateway={gateway} onStart={text => { if (!offline) void controller.send(text); }} />} onTour={()=>setDrawer('tour')} name={name} suggestions={suggestions} onSuggestion={(text) => { if (!offline) void controller.send(text); }} resetKey={welcomeKey} /> : (
          <Transcript state={state} activeSubagents={activeSubagents} onStopSubagent={stopSubagent} onRetry={(rowId) => void controller.retry(rowId)} onRespond={(requestId, decision, value) => void controller.respond(requestId, decision, value)} />
        )}
        <Composer simple={simple} api={controller.gateway.composer} onRefresh={()=>controller.refreshModels(true)} onDefault={()=>controller.followDefault()}
          state={state}
          disabled={offline}
          onSend={(text, images) => controller.send(text, images)}
          onStop={() => void controller.stop()}
          onPickModel={(id) => controller.setPrimary(id).then(r=>!!r&&(r.primary===id||(id==='auto'&&!r.primaryPinned)))}
          onOpenModels={() => controller.models()}
                  onSetEffort={(effort) => controller.setEffort(effort)}
        />
      </main>
      <ShortcutHelp open={help} onClose={() => setHelp(false)} />
    </div>
  );
}

/** The latest value of a frequently changing prop, readable from a stable callback. */
function useRefValue<T>(value: T): { current: T } {
  const ref = useMemo(() => ({ current: value }), []);
  ref.current = value;
  return ref;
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