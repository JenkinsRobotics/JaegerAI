import { lazy, Suspense, useCallback, useState } from 'react';
import type { Gateway } from '../gateway/index.ts';
import { ErrorBoundary } from '../shell/ErrorBoundary.tsx';
import { ArtifactsHub, type ArtifactFilters } from './ArtifactsHub.tsx';
import { ProjectsPlansTab } from './ProjectsPlansTab.tsx';
import { LiveWorkHost } from './LiveWorkHost.tsx';
import { WorkReviewBridge } from './WorkReviewBridge.tsx';
import { WorkProfiles } from './WorkProfiles.tsx';
import { WorkRail } from './WorkRail.tsx';
import { appendReviewDraft } from './reviewDraft.ts';
import { composerDraftStore } from '../chat/composer-store.ts';
import NavLibrary from '../destinations/library.tsx';
import NavRoutines from '../destinations/routines.tsx';
import NavInbox from '../destinations/inbox.tsx';
import {
  browse, closeWork, emptyWorkspace, openWork, workKey, workSections,
  type WorkItem, type WorkSection,
} from './workNavigation.ts';
import './work-tabs.css';
import './work-layout.css';

const LazyBoard = lazy(() => import('../Work.tsx').then((m) => ({ default: m.Work })));
const LazyActivity = lazy(() => import('../Logs.tsx').then((m) => ({ default: m.Logs })));

export function useWorkNavigation(initial: WorkSection = 'artifacts') {
  const [state, set] = useState(() => browse(emptyWorkspace, initial));
  const [filters, setFilters] = useState<ArtifactFilters>({ filter: 'all', query: '' });
  const [toggleRequest, setToggle] = useState(0);
  const select = useCallback((section: WorkSection) => set(old => browse(old, section)), []);
  const open = useCallback((item: WorkItem) => set(old => openWork(old, item)), []);
  const close = useCallback((key: string) => set(old => closeWork(old, key)), []);
  const toggle = useCallback(() => setToggle(n => n + 1), []);
  return { state, select, open, close, toggle, toggleRequest, filters, setFilters };
}

interface WorkViewProps {
  foreground?: boolean;
  navigation: ReturnType<typeof useWorkNavigation>;
  gateway: Gateway;
  sessionId?: string;
  onOpenChat: (sessionId?: string) => void;
  onNavigate: (dest: string, sid?: string) => void;
}

export function WorkView({ foreground = true, navigation, gateway, sessionId, onOpenChat, onNavigate }: WorkViewProps) {
  const { state, select, open, close, toggleRequest, filters, setFilters } = navigation;
  const { section, items, active } = state;
  const selected = items.find(item => workKey(item) === active);
  const panels = items.filter(item => (foreground && item === selected) || item.kind === 'project' || item.kind === 'page');
  if (!foreground && !panels.length) return null;
  const nav = { gateway, go: onNavigate, back: () => select('artifacts') };

  function renderView(item?: WorkItem) {
    if (item?.kind === 'project' || (!item && section === 'plans')) {
      return <ProjectsPlansTab projectId={item?.id} onOpenProject={(id, label) => open({ kind: 'project', id, label })} />;
    }
    if (item?.kind === 'page' || item?.kind === 'asset' || (!item && section === 'library')) {
      return (
        <div className="nd-view">
          <NavLibrary gateway={gateway} go={onNavigate} workItem={item} onOpenWork={open}
            active={foreground && (!item || workKey(item) === active)}
            onReturn={() => select('library')} onRemove={() => item && close(workKey(item))} />
        </div>
      );
    }
    if (section === 'artifacts') {
      return <ArtifactsHub gateway={gateway} onBrowse={select} onOpenWork={open} filters={filters}
        onFiltersChange={setFilters} onOpenChat={onOpenChat} onNavigate={onNavigate} />;
    }
    if (section === 'live') {
      return <LiveWorkHost onOpenChat={onOpenChat} planId={item?.id}
        onOpenPlan={(id, label) => open({ kind: 'plan', id, label })} />;
    }
    if (section === 'board' || section === 'jobs' || section === 'autonomy') {
      return (
        <WorkReviewBridge sessionId={sessionId} openChat={() => onOpenChat()}>
          <LazyBoard
            section={section === 'board' ? 'mission' : section}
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
          {!item && section === 'board' && gateway.workProfiles && <WorkProfiles request={gateway.workProfiles} />}
        </WorkReviewBridge>
      );
    }
    if (section === 'routines') {
      return <NavRoutines {...nav} routineId={item?.id} onOpenRoutine={(id, label) => open({ kind: 'routine', id, label })}
        onReturn={() => select('routines')} />;
    }
    if (section === 'inbox') return <NavInbox {...nav} />;
    return <LazyActivity onOpenOfficeWork={() => select('board')} />;
  }

  function panel(item?: WorkItem) {
    const key = item ? workKey(item) : section;
    const label = item?.label ?? workSections[section];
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
    <WorkRail foreground={foreground} state={state} toggleRequest={toggleRequest} onBrowse={select} onClose={close}
      onFocus={key => {
        const item = items.find(row => workKey(row) === key);
        if (item) open(item);
      }}>
      {foreground && !selected && panel()}
      {/* Keep editors alive for unsaved input. Feeds and polling boards run only in the foreground. */}
      {panels.map(panel)}
    </WorkRail>
  );
}
