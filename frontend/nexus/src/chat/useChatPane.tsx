import { useContext, useEffect, useMemo, useRef, useState } from 'react';
import { View } from '../layout-editor/PanelActions.tsx';
import { chooseSecondarySession, savedSecondarySession } from './splitSession.ts';
import { onArchiveChange } from '../gateway/rosterClient.ts';
import { openChatTabs } from './openChatTabs.ts';
import {FooterIcon} from '../status/FooterIcon.tsx';
import { usePaneController } from './usePaneController.ts';
import { installShortcuts } from './shortcuts.ts';
import { buildLivePlan, inferPopOutTarget } from './live-plan.ts';
import { composerDraftStore } from './composer-store.ts';
import type { SessionDiffInfo } from '../gateway/index.ts';
import type { ChatModuleProps } from './index.tsx';
import { useChatActivity } from './useChatActivity.ts';
import { useChatGroup } from './ChatGroup.tsx';
import { useChatServices } from './useChatServices.ts';
import { useChatSetup } from './useChatSetup.ts';

export function useChatPane({ gateway: hostGateway, initialSessionId, controller: provided, shortcuts = 'document', onReady, name = 'Jaeger', suggestions = [], simple, estopActive = false, startBlank, onRoutines, onTogglePane, onSessionChange, chatRequest, tourRequest, onOpenLayouts, onOpenSettings, isSplitChild = false, onCloseSplit }: ChatModuleProps) {
  const initialRequest = useRef(chatRequest);
  const { controller, state, gateway, ready } = usePaneController(hostGateway, {
    initialSessionId, secondary: isSplitChild, startBlank: !!initialRequest.current || startBlank,
  }, provided, onReady);
  useEffect(() => onArchiveChange((id, archived) => {
    if (archived) void controller.removeFromActiveList(id);
    else void controller.refreshSessions();
  }), [controller]);
  const [drawer, setDrawer] = useState<'chats'|'agent'|'tour'|'files'|'setup'|null>(null);
  useEffect(()=>{if(tourRequest)setDrawer('tour');},[tourRequest]);
  const closeDrawer = () => setDrawer(null);
  const [help, setHelp] = useState(false);
  const services = useChatServices(controller, state);
  const { activeSubagents } = services;
  const group = useChatGroup(controller, state, name);
  const setup = useChatSetup(gateway, state, setDrawer);
  const [rewindOpen, setRewindOpen] = useState(false);

  // Measure the floating composer dock height so transcript bottom padding always clears the
  // composer + live plan bar when scrolled all the way to the bottom.
  useEffect(() => {
    const main = root.current;
    if (!main || typeof ResizeObserver === 'undefined') return;
    const composerEl = main.querySelector<HTMLElement>('.nx-chat-composer');
    if (!composerEl) return;
    const syncClearance = () => {
      const h = Math.ceil(composerEl.getBoundingClientRect().height);
      if (h > 0) main.style.setProperty('--nx-composer-clearance', `${h}px`);
    };
    syncClearance();
    const ro = new ResizeObserver(syncClearance);
    ro.observe(composerEl);
    return () => { ro.disconnect(); };
  }, [ready]);
  const [rewindCheckpointId, setRewindCheckpointId] = useState<string>('');
  const [contextOpen, setContextOpen] = useState(false);
  const [reviewOpen, setReviewOpen] = useState(false);
  const [tasksOpen, setTasksOpen] = useState(false);
  const view = useContext(View);
  const [localSplit, setLocalSplit] = useState(false);
  const splitOpen = !isSplitChild && !!gateway.createSessionClient && (view?.splitOpen ?? localSplit);
  const setSplitOpen = view?.setSplitOpen ?? setLocalSplit;
  const [coverWorkspaceOpen, setCoverWorkspaceOpen] = useState(false);
  const [diff, setSessionDiff] = useState<SessionDiffInfo | null>(null);
  const sessionDiff = diff?.sessionId === state.sessionId ? diff : null;
  const modelPicker = useRef<(() => void) | null>(null);
  const composer = useRef<HTMLTextAreaElement>(null);
  const openSetup = () => setDrawer('setup');
  function suggest(text: string) {
    composerDraftStore.update(state.sessionId, draft => {
      const next = draft.text ? draft.text + '\n' + text : text;
      return { ...draft, text: next, selectionStart: next.length, selectionEnd: next.length };
    });
    closeDrawer();
    requestAnimationFrame(() => composer.current?.focus({ preventScroll: true }));
  }
  const root = useRef<HTMLElement>(null);

  useEffect(()=>{
    if(!chatRequest)return;
    closeDrawer();
    if(chatRequest.sid)void controller.selectSession(chatRequest.sid);
    else void controller.newSession();
  },[chatRequest,controller]);
  const helpOpen = useRefValue(help);
  const reviewOpenRef = useRefValue(reviewOpen);
  const tasksOpenRef = useRefValue(tasksOpen);

  // Keyboard shortcuts: new chat, focus the composer, stop a streaming reply, show help.
  useEffect(() => {
    if (shortcuts === 'none') return;
    const handlers = {
      'new-chat': () => void controller.newSession(),
      'focus-composer': () => root.current?.querySelector<HTMLTextAreaElement>('textarea.nx-chat-input')?.focus(),
      'toggle-help': () => setHelp((h) => !h),
      'toggle-review': () => setReviewOpen((r) => !r),
      'toggle-tasks': () => setTasksOpen((t) => !t),
      stop: () => (tasksOpenRef.current ? setTasksOpen(false) : reviewOpenRef.current ? setReviewOpen(false) : helpOpen.current ? setHelp(false) : void controller.stop()),
    };
    const target = shortcuts === 'document' && !splitOpen ? document : root.current;
    if (!target) return;
    return installShortcuts(target as unknown as Parameters<typeof installShortcuts>[0], handlers);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [controller, shortcuts, splitOpen]);

  const leftOpen=!!view?.rail||drawer==='chats';
  const overlayRight=!simple&&!view?.wide&&!view?.sideOpen;
  const rightOpen=drawer==='files'||drawer==='agent'||!!view?.sideOpen||!!view?.overviewOpen;
  function toggleLeft(){
    if(view?.wide || view?.rail){closeDrawer();view.toggleRail();}
    else setDrawer(old=>old==='chats'?null:'chats');
  }
  function toggleRight(){
    if(!view){setDrawer(old=>old==='agent'?null:'agent');return;}
    if(view.wide || window.innerWidth >= 760){
      closeDrawer();
      if(simple) view.toggleOverview();
      else view.sidebar();
      return;
    }
    if(overlayRight)setDrawer(old=>old==='files'?null:'files');
    else setDrawer(old=>old==='agent'?null:'agent');
  }
  const request=useRef(view?.chatToggle);
  useEffect(()=>{
    if(!isSplitChild && request.current!==view?.chatToggle){request.current=view?.chatToggle;toggleLeft();}
  },[view?.chatToggle]);
  useEffect(()=>{if(view?.wide&&(drawer==='chats'||drawer==='files'))closeDrawer();},[view?.wide]);
  const leftControl=<button className="nx-open-rail" aria-label={leftOpen?'Hide chat list':'Open chat list'} title={leftOpen?'Hide chat list':'Show chat list'} aria-expanded={leftOpen} onClick={toggleLeft}>
    <FooterIcon name={leftOpen?'arrow-bar-left':'arrow-bar-right'}/></button>;
  const rightControl=<button className="nx-side-toggle" aria-label={rightOpen?'Hide right sidebar':'Show right sidebar'} title={rightOpen?'Hide right sidebar':'Show right sidebar'} aria-pressed={rightOpen} onClick={toggleRight}><FooterIcon name="sidebar-right"/></button>;
  useEffect(()=>onSessionChange?.(state.sessionId ?? null),[state.sessionId,onSessionChange]);
  const offline = state.connection !== 'open' || state.healthFailed;
  const empty = state.rows.length === 0 && !state.pending;
  const showWelcome = !state.sessionId && empty && !state.loadingHistory && activeSubagents.length === 0;
  useEffect(() => {
    if (!showWelcome || offline || !state.sessionsLoaded || !matchMedia('(pointer: fine)').matches) return;
    const focused = document.activeElement;
    if (focused !== document.body && !focused?.closest('.nx-session-tab-new')) return;
    composer.current?.focus({ preventScroll: true });
  }, [showWelcome, offline, state.sessionsLoaded, state.sessionId]);
  const status = state.pending
    ? state.pending.answer || state.pending.reasoning || state.pending.tools.length ? 'Responding' : 'Thinking'
    : offline ? 'Offline' : state.turnState && state.turnState !== 'idle' ? state.turnState : 'Ready';

  const railOverlay = drawer === 'chats';
  // Refresh real workspace diff / checkpoint evidence for the active session when settled
  useEffect(() => {
    const sid = state.sessionId;
    if (!sid || state.pending) return;
    let alive = true;
    void controller.getSessionDiff(sid).then((info) => {
      if (alive) setSessionDiff(info);
    }).catch(() => {
      if (alive) setSessionDiff(null);
    });
    return () => { alive = false; };
  }, [controller, state.sessionId, state.pending, state.rows.length]);

  const livePlan = useMemo(
    () => buildLivePlan(state, activeSubagents),
    [state.pending, state.turnState, state.todoSteps, state.todoRequestId, activeSubagents],
  );

  useEffect(() => {
    if (isSplitChild) return;
    const count = sessionDiff?.changedFiles?.length ?? 0;
    window.dispatchEvent(new CustomEvent('jaeger:session-diff-count', { detail: { count } }));
  }, [sessionDiff, isSplitChild]);

  useEffect(() => {
    if (isSplitChild) return;
    const onCoverAction = (e: Event) => {
      const action = (e as CustomEvent<{ action?: string }>).detail?.action;
      if (action === 'review') {
        setReviewOpen(true);
      } else if (action === 'workspace-sheet') {
        setCoverWorkspaceOpen((prev) => !prev);
      }
    };
    window.addEventListener('jaeger:cover-rail-action', onCoverAction);
    return () => window.removeEventListener('jaeger:cover-rail-action', onCoverAction);
  }, [isSplitChild]);

  const splitSecondarySessionId = useMemo(() => {
    if (!splitOpen || isSplitChild) return undefined;
    return chooseSecondarySession(state.sessionId, state.sessions, openChatTabs.snapshot(), savedSecondarySession());
  }, [splitOpen, isSplitChild, state.sessionId, state.sessions]);

  useChatActivity(controller, state, group.activeSessionTitle, livePlan, isSplitChild);
  const handleOpenReview = () => {
    if (!isSplitChild && view?.openPanel && view.wide) {
      view.openPanel('review');
    } else {
      setReviewOpen(true);
    }
  };

  const handlePopOutCode = (lang: string, code: string) => {
    const target = inferPopOutTarget(lang, code);
    if (!isSplitChild && view?.openPanel) {
      view.openPanel(target.panel, target.revealPath);
      return;
    }
    if (target.panel === 'review') setReviewOpen(true);
    else setDrawer('files');
  };

  const items = state.rows.flatMap(row => row.kind==='message' ? row.images ?? [] : []);

  return {
    controller, state, gateway, ready, root, composer, name, simple, status, offline, empty, showWelcome,
    view, drawer, setDrawer, closeDrawer, suggest, openSetup, railOverlay, initialRequest,
    help, setHelp, rewindOpen, setRewindOpen, rewindCheckpointId, setRewindCheckpointId,
    tasksOpen, setTasksOpen, reviewOpen, setReviewOpen, contextOpen, setContextOpen,
    modelPicker, coverWorkspaceOpen, setCoverWorkspaceOpen, sessionDiff, setSessionDiff,
    splitOpen, setSplitOpen, splitSecondarySessionId, isSplitChild, onCloseSplit,
    leftOpen, rightOpen, toggleLeft, toggleRight, leftControl, rightControl,
    handleOpenReview, handlePopOutCode, livePlan, services, group, setup,
    items, suggestions, onRoutines, onOpenSettings, onOpenLayouts, onTogglePane, startBlank, estopActive,
  };
}
export type ChatPane = ReturnType<typeof useChatPane>;
/** The latest value of a frequently changing prop, readable from a stable callback. */
function useRefValue<T>(value: T): { current: T } {
  const ref = useMemo(() => ({ current: value }), []);
  ref.current = value;
  return ref;
}
