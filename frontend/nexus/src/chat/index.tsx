import { Intelligence } from '../Intelligence.tsx';
import { Drawer, Routines } from './AgentPanel.tsx';
// Nexus chat as a standalone module. The host mounts <ChatModule gateway={Gateway} initialSessionId? /> or calls mountChat().
// Everything the screen knows comes from one ChatController, which is the only code in this module that touches the gateway.
import { useEffect, useMemo, useRef, useSyncExternalStore, useState } from 'react';
import { createRoot } from 'react-dom/client';
import {createPortal} from 'react-dom';
import {useContext} from 'react';
import { PanelActions, View } from '../layout-editor/PanelActions.tsx';
import { Columns2, Folder, X } from 'lucide-react';
import { ChatTabs } from './ChatTabs.tsx';
import { openChatTabs } from './openChatTabs.ts';
import {FooterIcon} from '../status/FooterIcon.tsx';
import {EdgeSheet} from './EdgeSheet.tsx';
import {WorkspaceTool} from '../layout-editor/Tools.tsx';
import type { Gateway } from '../gateway/index.ts';
import { ChatController } from './controller.ts';
import { installShortcuts, matchShortcut } from './shortcuts.ts';
import { Composer, currentModel } from './Composer.tsx';
import { ConversationDetails } from './ConversationDetails.tsx';
import { ConversationRail } from './ConversationRail.tsx';
import { WorkspaceWorktreeBar } from './WorkspaceWorktreeBar.tsx';
import { useLiveWorkFeed } from '../work/useLiveWorkFeed.ts';
import { railActivity } from './rail-helpers.ts';
import { OfflineBanner } from './OfflineBanner.tsx';
import { ShortcutHelp } from './ShortcutHelp.tsx';
import type { SlashCommandSpec, SlashSkillEntry, SubagentRun, WorkPlanProposal } from '../gateway/types.ts';
import { selectActiveSubagents, sessionWorkers, workerKeys } from './handoffs.ts';
import { ContextMeter } from './ContextMeter.tsx';
import { LivePlanBar } from './LivePlanBar.tsx';
import { buildLivePlan, inferPopOutTarget } from './live-plan.ts';
import { RewindDialog } from './RewindDialog.tsx';
import { ReviewPane } from './ReviewPane.tsx';
import { TaskRoster } from './TaskRoster.tsx';
import { Transcript, type ReplyTargetInfo } from './Transcript.tsx';
import { GroupRoomBar, GroupSettingsDrawer } from './GroupRoomControls.tsx';
import type { NavigationAgent } from '../gateway/types.ts';
import { Welcome, WelcomeOptions } from './Welcome.tsx';
import { composerDraftStore } from './composer-store.ts';
import { notifyIOS, syncIOSHandoff, syncIOSLiveActivity, triggerIOSHaptic } from '../shell/iosBridge.ts';
import { SetupChecklist } from './SetupChecklist.tsx';
import {
  SETUP_CHECKLIST_DISMISSED_KEY,
  SETUP_CHECKLIST_RESET_EVENT,
  areRequiredStepsDone,
  buildSetupSteps,
  dismissSetupChecklist,
  isSetupChecklistDismissed,
  observeChatStateSignals,
  readObservedSetupSignals,
  recordObservedSetupSignals,
  shouldShowSetupChecklist,
  type ObservedSetupSignals,
} from './setup-checklist-model.ts';
import type { OnboardingStatus, SessionDiffInfo } from '../gateway/index.ts';
import type { ChatState } from './state.ts';
import './chat.css';
// Load the optional transcript styling when supplied by the host checkout.
import.meta.glob('./conversation.css', { eager: true });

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

export function ChatModule({ gateway, initialSessionId, controller: provided, shortcuts = 'document', onReady, name = 'Jaeger', suggestions = [], simple, estopActive = false, startBlank, onRoutines, onTogglePane, onSessionChange, chatRequest, tourRequest, onOpenLayouts, onOpenSettings, isSplitChild = false, onCloseSplit }: ChatModuleProps) {
  const initialRequest=useRef(chatRequest);
  const [created] = useState(() => provided ?? new ChatController(gateway, { initialSessionId, startBlank:initialRequest.current?true:startBlank }));
  const controller = created;
  const state = useSyncExternalStore(controller.subscribe, controller.getState, controller.getState);
  const [drawer, setDrawer] = useState<'chats'|'agent'|'tour'|'files'|'setup'|null>(null);
  useEffect(()=>{if(tourRequest)setDrawer('tour');},[tourRequest]);
  const closeDrawer = () => setDrawer(null);
  const [help, setHelp] = useState(false);
  const [machineName, setMachineName] = useState<string | undefined>(undefined);
  const [idleHideHours, setIdleHideHours] = useState<number>(24);
  const [workers, setActiveSubagents] = useState<SubagentRun[]>([]);
  const activeSubagents = useMemo(() => sessionWorkers(workers, state.sessionId), [workers, state.sessionId]);
  const [slashCommands, setSlashCommands] = useState<SlashCommandSpec[]>([]);
  const [slashSkills, setSlashSkills] = useState<SlashSkillEntry[]>([]);
  const [workPlans, setWorkPlans] = useState<WorkPlanProposal[]>([]);
  const [planBusy, setPlanBusy] = useState(false);

  // Load canonical slash commands & discovered skills once when connected.
  useEffect(() => {
    if (state.connection !== 'open') return;
    let alive = true;
    if (gateway.listSlashCommands) {
      void gateway.listSlashCommands().then((items) => {
        if (alive) setSlashCommands(items);
      }).catch((err) => {
        console.warn('[nexus] Failed to load slash commands from gateway:', err);
      });
    }
    const listSkills = gateway.listSkillCommands;
    if (listSkills) {
      void listSkills().then((items) => {
        if (alive) setSlashSkills(items);
      }).catch((err) => {
        console.warn('[nexus] Failed to load skill commands from gateway:', err);
      });
    }
    return () => { alive = false; };
  }, [gateway, state.connection]);

  // Poll/refresh proposed work plans so `/plan <task>` surfaces a one-click Proceed card immediately.
  useEffect(() => {
    const listPlans = gateway.listWorkPlans;
    if (!listPlans || state.connection !== 'open') return;
    let alive = true;
    const refresh = () => {
      void listPlans().then((items) => {
        if (alive) setWorkPlans(items);
      }).catch(() => {});
    };
    refresh();
    const timer = setInterval(refresh, 6000);
    return () => { alive = false; clearInterval(timer); };
  }, [gateway, state.connection, state.pending, state.sessionId]);

  const proposedPlan = useMemo(() => {
    const suggested = workPlans.filter((p) => p.state === 'suggested');
    if (suggested.length === 0) return null;
    const forSession = suggested.find((p) => p.sessionId && p.sessionId === state.sessionId);
    return forSession ?? suggested[0];
  }, [workPlans, state.sessionId]);

  const handleMovePlan = (planId: string, move: 'run' | 'dismiss') => {
    const moveFn = gateway.moveWorkPlan;
    if (!moveFn || planBusy) return;
    setPlanBusy(true);
    void moveFn(planId, move).then(() => {
      setWorkPlans((prev) => prev.filter((p) => p.id !== planId));
    }).catch(() => {}).finally(() => {
      setPlanBusy(false);
    });
  };

  // Fetch host machine name once when connected
  useEffect(() => {
    if (state.connection !== 'open' && machineName) return;
    let alive = true;
    void gateway.health().then((h) => {
      if (!alive) return;
      const raw = (h as { machineName?: string }).machineName;
      if (typeof raw === 'string' && raw.trim()) {
        setMachineName(raw.trim());
      }
    }).catch(() => {});
    return () => { alive = false; };
  }, [gateway, state.connection]);

  // Read idle_hide_hours from sessions settings and refresh on nexus-settings-updated
  useEffect(() => {
    const readSettings = gateway.settings?.read;
    if (!readSettings) return;
    let alive = true;
    const loadIdleHide = () => {
      void readSettings('sessions').then((res) => {
        if (!alive || !res) return;
        const val = (res as { idle_hide_hours?: unknown }).idle_hide_hours;
        if (typeof val === 'number' && Number.isFinite(val) && val >= 0) {
          setIdleHideHours(val);
        }
      }).catch(() => {});
    };
    loadIdleHide();
    const onSettingsUpdated = () => loadIdleHide();
    window.addEventListener('nexus-settings-updated', onSettingsUpdated);
    return () => {
      alive = false;
      window.removeEventListener('nexus-settings-updated', onSettingsUpdated);
    };
  }, [gateway, state.connection]);
  useEffect(() => {
    const listFn = controller.gateway.listSubagents;
    if (!listFn) return;
    let alive = true;
    let revision = 0;
    const poll = () => {
      const ticket = ++revision;
      void listFn().then((runs) => {
        if (alive && ticket === revision) setActiveSubagents(selectActiveSubagents(runs));
      }).catch(() => { if (alive && ticket === revision) setActiveSubagents([]); });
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
  }, []);
  const [rewindCheckpointId, setRewindCheckpointId] = useState<string>('');
  const [contextOpen, setContextOpen] = useState(false);
  const [reviewOpen, setReviewOpen] = useState(false);
  const [tasksOpen, setTasksOpen] = useState(false);
  const [splitOpen, setSplitOpen] = useState(false);
  const [coverWorkspaceOpen, setCoverWorkspaceOpen] = useState(false);
  const [sessionDiff, setSessionDiff] = useState<SessionDiffInfo | null>(null);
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
  const [onboarding, setOnboarding] = useState<OnboardingStatus | null>(null);
  const [setupDismissed, setSetupDismissed] = useState<boolean>(() => isSetupChecklistDismissed());
  const [observedSetup, setObservedSetup] = useState<ObservedSetupSignals>(() => readObservedSetupSignals());
  const autoCompletedRef = useRef(false);
  const root = useRef<HTMLElement>(null);

  // Start once; stop listening when unmounted.
  useEffect(() => {
    let alive = true;
    void controller.start().then(() => { if (alive) onReady?.(controller); });
    return () => { alive = false; void controller.dispose(); };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [controller]);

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
    if(request.current!==view?.chatToggle){request.current=view?.chatToggle;toggleLeft();}
  },[view?.chatToggle]);
  useEffect(()=>{if(view?.wide&&(drawer==='chats'||drawer==='files'))closeDrawer();},[view?.wide]);
  const leftControl=<button className="nx-open-rail" aria-label={leftOpen?'Hide chat list':'Open chat list'} title={leftOpen?'Hide chat list':'Show chat list'} aria-expanded={leftOpen} onClick={toggleLeft}>
    <FooterIcon name={leftOpen?'arrow-bar-left':'arrow-bar-right'}/></button>;
  const rightControl=<button className="nx-side-toggle" aria-label={rightOpen?'Hide Overview sidebar':'Show Overview sidebar'} title={rightOpen?'Hide Overview sidebar':'Show Overview sidebar'} aria-pressed={rightOpen} onClick={toggleRight}><FooterIcon name="sidebar-right"/></button>;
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

  // A hidden dock cannot host the narrow drawer. Mount only one conversation list at a time.
  const railOverlay = drawer === 'chats';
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
          dismiss={closeDrawer} context={() => { closeDrawer(); setContextOpen(true); }} />} api={controller.gateway.navigation} onDetails={()=>setDrawer('agent')}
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
        onLoadArchived={() => controller.listArchivedSessions()}
      />
  );
  // P2-3: load onboarding status and re-check when connection opens or routing/sessions update.
  useEffect(() => {
    if (!gateway.getOnboardingStatus) return;
    if (onboarding?.completed) return;
    let alive = true;
    void gateway.getOnboardingStatus().then((status) => {
      if (alive) setOnboarding(status);
    }).catch(() => { /* gateway unavailable; fall back to Welcome */ });
    return () => { alive = false; };
  }, [gateway, state.connection, state.routing?.primary, state.rows.length, onboarding?.completed]);

  // P2-3: observe real chat actions (first message, first tool call) and persist per browser.
  useEffect(() => {
    const live = observeChatStateSignals(state);
    if (
      (live.hasSentMessage && !observedSetup.hasSentMessage) ||
      (live.hasReviewedTool && !observedSetup.hasReviewedTool)
    ) {
      setObservedSetup(recordObservedSetupSignals(live));
    }
  }, [state.rows, state.pending, state.sessions, observedSetup.hasSentMessage, observedSetup.hasReviewedTool]);

  // P2-3: listen for Settings -> Advanced "Run setup again" reset events or storage changes.
  useEffect(() => {
    const onReset = () => {
      setSetupDismissed(false);
      setDrawer('setup');
      autoCompletedRef.current = false;
      if (gateway.getOnboardingStatus) {
        void gateway.getOnboardingStatus().then((status) => setOnboarding(status)).catch(() => {});
      }
    };
    const onStorage = (e: StorageEvent) => {
      if (e.key === SETUP_CHECKLIST_DISMISSED_KEY) {
        setSetupDismissed(isSetupChecklistDismissed());
      }
    };
    window.addEventListener(SETUP_CHECKLIST_RESET_EVENT, onReset);
    window.addEventListener('storage', onStorage);
    return () => {
      window.removeEventListener(SETUP_CHECKLIST_RESET_EVENT, onReset);
      window.removeEventListener('storage', onStorage);
    };
  }, [gateway]);

  const setupSteps = useMemo(
    () =>
      buildSetupSteps({
        onboarding,
        routingPrimary: state.routing?.primary ?? null,
        hasSentMessage: observedSetup.hasSentMessage,
        hasReviewedTool: observedSetup.hasReviewedTool,
      }),
    [onboarding, state.routing?.primary, observedSetup.hasSentMessage, observedSetup.hasReviewedTool],
  );
  const showSetup = shouldShowSetupChecklist(onboarding, setupDismissed);

  // P2-3: auto-complete onboarding once every required step is observed complete.
  useEffect(() => {
    if (!onboarding || onboarding.completed || autoCompletedRef.current) return;
    if (!gateway.completeOnboarding || !areRequiredStepsDone(setupSteps)) return;
    autoCompletedRef.current = true;
    void gateway.completeOnboarding({}).then((next) => setOnboarding(next)).catch(() => {
      autoCompletedRef.current = false;
    });
  }, [gateway, onboarding, setupSteps]);

  const handleCompleteSetup = async () => {
    if (!gateway.completeOnboarding) {
      dismissSetupChecklist();
      setSetupDismissed(true);
      return;
    }
    const next = await gateway.completeOnboarding({});
    setOnboarding(next);
  };

  const handleDismissSetup = () => {
    dismissSetupChecklist();
    setSetupDismissed(true);
  };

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

  // Sync active session to Apple Handoff (iPhone/iPad -> Mac)
  const activeSession = useMemo(
    () => state.sessions.find((s) => s.sessionId === state.sessionId) ?? null,
    [state.sessions, state.sessionId],
  );
  const [groupSettingsOpen, setGroupSettingsOpen] = useState(false);
  const [replyTo, setReplyTo] = useState<ReplyTargetInfo | null>(null);
  const [directoryAgents, setDirectoryAgents] = useState<NavigationAgent[]>([]);
  const [groupMemberRows, setGroupMemberRows] = useState<Array<{ id: string; name: string }>>([]);

  const activeGroupId = useMemo(() => {
    if (!activeSession?.isGroup) return '';
    if (activeSession.groupId) return activeSession.groupId;
    if (activeSession.sessionId.startsWith('sess_group_')) return activeSession.sessionId.slice('sess_group_'.length);
    if (activeSession.sessionId.startsWith('group:')) return activeSession.sessionId.slice('group:'.length);
    return '';
  }, [activeSession]);

  const refreshGroupRoomState = useMemo(
    () => () => {
      if (!activeSession?.isGroup) {
        setGroupMemberRows([]);
        return;
      }
      if (gateway.navigation?.agents) {
        void gateway.navigation.agents().then((rows) => {
          if (Array.isArray(rows)) setDirectoryAgents(rows);
        }).catch(() => {});
      }
      if (activeGroupId && gateway.groups) {
        void gateway.groups.getSettings(activeGroupId).then((res) => {
          const rawMembers = Array.isArray((res.group as { members?: unknown }).members)
            ? ((res.group as { members: Array<Record<string, unknown>> }).members)
            : [];
          if (rawMembers.length > 0) {
            setGroupMemberRows(
              rawMembers.map((m) => {
                const mid = String(m.member_id || '');
                const label = mid === 'jaeger' ? (name === 'Jaeger' ? 'Ares' : name) : String(m.display_name || mid);
                return { id: mid, name: label };
              }).filter((m) => Boolean(m.id)),
            );
          }
          void controller.loadGroupSettings(activeGroupId);
        }).catch(() => {});
      }
    },
    [activeSession?.isGroup, activeGroupId, gateway, controller, name],
  );

  useEffect(() => {
    setReplyTo(null);
    setGroupSettingsOpen(false);
    refreshGroupRoomState();
  }, [state.sessionId, refreshGroupRoomState]);

  const effectiveGroupMembers = useMemo(() => {
    if (!activeSession?.isGroup) return [];
    if (groupMemberRows.length > 0) return groupMemberRows;
    const ids = activeSession.agentIds ?? [];
    return ids.map((id) => {
      if (id === 'jaeger') return { id: 'jaeger', name: name === 'Jaeger' ? 'Ares' : name };
      const found = directoryAgents.find((a) => a.id.toLowerCase() === id.toLowerCase());
      return { id, name: found?.callsign || found?.name || id };
    });
  }, [activeSession, groupMemberRows, directoryAgents, name]);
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
    const tabs = openChatTabs.snapshot().filter((id) => id && id !== state.sessionId);
    if (tabs.length > 0) return tabs[0];
    const other = state.sessions.find((s) => s.sessionId !== state.sessionId);
    return other?.sessionId;
  }, [splitOpen, isSplitChild, state.sessionId, state.sessions]);

  useEffect(() => {
    if (state.sessionId && !isSplitChild) {
      syncIOSHandoff(state.sessionId, activeSessionTitle);
    }
  }, [state.sessionId, activeSessionTitle, isSplitChild]);

  // Sync running agent progress & approval requests to iOS Dynamic Island / Lock Screen Live Activity & Widgets
  const liveActivityActiveRef = useRef(false);
  useEffect(() => {
    const sid = state.sessionId || 'default';
    const needsApproval = Boolean(state.openRequest);
    const isRunning = Boolean(state.pending) || Boolean(livePlan && livePlan.steps.some((s) => s.state === 'active'));
    if (needsApproval || isRunning) {
      const doneCount = livePlan ? livePlan.steps.filter((s) => s.state === 'done').length : 0;
      const totalCount = livePlan ? livePlan.steps.length : 0;
      const progress = totalCount > 0 ? doneCount / totalCount : undefined;
      const activeStep = livePlan?.steps.find((s) => s.state === 'active')?.title;
      const stepLabel = needsApproval
        ? `Approval needed: ${state.openRequest?.toolName || 'Action'}`
        : activeStep || (state.pending ? 'Responding…' : 'Working…');
      syncIOSLiveActivity({
        action: liveActivityActiveRef.current ? 'update' : 'start',
        sessionId: sid,
        title: activeSessionTitle,
        step: stepLabel,
        progress,
        needsApproval,
      });
      liveActivityActiveRef.current = true;
      if (needsApproval && typeof document !== 'undefined' && document.hidden) {
        notifyIOS('Jaeger Needs Approval', stepLabel);
      }
    } else if (liveActivityActiveRef.current) {
      liveActivityActiveRef.current = false;
      syncIOSLiveActivity({
        action: 'end',
        sessionId: sid,
        title: activeSessionTitle,
        step: 'Done',
        progress: 1,
        needsApproval: false,
      });
    }
  }, [state.sessionId, state.openRequest, state.pending, livePlan, activeSessionTitle]);

  // Handle Dynamic Island / Lock Screen / Siri "Approve" intent & cellular/Wi-Fi network recovery
  useEffect(() => {
    const onApprovePending = () => {
      if (state.openRequest) {
        void controller.respond(state.openRequest.requestId, 'approve');
      }
    };
    const onNetworkOnline = () => {
      if (state.connection !== 'open') {
        void controller.reconnect();
      }
    };
    window.addEventListener('jaeger:ios-approve-pending', onApprovePending);
    window.addEventListener('jaeger:ios-network-online', onNetworkOnline);
    return () => {
      window.removeEventListener('jaeger:ios-approve-pending', onApprovePending);
      window.removeEventListener('jaeger:ios-network-online', onNetworkOnline);
    };
  }, [controller, state.openRequest, state.connection]);

  const handleOpenReview = () => {
    if (view?.openPanel && view.wide) {
      view.openPanel('review');
    } else {
      setReviewOpen(true);
    }
  };

  const handlePopOutCode = (lang: string, code: string) => {
    const target = inferPopOutTarget(lang, code);
    if (view?.openPanel) {
      view.openPanel(target.panel, target.revealPath);
      return;
    }
    if (target.panel === 'review') setReviewOpen(true);
    else setDrawer('files');
  };

  const items = state.rows.flatMap(row => row.kind==='message' ? row.images ?? [] : []);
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
            {!isSplitChild && (
              <button
                type="button"
                className="nx-split-chat-btn"
                aria-label={splitOpen ? 'Close split chat' : 'Split dual chat view'}
                title={splitOpen ? 'Close Split View' : 'Split Dual-Agent View'}
                aria-pressed={splitOpen}
                onClick={() => {
                  const next = !splitOpen;
                  setSplitOpen(next);
                  if (next && (leftOpen || view?.rail)) toggleLeft();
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
        <OfflineBanner state={state} onReconnect={() => void controller.reconnect()} />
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
              void call.then(() => controller.loadGroupSettings(activeGroupId)).catch(() => {});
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
              { id: 'jaeger', name: name === 'Jaeger' ? 'Ares' : name, kind: 'agent' },
              ...directoryAgents.filter((a) => a.id.toLowerCase() !== 'jaeger'),
            ]}
            models={state.models}
            initialSettings={state.groupSettings}
            gateway={gateway}
            onSaved={(_next, newTitle) => {
              if (newTitle && state.sessionId) void controller.renameSession(state.sessionId, newTitle);
              void controller.loadGroupSettings(activeGroupId);
            }}
            onMembersChanged={() => {
              refreshGroupRoomState();
              void controller.refreshSessions();
            }}
            onClose={() => setGroupSettingsOpen(false)}
          />
        ) : null}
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
            onStopSubagent={stopSubagent}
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
        <Composer
          agentName={activeAgentName}
          focusRef={composer}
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
          onPickModel={(id) => controller.setPrimary(id).then((r) => !!r && (r.primary === id || (id === 'auto' && !r.primaryPinned)))}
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
      </main>
      {splitOpen && !isSplitChild && (
        <section className="nx-chat-split-secondary" aria-label="Secondary split chat session">
          <ChatModule
            gateway={gateway}
            initialSessionId={splitSecondarySessionId}
            startBlank={!splitSecondarySessionId}
            simple
            isSplitChild
            shortcuts="none"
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