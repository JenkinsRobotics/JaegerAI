import { installGlobalVoiceDoorListeners } from './voice/voiceSessionStore';
import {isValidPanelId} from './registry/panels.ts';
// Jaeger AI — Clean-Slate Modular WebUI Entry Point
// Strict CSS cascade order: vendor -> tokens -> base -> legacy -> shell -> workbench -> components.
import './styles/layers.css';
import './styles/tokens.css';
import './jaeger-tokens-bridge.css';
import './styles/shell.css';
import './layout/mobile-unified.css';
import './layout/adaptive-shell.css';
import './layout/responsive-regions.css';
import './styles/workbench.css';
import './styles/components-compat.css';
import './styles/light-theme.css';
import './destinations/frame.css';
import './styles/destinations.css';

import { lazy, Suspense, useCallback, useEffect, useRef, useState, useSyncExternalStore } from 'react';
import { createRoot } from 'react-dom/client';
import { Activity, Bot, Building2, Briefcase, Laptop, ScrollText, Server, SlidersHorizontal, Cpu, Plug, Brain, Wrench, Sparkles, Workflow, Clock, Inbox as InboxIcon } from 'lucide-react';

import { createGateway } from './gateway/index.ts';
import { JaegerAppRuntime } from './runtime/appRuntime.ts';
import { ADDON_DESTINATIONS, resolveDestinationId } from './registry/destinations.ts';
import { matchCommand } from './registry/commands.ts';
import { AppShell } from './shell/AppShell.tsx';
import { ErrorBoundary } from './shell/ErrorBoundary.tsx';
import { installViewportSizeClass } from './shell/sizeClass.ts';
import { installHardwareObstructionSensor } from './shell/hardwareObstruction.ts';
import { installIOSBridgeListeners, setIOSAudioSession, triggerIOSHaptic } from './shell/iosBridge.ts';
import { installMacMenuBridge, notifyNativeTheme } from './shell/macMenuBridge.ts';
import { nativeThemeToNotify } from './shell/nativeThemeGate.ts';
import { applyMacSceneBudget, installSceneBudgetScheduler } from './shell/sceneBudget.ts';
import './shell/scene-budget.css';
import { composerDraftStore } from './chat/composer-store.ts';
import { appendReviewDraft } from './work/reviewDraft.ts';
import { WorkReviewBridge } from './work/WorkReviewBridge.tsx';
import { Workbench } from './workbench/Workbench.tsx';
import { LayoutsDrawer } from './workbench/LayoutsDrawer.tsx';
import { AvatarPanel } from './workbench/AvatarPanel.tsx';
import {
  loadWorkbenchState,
  openPanelInSideGroup,
  saveWorkbenchState,
  toggleRightPanel,
  toggleTerminalPanel,
  type WorkbenchState,
} from './workbench/model.ts';
import { EventLog } from './layout-editor/EventLog.tsx';
import { rememberPrimarySession } from './chat/startup-session.ts';
import { ChatModule } from './chat/index.tsx';
import { AgentOverviewPane, Routines } from './chat/AgentPanel.tsx';
import { BesideChat } from './BrowserPane.tsx';
import { useStatusBar } from './status/useStatusBar.ts';
import { StatusBar } from './status/StatusBar.tsx';
import { StatusSheet, type StatusSheetSection } from './status/StatusSheet.tsx';
import { onOpenStatusSheet } from './status/statusEvents.ts';
import { openStatusSheetView } from './status/status-sheet-state.ts';
import { usePrimaryName } from './chat/usePrimaryName.ts';
import { useWindowChoice } from './ui/windowChoice.ts';
import { WorkView, WORK_TABS } from './work/WorkView.tsx';
import { PageHeader } from './ui/PageHeader.tsx';
import { TabBar } from './ui/TabBar.tsx';
import { ShortcutHelpModal } from './ui/ShortcutHelpModal.tsx';
import { matchNavigationShortcut } from './ui/keyboardShortcuts.ts';
import type { Target } from './status/FooterMenu.tsx';
import { useMarketTabs } from './app-shell/useMarketTabs.ts';
import { useSettingsAppearance } from './settings/preferences.ts';

import { getSharedSpeaker } from './voice.ts';

import NavAgents from './destinations/agents.tsx';
import NavConnections from './destinations/connections.tsx';
import NavLibrary from './destinations/library.tsx';
import NavRoutines from './destinations/routines.tsx';
import NavInbox from './destinations/inbox.tsx';
import NavMarket from './destinations/market.tsx';
import NavAccount from './destinations/account.tsx';
import NavNotifications from './destinations/notifications.tsx';

// Lazy-loaded optional Jaeger extensions & heavy hardware/3D visualizations
const SettingsHome = lazy(() => import('./settings/SettingsHome.tsx').then(m => ({ default: m.SettingsHome })));
const LazyWorldviewPane = lazy(() => import('./worldview/WorldviewPane.tsx').then((m) => ({ default: m.WorldviewPane })));
const LazyLiveOffice = lazy(() => import('./LiveOffice.tsx').then((m) => ({ default: m.LiveOffice })));
const LazyWork = lazy(() => import('./Work.tsx').then((m) => ({ default: m.Work })));
const LazyShell = lazy(() => import('./Shell.tsx').then((m) => ({ default: m.Shell })));
const LazyShellSettings = lazy(() => import('./Shell.tsx').then((m) => ({ default: m.Settings })));
const LazyLogs = lazy(() => import('./Logs.tsx').then((m) => ({ default: m.Logs })));

// Single authoritative Gateway client and Application Runtime outside React component lifecycles.
const gateway = createGateway();
const runtime = new JaegerAppRuntime(gateway);
const speaker = getSharedSpeaker();

import {NavIcon} from './registry/NavIcon.tsx';
const Home = lazy(()=>import('./overview/Home.tsx'));
const MARKET_ITEMS = ADDON_DESTINATIONS.map(d=>({id:d.id,label:d.label,icon:<NavIcon id={d.icon}/>}));

const SETTINGS_TABS = [
  { id: 'workspace', label: 'General', icon: <SlidersHorizontal size={14} strokeWidth={1.8} /> },
  { id: 'mac', label: 'Mac App', icon: <Laptop size={14} strokeWidth={1.8} /> },
  { id: 'models', label: 'Models', icon: <Cpu size={14} strokeWidth={1.8} /> },
  { id: 'integrations', label: 'Integrations', icon: <Plug size={14} strokeWidth={1.8} /> },
  { id: 'memory', label: 'Memory', icon: <Brain size={14} strokeWidth={1.8} /> },
  { id: 'tools', label: 'Tools', icon: <Wrench size={14} strokeWidth={1.8} /> },
  { id: 'skills', label: 'Skills', icon: <Sparkles size={14} strokeWidth={1.8} /> },
];

const MAC_TABS = [
  { id: 'monitor', label: 'Monitor & Controls', icon: <Activity size={14} strokeWidth={1.8} /> },
  { id: 'droid', label: 'Droid', icon: <Bot size={14} strokeWidth={1.8} /> },
  { id: 'stack', label: 'Activity & Stack', icon: <Server size={14} strokeWidth={1.8} /> },
];

const CORE_VIEWS = {
  agents: NavAgents,
  connections: NavConnections,
  library: NavLibrary,
  routines: NavRoutines,
  inbox: NavInbox,
} as const;

function applyDocumentTheme(): void {
  const root = document.documentElement;
  const params = typeof location !== 'undefined' ? new URLSearchParams(location.search) : null;
  const queryTheme = params?.get('theme');
  const pref = queryTheme === 'light' || queryTheme === 'dark' ? queryTheme : (root.dataset.nexusTheme || 'dark');
  const resolved =
    pref === 'light'
      ? 'light'
      : pref === 'system' && typeof window !== 'undefined' && window.matchMedia('(prefers-color-scheme: light)').matches
        ? 'light'
        : 'dark';
  root.dataset.theme = resolved;
  const nativeTheme = nativeThemeToNotify({
    queryTheme,
    savedTheme: root.dataset.nexusTheme,
    appearanceSettled: root.dataset.nexusAppearanceReady === '1',
  });
  if (nativeTheme) notifyNativeTheme(nativeTheme);

  const queryGlass = params?.get('glass');
  if (queryGlass === 'liquid' || queryGlass === 'thermal' || queryGlass === 'opaque') {
    root.dataset.glass = queryGlass;
  } else if (!root.dataset.glass) {
    root.dataset.glass = 'liquid';
  }
  const queryRefract = params?.get('refract');
  if (queryRefract === 'on' || queryRefract === 'off') {
    root.dataset.refract = queryRefract;
  } else if (!root.dataset.refract) {
    root.dataset.refract = 'on';
  }
}

function App() {
  const snap = useSyncExternalStore(runtime.subscribe, runtime.getSnapshot);
  const bar = useStatusBar(gateway);
  const primaryName = usePrimaryName(gateway);
  const marketTabs = useMarketTabs(gateway.sidebarTabs ?? { list: async () => [], set: async () => {} });

  const [workbench, setWorkbenchState] = useState<WorkbenchState>(() => loadWorkbenchState(window.localStorage));
  const [layoutsOpen, setLayoutsOpen] = useState(false);
  const [shortcutsOpen, setShortcutsOpen] = useState(false);
  const [searchOpen, setSearchOpen] = useState(false);
  const [sidebarToggleSeq, setSidebarToggleSeq] = useState(0);
  const [chatToggleSeq, setChatToggleSeq] = useState(0);
  const [tourSeq, setTourSeq] = useState(0);
  // Stable object references — only replaced on explicit navigation requests (never re-created on 5s status polls).
  const [chatRequest, setChatRequest] = useState<{ sid?: string } | undefined>(undefined);
  const [settingsRequest, setSettingsRequest] = useState<{ tab: string }>({ tab: '' });
  const [footerTarget, setFooterTarget] = useState<Target | null>(null);
  const [workTab, setWorkTab] = useWindowChoice('artifacts', WORK_TABS, 'artifacts');
  const [statusSheetOpen, setStatusSheetOpen] = useState(false);
  const [statusSheetSection, setStatusSheetSection] = useState<StatusSheetSection>('overview');
  const [macTab, setMacTab] = useState<'monitor' | 'droid' | 'stack'>('monitor');
  const [navStatus, setNavStatus] = useState<{ inbox: number; routineAlert: boolean }>({ inbox: 0, routineAlert: false });
  const pageRef = useRef(snap.activePage);
  pageRef.current = snap.activePage;

  const setWorkbench = useCallback((next: WorkbenchState) => {
    setWorkbenchState(next);
    saveWorkbenchState(next, window.localStorage);
  }, []);

  const openBrowserUrl = useCallback((url: string) => {
    runtime.openBrowserUrl(url);
    runtime.navigate('chat');
  }, []);

  useEffect(() => {
    if (!snap.browserRequestSeq || !snap.browserUrl) return;
    setWorkbenchState(prev => {
      const next = openPanelInSideGroup(prev, 'browser');
      saveWorkbenchState(next, window.localStorage);
      return next;
    });
  }, [snap.browserRequestSeq, snap.browserUrl]);

  const applyTheme = useCallback(() => {
    applyDocumentTheme();
  }, []);

  useSettingsAppearance(gateway, applyTheme);

  // Boot runtime, apply initial theme & hash route, and react to live OS theme changes + browser postMessage.
  useEffect(() => {
    applyDocumentTheme();
    const disposeSizeClass = installViewportSizeClass();
    const disposeObstruction = installHardwareObstructionSensor();
    runtime.start();
    if (location.hash.startsWith('#/settings')) {
      const tab = location.hash.slice('#/settings'.length).replace(/^\//, '');
      setSettingsRequest({ tab });
      runtime.navigate('settings');
    }
    const mq = typeof window !== 'undefined' && window.matchMedia ? window.matchMedia('(prefers-color-scheme: light)') : null;
    const onThemeChange = () => applyDocumentTheme();
    mq?.addEventListener?.('change', onThemeChange);
    const onMessage = (e: MessageEvent) => {
      if (e.origin !== location.origin) return;
      if (e.data?.type === 'jaeger.open_browser' && typeof e.data.url === 'string') {
        openBrowserUrl(e.data.url);
      }
    };
    window.addEventListener('message', onMessage);
    const disposeIOSBridge = installIOSBridgeListeners({
      onIntent: ({ action, prompt, sessionId, requestId }) => {
        if (action === 'search') {
          setSearchOpen(true);
        } else if (action === 'work') {
          runtime.navigate('work');
        } else if (action === 'new' || action === 'new_chat') {
          setChatRequest({});
          runtime.navigate('chat');
        } else if (action === 'voice') {
          runtime.navigate('chat');
          setIOSAudioSession('voice');
          triggerIOSHaptic('medium');
          window.dispatchEvent(new CustomEvent('jaeger:ios-open-voice'));
        } else if (action === 'estop') {
          triggerIOSHaptic('warning');
          void gateway.setEstop?.(true, 'iOS Action / Siri E-Stop').catch(() => undefined);
        } else if (action === 'approve') {
          runtime.navigate('chat');
          if (sessionId && requestId) {
            window.dispatchEvent(new CustomEvent('jaeger:ios-approve-pending', { detail: { sessionId, requestId } }));
          }
        } else if (action === 'ask' || action === 'routine') {
          runtime.navigate('chat');
          if (prompt) {
            const sid = runtime.getSnapshot().activeSessionId;
            const text = action === 'routine' ? `/routine ${prompt}` : prompt;
            composerDraftStore.update(sid, (draft) => ({ ...draft, text, selectionStart: text.length, selectionEnd: text.length }));
          }
        }
      },
      onShare: (formattedText) => {
        runtime.navigate('chat');
        const sid = runtime.getSnapshot().activeSessionId;
        composerDraftStore.update(sid, (draft) => {
          const next = draft.text ? `${draft.text}\n\n${formattedText}` : formattedText;
          return { ...draft, text: next, selectionStart: next.length, selectionEnd: next.length };
        });
        triggerIOSHaptic('light');
      },
      onNetwork: (net) => {
        if (net.online) {
          window.dispatchEvent(new CustomEvent('jaeger:ios-network-online', { detail: net }));
        }
      },
    });
    const disposeMacBridge = installMacMenuBridge({
      onNewChat: () => {
        setChatRequest({});
        runtime.navigate('chat');
      },
      onOpenSession: (sid) => {
        setChatRequest({ sid });
        runtime.navigate('chat');
      },
      onOpenActivity: () => {
        runtime.navigate('work');
      },
      onOpenSettings: () => {
        runtime.navigate('settings');
      },
      onSceneBudgetChange: (budget) => {
        applyMacSceneBudget(budget);
      },
    });
    const disposeVoiceDoors = installGlobalVoiceDoorListeners();
    const disposeSceneBudget = installSceneBudgetScheduler();
    return () => {
      disposeSizeClass();
      disposeObstruction();
      disposeIOSBridge();
      disposeMacBridge();
      disposeVoiceDoors();
      disposeSceneBudget();
      mq?.removeEventListener?.('change', onThemeChange);
      window.removeEventListener('message', onMessage);
      runtime.dispose();
    };
  }, [openBrowserUrl]);

  // Poll navigation badges (inbox unread & routine alerts) when visible without spamming idle re-renders.
  useEffect(() => {
    const navApi = gateway.navigation;
    if (!navApi?.status) return;
    let active = true;
    const poll = () => {
      if (document.hidden) return;
      void navApi.status().then((s) => {
        if (!active || !s) return;
        const inbox = typeof s.inbox === 'number' ? s.inbox : 0;
        const routineAlert = Boolean(s.routineAlert);
        setNavStatus((prev) => (prev.inbox === inbox && prev.routineAlert === routineAlert ? prev : { inbox, routineAlert }));
      }).catch(() => undefined);
    };
    poll();
    const timer = setInterval(poll, 15_000);
    return () => { active = false; clearInterval(timer); };
  }, []);

  // Keep runtime E-Stop state synced with StatusBar facts
  useEffect(() => {
    if (bar.facts.estop) {
      runtime.setEStop({
        active: Boolean(bar.facts.estop.active),
        reason: bar.facts.estop.reason ?? undefined,
      });
    }
  }, [bar.facts.estop]);

  // Apple Silicon 32 GB Thermal Guard: step down glass blur under high/critical memory pressure
  useEffect(() => {
    const params = typeof location !== 'undefined' ? new URLSearchParams(location.search) : null;
    const pinned = params?.get('glass');
    if (pinned === 'liquid' || pinned === 'thermal' || pinned === 'opaque') return;
    const pressure = String(bar.facts.monitor?.pressure || '').toLowerCase();
    const elevated = pressure === 'high' || pressure === 'critical' || pressure === 'serious';
    document.documentElement.dataset.glass = elevated ? 'thermal' : 'liquid';
  }, [bar.facts.monitor?.pressure]);

  // Global custom event hook for opening the compact Jaeger Status sheet (also usable by Lane 1 Chat badge)
  useEffect(() => {
    return onOpenStatusSheet((detail) => {
      const next = openStatusSheetView(detail);
      setStatusSheetSection(next.section);
      setStatusSheetOpen(next.open);
    });
  }, []);

  // Global keyboard shortcuts driven by src/registry/commands.ts + discoverable navigation/help shortcuts
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      const cmd = matchCommand(e);
      if (!cmd) {
        const nav = matchNavigationShortcut(e, { helpOpen: shortcutsOpen });
        if (!nav) return;
        e.preventDefault();
        if (nav === 'help.toggleShortcuts') setShortcutsOpen((open) => !open);
        else if (nav === 'help.closeShortcuts') setShortcutsOpen(false);
        else if (nav === 'nav.chat') runtime.navigate('chat');
        else if (nav === 'nav.work') runtime.navigate('work');
        else if (nav === 'nav.liveWork') { setWorkTab('live'); runtime.navigate('work'); }
        else if (nav === 'nav.agents') runtime.navigate('agents');
        else if (nav === 'nav.settings') runtime.navigate('settings');
        return;
      }
      if (cmd === 'shell.openSearch' && (pageRef.current === 'settings' || document.querySelector('dialog[open]'))) {
        // Yield ⌘K to SettingsHome's own search dialog or any active modal.
        return;
      }
      e.preventDefault();
      if (cmd === 'workbench.toggleLayouts') setLayoutsOpen((open) => !open);
      else if (cmd === 'workbench.toggleRightPanel') setWorkbenchState((prev) => {
        const next = toggleRightPanel(prev);
        saveWorkbenchState(next, window.localStorage);
        return next;
      });
      else if (cmd === 'workbench.toggleTerminal') setWorkbenchState((prev) => {
        const next = toggleTerminalPanel(prev);
        saveWorkbenchState(next, window.localStorage);
        return next;
      });
      else if (cmd === 'shell.toggleSidebar') setSidebarToggleSeq((n) => n + 1);
      else if (cmd === 'shell.openSearch') setSearchOpen((open) => !open);
      else if (cmd === 'shell.openSettings') {
        setSettingsRequest({ tab: '' });
        runtime.navigate('settings');
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [shortcutsOpen]);

  const navigate = useCallback((rawId: string, sid?: string) => {
    setFooterTarget(null);
    if (rawId === 'connections') {
      setSettingsRequest({ tab: 'integrations' });
      runtime.navigate('settings');
      return;
    }
    if (rawId === 'memory-wiki') {
      setSettingsRequest({ tab: 'memory' });
      runtime.navigate('settings');
      return;
    }
    if (rawId === 'library' || rawId === 'research') {
      setWorkTab('library');
      runtime.navigate('work');
      return;
    }
    if (rawId === 'artifacts') {
      setWorkTab('artifacts');
      runtime.navigate('work');
      return;
    }
    if (rawId === 'routines' || rawId === 'automations') {
      setWorkTab('routines');
      runtime.navigate('work');
      return;
    }
    if (rawId === 'inbox') {
      setWorkTab('inbox');
      runtime.navigate('work');
      return;
    }
    if (rawId === 'settings' || rawId.startsWith('settings:')) {
      setSettingsRequest({ tab: rawId.split(':')[1] || '' });
      runtime.navigate('settings');
      return;
    }
    if(rawId==='droid'||rawId==='monitor'){
      setMacTab(rawId);
      runtime.navigate('machine');
      return;
    }
    const panel=rawId==='jaeger'?'overview':rawId.startsWith('panel:')?rawId.slice(6):null;
    if (isValidPanelId(panel) && panel!=='chat') {
      runtime.navigate('chat');
      setWorkbenchState((prev) => {
        const next = openPanelInSideGroup(prev, panel);
        saveWorkbenchState(next, window.localStorage);
        return next;
      });
      return;
    }
    const target = resolveDestinationId(rawId);
    if (target === 'chat' && sid) {
      setChatRequest({ sid });
    }
    if (target === 'chat' && pageRef.current === 'chat' && !sid) {
      setChatToggleSeq((n) => n + 1);
      return;
    }
    runtime.navigate(target);
  }, []);

  const handleSessionChange = useCallback((sid: string | null) => {
    if (sid) rememberPrimarySession(sid);
    runtime.setSession(sid);
    setFooterTarget(null);
  }, []);

  const handleRevealConsumed = useCallback(() => {
    runtime.clearRevealPath();
  }, []);

  const navProps = { gateway, go: navigate, back: () => navigate('chat') };
  const page = snap.activePage;
  const Popup = footerTarget?.panel === 'account' ? NavAccount : footerTarget?.panel === 'notifications' ? NavNotifications : null;

  function renderSecondaryPage() {
    if (page === 'chat') return null;

    if (page === 'settings') {
      return <Suspense fallback={<p role="status">Loading Settings…</p>}>
        <SettingsHome
          request={settingsRequest}
          gateway={gateway}
          legacy={SETTINGS_TABS}
          mac={
            <Suspense fallback={<p className="nx-zone-empty">Loading Mac settings…</p>}>
              <LazyShellSettings />
            </Suspense>
          }
          close={() => navigate(snap.previousPage || 'chat')}
          layouts={() => setLayoutsOpen(true)}
        />
      </Suspense>;
    }

    if (page === 'home') {
      return (
        <div className="jg-page-scroll">
          <Suspense fallback={<p role="status">Loading Home…</p>}>
            <Home
              gateway={gateway}
              navigate={navigate}
              runtime={snap}
              level={speaker.level}
              vowels={speaker.vowels}
              playing={speaker.current}
            />
          </Suspense>
        </div>
      );
    }
    if (page === 'agents') {
      return <div className="nd-view" key="agents"><NavAgents {...navProps} /></div>;
    }
    if (page === 'library') {
      return (
        <div className="jg-work-shell">
          <PageHeader
            title="Library"
            actions={
              <button type="button" className="jg-plans-btn" onClick={() => navigate('settings:memory')}>
                Memory settings →
              </button>
            }
          />
          <div className="nd-view" style={{ flex: 1, minHeight: 0 }} key="library"><NavLibrary {...navProps} /></div>
        </div>
      );
    }
    if (page === 'market') {
      return (
        <div className="nd-view">
          <NavMarket
            {...navProps}
            items={MARKET_ITEMS}
            pinned={marketTabs.ids}
            busy={marketTabs.busy}
            note={marketTabs.note || ''}
            toggle={(id) => void marketTabs.toggle(id)}
          />
        </div>
      );
    }

    if (page === 'work') {
      return (
        <WorkView
          tab={workTab}
          onTabChange={setWorkTab}
          gateway={gateway}
          sessionId={snap.activeSessionId ?? undefined}
          onOpenChat={(sid) => navigate('chat', sid)}
          onNavigate={navigate}
        />
      );
    }

    if (page === 'office') {
      return (
        <Suspense fallback={<p className="nx-zone-empty">Loading Live Office…</p>}>
          <LazyLiveOffice onOpenChat={() => navigate('chat')} onOpenWork={() => navigate('work')} onOpenLogs={() => navigate('logs')} />
        </Suspense>
      );
    }

    if (page === 'machine') {
      return (
        <div className="nx-workspace-settings">
          <TabBar
            tabs={MAC_TABS}
            active={macTab}
            onSelect={(id) => setMacTab(id as 'monitor' | 'droid' | 'stack')}
            ariaLabel="Machine and Droid sections"
            trailing={
              <button type="button" className="jg-tab-btn" onClick={() => navigate('logs')}>
                <ScrollText size={14} />
                <span>Logs</span>
              </button>
            }
          />
          <div className="nx-settings-scroll">
            <Suspense fallback={<p className="nx-zone-empty">Loading Machine controls…</p>}>
              <LazyShell webui={location.origin} only={macTab} />
            </Suspense>
          </div>
        </div>
      );
    }

    if (page === 'logs') {
      return (
        <div className="jg-page-scroll">
          <Suspense fallback={<p className="nx-zone-empty">Loading Logs…</p>}>
            <LazyLogs onOpenOfficeWork={() => navigate('work')} />
          </Suspense>
        </div>
      );
    }

    if (Object.hasOwn(CORE_VIEWS, page)) {
      const DestView = CORE_VIEWS[page as keyof typeof CORE_VIEWS];
      return <div className="nd-view" key={page}><DestView {...navProps} /></div>;
    }

    return <div className="nd-view"><NavAgents {...navProps} /></div>;
  }

  return (
    <ErrorBoundary scope="Jaeger AI">
      {/* Subtle optical edge refraction filter for Layer 1 Liquid Glass lenses (auto-disabled under thermal/reduced-motion) */}
      <svg width="0" height="0" style={{ position: 'absolute', pointerEvents: 'none' }} aria-hidden="true">
        <defs>
          <filter id="jg-edge-refract" x="-5%" y="-5%" width="110%" height="110%" colorInterpolationFilters="sRGB">
            <feImage
              result="edgeMap"
              preserveAspectRatio="none"
              href="data:image/svg+xml;utf8,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 100 100'%3E%3Cdefs%3E%3ClinearGradient id='g' x1='0' y1='0' x2='0' y2='1'%3E%3Cstop offset='0%25' stop-color='rgb(128,175,128)'/%3E%3Cstop offset='14%25' stop-color='rgb(128,128,128)'/%3E%3Cstop offset='86%25' stop-color='rgb(128,128,128)'/%3E%3Cstop offset='100%25' stop-color='rgb(128,82,128)'/%3E%3C/linearGradient%3E%3C/defs%3E%3Crect width='100' height='100' fill='url(%23g)'/%3E%3C/svg%3E"
            />
            <feDisplacementMap in="SourceGraphic" in2="edgeMap" scale="8" xChannelSelector="R" yChannelSelector="G" />
          </filter>
        </defs>
      </svg>
      <BesideChat.Provider value={openBrowserUrl}>
        <AppShell
          brandName="Jaeger"
          brandSuffix="AI"
          brandMark="jaeger-mark.svg"
          current={page}
          pinnedAddonIds={marketTabs.ids}
          inboxUnread={navStatus.inbox}
          routinesAlert={navStatus.routineAlert}
          notificationsCount={bar.unread}
          accountLabel={bar.account || 'Sign in'}
          searchOpenExternal={searchOpen}
          onSearchOpenChange={setSearchOpen}
          toggleSidebarRequest={sidebarToggleSeq}
          onSelect={(id) => navigate(id)}
          onFooterPopup={(panel, anchor) => setFooterTarget((old) => (old?.panel === panel ? null : { panel, anchor }))}
          palette={{
            load: () => gateway.listSessions(),
            select: (itemId, sid) => {
              if (itemId === 'layouts') {
                navigate('chat');
                setLayoutsOpen(true);
              } else if (sid || itemId === 'new') {
                setChatRequest({ sid });
                runtime.navigate('chat');
              } else {
                navigate(itemId);
              }
            },
          }}
          statusBar={
            <StatusBar
              page={page}
              showWork={() => { setWorkTab('live'); navigate('work'); }}
              bar={bar}
              sid={snap.activeSessionId}
              api={gateway.footer}
              target={Popup ? null : footerTarget}
              open={setFooterTarget}
              intro={() => {
                setFooterTarget(null);
                runtime.navigate('chat');
                setTourSeq((n) => n + 1);
              }}
              files={() => {
                setFooterTarget(null);
                runtime.navigate('chat');
                if (bar.cwd) runtime.revealWorkspacePath(bar.cwd);
                setWorkbench(openPanelInSideGroup(workbench, 'files'));
              }}
            />
          }
        >
          {/* Keep Workbench mounted across route switches so Chat streaming and live Terminal PTYs never dispose. */}
          <div className="jg-workbench-keepalive" style={{ display: page === 'chat' ? 'flex' : 'none' }}>
            <Workbench
              state={workbench}
              onChange={setWorkbench}
              onOpenLayouts={() => setLayoutsOpen(true)}
              onOpenSettings={() => navigate('settings')}
              chatToggle={chatToggleSeq}
              reveal={snap.revealPath ?? undefined}
              onRevealPath={(path) => runtime.revealWorkspacePath(path)}
              onRevealConsumed={handleRevealConsumed}
              gateway={gateway}
              sid={snap.activeSessionId}
              browserUrl={snap.browserUrl} browserRequestSeq={snap.browserRequestSeq}
              onBrowserHandled={seq => runtime.finishBrowserRequest(seq)}
              onExtensionError={(id, msg) => runtime.markExtensionFailed(id, msg)}
              chat={
                <ChatModule
                  chatRequest={chatRequest}
                  tourRequest={tourSeq}
                  onSessionChange={handleSessionChange}
                  gateway={gateway}
                  shortcuts="root"
                  name={primaryName}
                  simple={workbench.mode === 'simple'}
                  estopActive={snap.estop.active}
                  startBlank={new URLSearchParams(location.search).has('welcome')}
                  onRoutines={() => navigate('routines')}
                  onTogglePane={() => setWorkbench(openPanelInSideGroup(workbench, 'browser'))}
                  onOpenLayouts={() => setLayoutsOpen(true)}
                  onOpenSettings={(tab) => navigate(tab ? `settings:${tab}` : 'settings')}
                />
              }
              overview={
                <AgentOverviewPane
                  gateway={gateway}
                  name={primaryName}
                  online={bar.connection === 'connected'}
                  status={bar.connection === 'connected' ? 'Ready' : 'Offline'}
                  avatarSrc="jaeger-mark.svg"
                  onOpenRoutines={() => navigate('routines')}
                  onAddPane={() => setLayoutsOpen(true)}
                  hideHeader
                />
              }
              logs={<EventLog gateway={gateway} />}
              routines={<Routines gateway={gateway} onOpen={() => navigate('routines')} />}
              worldview={
                <Suspense fallback={<p className="nx-zone-empty">Loading Worldview…</p>}>
                  <LazyWorldviewPane gateway={gateway} sessionId={snap.activeSessionId} />
                </Suspense>
              }
              avatar={
                <AvatarPanel
                  runtime={snap}
                  level={speaker.level}
                  vowels={speaker.vowels}
                  playing={speaker.current}
                />
              }
              office={
                <Suspense fallback={<p className="nx-zone-empty">Loading Live Office…</p>}>
                  <LazyLiveOffice onOpenChat={() => navigate('chat')} onOpenWork={() => navigate('work')} onOpenLogs={() => navigate('logs')} />
                </Suspense>
              }
              work={
                <div className="nx-settings-scroll">
                  <Suspense fallback={<p className="nx-zone-empty">Loading Work &amp; Queue…</p>}>
                    <WorkReviewBridge sessionId={snap.activeSessionId ?? undefined} openChat={() => navigate('chat')}><LazyWork session={snap.activeSessionId ?? undefined} canJump={() => false} onCoachDraft={(text) => { appendReviewDraft(composerDraftStore, runtime.getSnapshot().activeSessionId, text); navigate('chat'); }} onJump={() => navigate('chat')} /></WorkReviewBridge>
                  </Suspense>
                </div>
              }
              machine={
                <div className="nx-settings-scroll">
                  <Suspense fallback={<p className="nx-zone-empty">Loading Machine &amp; Droid…</p>}>
                    <LazyShell webui={location.origin} only="monitor" />
                  </Suspense>
                </div>
              }
            />
          </div>
          {renderSecondaryPage()}
        </AppShell>
      </BesideChat.Provider>

      {Popup && footerTarget && (
        <Popup
          key={footerTarget.panel}
          gateway={gateway}
          go={navigate}
          back={() => setFooterTarget(null)}
          anchor={footerTarget.anchor}
          account={bar.account}
          refresh={bar.refresh}
        />
      )}

      <StatusSheet
        open={statusSheetOpen}
        initialSection={statusSheetSection}
        gateway={gateway}
        activeModel={bar.facts.primaryModel || undefined}
        gatewayConnected={bar.connection === 'connected'}
        estopActive={Boolean(bar.facts.estop?.active)}
        onToggleEstop={() => {
          void bar.setEstop(!bar.facts.estop?.active);
        }}
        onOpenSystemDiagnostics={() => navigate('machine')}
        onClose={() => setStatusSheetOpen(false)}
      />

      {layoutsOpen && (
        <LayoutsDrawer
          state={workbench}
          onChange={setWorkbench}
          onClose={() => setLayoutsOpen(false)}
        />
      )}

      <ShortcutHelpModal open={shortcutsOpen} onClose={() => setShortcutsOpen(false)} />
    </ErrorBoundary>
  );
}

createRoot(document.getElementById('root')!).render(<App />);
