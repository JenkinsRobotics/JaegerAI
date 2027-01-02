import { lazy, Suspense, useCallback, useContext, useEffect, useState, type ReactNode } from 'react';
import type { Gateway } from '../gateway/index.ts';
import { ErrorBoundary } from '../shell/ErrorBoundary.tsx';
import { ArtifactsHub, type ArtifactFilters } from './ArtifactsHub.tsx';
import { ProjectsPlansTab } from './ProjectsPlansTab.tsx';
import { LiveWorkHost } from './LiveWorkHost.tsx';
import { WorkReviewBridge } from './WorkReviewBridge.tsx';
import { WorkProfiles } from './WorkProfiles.tsx';
import { DestinationRail } from '../shell/DestinationRail.tsx';
import { InterfaceMode } from '../shell/InterfaceMode.tsx';
import { defaults, isRailPage, sections, settingFor, type RailPage } from '../registry/sections.ts';
import type { LibraryFolders } from './libraryFolders.ts';
import { appendReviewDraft } from './reviewDraft.ts';
import { composerDraftStore } from '../chat/composer-store.ts';
import NavLibrary from '../destinations/library.tsx';
import NavRoutines from '../destinations/routines.tsx';
import NavInbox from '../destinations/inbox.tsx';
import {
  closeWork, openWork, workKey, type Workspace,
  type WorkItem, type WorkSection,
} from './workNavigation.ts';
import { studioOpen, useCatalog } from '../studios/store.ts';
import type { StudioItem } from '../studios/model.ts';
import './work-tabs.css';
import Studios from '../studios/Studios.tsx';
import './work-layout.css';

const DestinationSetting = lazy(() => import('../settings/SettingsHome.tsx').then(m => ({ default: m.DestinationSetting })));
const LazyBoard = lazy(() => import('../Work.tsx').then((m) => ({ default: m.Work })));
const LazyActivity = lazy(() => import('../Logs.tsx').then((m) => ({ default: m.Logs })));

type Location = Pick<Workspace, 'section' | 'active'>;
type Intent = { id: string; serial: number; owner?: RailPage };
const noIntent: Intent = { id: '', serial: 0 };

export function useWorkNavigation(page: string, initial: WorkSection = 'board', route?: (page: RailPage) => void) {
  const [localPage, setLocalPage] = useState(page);
  const navigate = route ?? setLocalPage;
  const [places, setPlaces] = useState<Partial<Record<RailPage, Location>>>(() => ({
    [sections[initial].page]: { section: initial, active: null },
  }));
  const [items, setItems] = useState<Workspace['items']>([]);
  const [request, setIntent] = useState<Intent>(noIntent);
  const visible = route ? page : localPage;
  const current = isRailPage(visible) ? visible : 'work';
  const intent = request.owner === current ? request : noIntent;
  useEffect(() => {
    if (request.id && request.owner !== visible) setIntent(noIntent);
  }, [visible, request]);
  const place = places[current];
  const state = { items, section: place?.section ?? defaults[current], active: place?.active ?? null };
  const [filters, setFilters] = useState<ArtifactFilters>({ filter: 'all', query: '' });
  const [toggleRequest, setToggle] = useState(0);
  const select = useCallback((section: WorkSection, id = '') => {
    const target = sections[section].page;
    setPlaces(old => ({ ...old, [target]: { section, active: null } }));
    setIntent(old => ({ id, serial: old.serial + 1, owner: target }));
    navigate(target);
  }, [navigate]);
  function update(next: Workspace) {
    const target = sections[next.section].page;
    setItems(next.items);
    setPlaces(old => {
      const copy = { ...old, [target]: { section: next.section, active: next.active } };
      for (const location of Object.values(copy)) {
        if (location?.active && !next.items.some(item => workKey(item) === location.active)) {
          copy[sections[location.section].page] = { ...location, active: null };
        }
      }
      return copy;
    });
    setIntent(old => ({ ...old, id: '' }));
    if (target !== visible) navigate(target);
  }
  const open = (item: WorkItem) => update(openWork(state, item));
  const catalog = useCatalog();
  useEffect(() => {
    if (!route) return;
    function receive(event: Event) {
      const item = (event as CustomEvent<StudioItem>).detail;
      if (item?.kind === 'studio' && catalog.some(s => s.id === item.id)) open(item);
    }
    window.addEventListener(studioOpen, receive);
    return () => window.removeEventListener(studioOpen, receive);
  });
  useEffect(() => {
    const removed = items.filter(i => i.kind === 'studio' && !catalog.some(s => s.id === i.id));
    if (!removed.length) return;
    setItems(old => old.filter(i => !removed.includes(i)));
    setPlaces(old => old.work && removed.some(item => workKey(item) === old.work?.active)
      ? { ...old, work: { section: 'studios', active: null } } : old);
  }, [catalog, items]);
  const close = (key: string) => update(closeWork(state, key));
  const toggle = useCallback(() => setToggle(n => n + 1), []);
  return { state, intent, select, open, close, toggle, toggleRequest, filters, setFilters };
}

interface WorkViewProps {
  folders: LibraryFolders;
  foreground?: boolean;
  children?: ReactNode;
  navigation: ReturnType<typeof useWorkNavigation>;
  gateway: Gateway;
  sessionId?: string;
  onOpenChat: (sessionId?: string) => void;
  onNavigate: (dest: string, sid?: string) => void;
}

export function WorkView({ folders, children, foreground = true, navigation, gateway, sessionId, onOpenChat, onNavigate }: WorkViewProps) {
  const { state, select, open, close, toggleRequest, filters, setFilters } = navigation;
  const { section, items, active } = state;
  const page = sections[section].page;
  const advanced = useContext(InterfaceMode)?.mode === 'advanced';
  const { intent } = navigation;
  const selected = items.find(item => workKey(item) === active);
  const panels = items.filter(item => (foreground && item === selected) || item.kind === 'project' || item.kind === 'page' || item.kind === 'studio');
  if (!foreground && !panels.length) return null;
  const nav = { gateway, go: onNavigate, back: () => onNavigate('chat') };

  function renderView(item?: WorkItem) {
    const setting = settingFor[section];
    if (!item && setting) return <DestinationSetting id={setting} gateway={gateway} open={id => onNavigate('settings:' + id)} />;
    if (!item && children) return children;
    if (item?.kind === 'studio' || (!item && (section === 'studios' || section === 'outputs'))) {
      return <Studios item={item} outputs={section === 'outputs'} session={sessionId ?? ''}
        open={open} go={onNavigate} browse={select} active={foreground && (!item || workKey(item) === active)} />;
    }
    if (item?.kind === 'project' || (!item && (section === 'plans' || section === 'projects'))) {
      return <ProjectsPlansTab projectsOnly={!item && section === 'projects'} projectId={item?.id} onOpenProject={(id, label) => open({ kind: 'project', id, label })} />;
    }
    if (item?.kind === 'page' || item?.kind === 'asset' || (!item && page === 'library' && section !== 'artifacts')) {
      return (
        <div className="nd-view">
          <NavLibrary section={section} folders={folders} intent={intent} gateway={gateway} go={onNavigate} workItem={item} onOpenWork={open}
            active={foreground && (!item || workKey(item) === active)}
            onReturn={() => select('library')} onRemove={() => item && close(workKey(item))} />
        </div>
      );
    }
    if (!item && section === 'artifacts') {
      return <ArtifactsHub gateway={gateway} onBrowse={select} onOpenWork={open} filters={filters}
        onFiltersChange={setFilters} onOpenChat={onOpenChat} onNavigate={onNavigate} />;
    }
    if (item?.kind === 'plan' || section === 'live') {
      return <LiveWorkHost onOpenChat={onOpenChat} planId={item?.id}
        onOpenPlan={(id, label) => open({ kind: 'plan', id, label })} />;
    }
    if (section === 'board' || section === 'dependencies' || section === 'failures' || section === 'jobs' || section === 'autonomy') {
      return (
        <WorkReviewBridge sessionId={sessionId} openChat={() => onOpenChat()}>
          <LazyBoard
            section={section === 'jobs' || section === 'autonomy' ? section : 'mission'}
            taskFilter={section} focusTask={intent.id === 'new' ? intent.serial : 0}
            taskId={item?.id}
            onOpenTask={(id, label) => open({ kind: 'task', id, label })}
            session={sessionId}
            canJump={() => false}
            onCoachDraft={(text) => {
              appendReviewDraft(composerDraftStore, sessionId, text);
              onOpenChat();
            }}
            onJump={() => onOpenChat()}
          />
          {advanced && !item && section === 'board' && gateway.workProfiles && <WorkProfiles request={gateway.workProfiles} />}
        </WorkReviewBridge>
      );
    }
    if (page === 'automations' || section === 'templates') {
      return <NavRoutines {...nav} section={section} createRequest={intent.id === 'new' ? intent.serial : 0} routineId={item?.id} onOpenRoutine={(id, label) => open({ kind: 'routine', id, label })}
        onReturn={() => select('routines')} />;
    }
    if (section === 'inbox' || section === 'attention') return <NavInbox {...nav} />;
    return <LazyActivity onOpenOfficeWork={() => select('board')} />;
  }

  function panel(item?: WorkItem) {
    const key = item ? workKey(item) : ['teammates', 'access', 'memory'].includes(section) ? 'team' : section;
    const label = item?.label ?? sections[section].title;
    return (
      <div key={key} hidden={!!item && key !== active} className="jg-work-body"
        role={item ? 'tabpanel' : 'region'} aria-label={label} data-work-view={item?.kind ?? section}>
        <ErrorBoundary scope={label}>
          <Suspense fallback={<p className="jg-plans-muted" role="status">Loading…</p>}>
            {renderView(item)}
          </Suspense>
        </ErrorBoundary>
      </div>
    );
  }

  return (
    <DestinationRail selectedId={intent.id} gateway={gateway} folders={folders} go={onNavigate} open={open} foreground={foreground} state={state} toggleRequest={toggleRequest} onBrowse={select} onClose={close}
      onFocus={key => {
        const item = items.find(row => workKey(row) === key);
        if (item) open(item);
      }}>
      {foreground && !selected && panel()}
      {/* Keep editors alive for unsaved input. Feeds and polling boards run only in the foreground. */}
      {panels.map(panel)}
    </DestinationRail>
  );
}
