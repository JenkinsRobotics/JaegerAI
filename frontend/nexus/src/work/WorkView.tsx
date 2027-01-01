import { lazy, Suspense, useState } from 'react';
import {
  Activity,
  Briefcase,
  ChevronDown,
  Clock,
  FileText,
  Inbox as InboxIcon,
  Layers,
  ListChecks,
  Radio,
} from 'lucide-react';
import type { Gateway } from '../gateway/index.ts';
import { ErrorBoundary } from '../shell/ErrorBoundary.tsx';
import { TabBar, type TabItem } from '../ui/TabBar.tsx';
import { ArtifactsHub, type ArtifactFilters } from './ArtifactsHub.tsx';
import { ProjectsPlansTab } from './ProjectsPlansTab.tsx';
import { LiveWorkHost } from './LiveWorkHost.tsx';
import { WorkReviewBridge } from './WorkReviewBridge.tsx';
import { WorkProfiles } from './WorkProfiles.tsx';
import { appendReviewDraft } from './reviewDraft.ts';
import { composerDraftStore } from '../chat/composer-store.ts';
import NavLibrary from '../destinations/library.tsx';
import NavRoutines from '../destinations/routines.tsx';
import NavInbox from '../destinations/inbox.tsx';
import './work-tabs.css';
import './work-layout.css';

const LazyBoard = lazy(() => import('../Work.tsx').then((m) => ({ default: m.Work })));
const LazyActivity = lazy(() => import('../Logs.tsx').then((m) => ({ default: m.Logs })));

const WORK_TABS = [
  { id: 'artifacts', label: 'Overview', icon: <Layers /> },
  { id: 'library', label: 'Library', icon: <FileText />, title: 'Files, images, links, pages and learning' },
  { id: 'plans', label: 'Plans', icon: <ListChecks />, title: 'Projects and plans' },
  { id: 'board', label: 'Board', icon: <Briefcase />, title: 'Task board, autonomy and reviews' },
  { id: 'live', label: 'Live runs', icon: <Radio /> },
  { id: 'routines', label: 'Routines', icon: <Clock /> },
  { id: 'inbox', label: 'Inbox', icon: <InboxIcon /> },
  { id: 'activity', label: 'Activity', icon: <Activity /> },
] as const satisfies readonly TabItem[];

export type WorkTabId = typeof WORK_TABS[number]['id'];

export function workTabFromHash(hash: string) {
  return WORK_TABS.find(({ id }) => hash === '#/work/' + id)?.id;
}

export interface WorkViewProps {
  tab: WorkTabId;
  onTabChange: (tab: WorkTabId) => void;
  gateway: Gateway;
  sessionId?: string;
  onOpenChat: (sessionId?: string) => void;
  onNavigate: (dest: string, sid?: string) => void;
  filters: ArtifactFilters;
  onFiltersChange: (filters: ArtifactFilters) => void;
}

export function WorkView({
  tab,
  onTabChange,
  gateway,
  sessionId,
  onOpenChat,
  onNavigate,
  filters,
  onFiltersChange,
}: WorkViewProps) {
  const [librarySearch, setLibrarySearch] = useState('');
  function selectView(next: WorkTabId) {
    setLibrarySearch('');
    onTabChange(next);
  }

  return (
    <div className="jg-work-shell jg-artifacts">
      <div className="jg-work-header">
        <TabBar revealActive tabs={WORK_TABS} active={tab} onSelect={selectView} ariaLabel="Artifacts sections" />
        <label className="jg-work-jump">
          <ChevronDown size={16} aria-hidden="true" />
          <select aria-label="All artifact views" value={tab}
            onChange={event => selectView(event.target.value as WorkTabId)}>
            {WORK_TABS.map(({ id, label }) => <option key={id} value={id}>{label}</option>)}
          </select>
        </label>
      </div>
      <div className="jg-work-body" data-work-view={tab} key={tab} role="tabpanel"
        aria-label={WORK_TABS.find(item => item.id === tab)?.label}>
        <ErrorBoundary scope="Artifacts">
          <Suspense fallback={<p className="jg-plans-muted" role="status">Loading…</p>}>
            {tab === 'artifacts' ? (
              <ArtifactsHub
                gateway={gateway}
                onOpenTab={selectView}
                onFindAsset={label => {
                  setLibrarySearch(label);
                  onTabChange('library');
                }}
                filters={filters}
                onFiltersChange={onFiltersChange}
                onOpenChat={onOpenChat}
                onNavigate={onNavigate}
              />
            ) : tab === 'library' ? (
              <div className="nd-view">
                <NavLibrary gateway={gateway} go={onNavigate} initialQuery={librarySearch} />
              </div>
            ) : tab === 'live' ? (
              <LiveWorkHost onOpenChat={onOpenChat} />
            ) : tab === 'board' ? (
              <WorkReviewBridge sessionId={sessionId} openChat={() => onOpenChat()}>
                <LazyBoard
                  session={sessionId}
                  canJump={() => false}
                  onCoachDraft={(text) => {
                    appendReviewDraft(composerDraftStore, sessionId, text);
                    onOpenChat();
                  }}
                  onJump={() => onOpenChat()}
                />
                {gateway.workProfiles ? <WorkProfiles request={gateway.workProfiles} /> : null}
              </WorkReviewBridge>
            ) : tab === 'plans' ? (
              <ProjectsPlansTab />
            ) : tab === 'routines' ? (
              <NavRoutines gateway={gateway} go={onNavigate} back={() => onTabChange('artifacts')} />
            ) : tab === 'inbox' ? (
              <NavInbox gateway={gateway} go={onNavigate} back={() => onTabChange('artifacts')} />
            ) : (
              <LazyActivity onOpenOfficeWork={() => onTabChange('board')} />
            )}
          </Suspense>
        </ErrorBoundary>
      </div>
    </div>
  );
}
