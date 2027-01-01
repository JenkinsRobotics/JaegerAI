import { useWindowChoice } from '../ui/windowChoice.ts';
import { lazy, Suspense, useEffect } from 'react';
import {
  Activity,
  Briefcase,
  Clock,
  FileText,
  Inbox as InboxIcon,
  Layers,
  ListChecks,
  Radio,
} from 'lucide-react';
import type { Gateway } from '../gateway/index.ts';
import { PageHeader } from '../ui/PageHeader.tsx';
import { TabBar, type TabItem } from '../ui/TabBar.tsx';
import { ArtifactsHub } from './ArtifactsHub.tsx';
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

const LazyBoard = lazy(() => import('../Work.tsx').then((m) => ({ default: m.Work })));
const LazyActivity = lazy(() => import('../Logs.tsx').then((m) => ({ default: m.Logs })));

export const WORK_TABS = ['artifacts', 'library', 'live', 'board', 'plans', 'routines', 'inbox', 'activity'] as const;
export type WorkTabId = typeof WORK_TABS[number];

type PrimaryArtifactsTab = 'artifacts' | 'in_progress' | 'library' | 'automations' | 'inbox';

const PRIMARY_TABS: readonly TabItem<PrimaryArtifactsTab>[] = [
  { id: 'artifacts', label: 'Overview', icon: <Layers size={14} strokeWidth={1.8} /> },
  { id: 'in_progress', label: 'In Progress', icon: <Briefcase size={14} strokeWidth={1.8} /> },
  { id: 'library', label: 'Assets & Docs', icon: <FileText size={14} strokeWidth={1.8} /> },
  { id: 'automations', label: 'Automations', icon: <Clock size={14} strokeWidth={1.8} /> },
  { id: 'inbox', label: 'Inbox', icon: <InboxIcon size={14} strokeWidth={1.8} /> },
];

const IN_PROGRESS_SUBTABS: readonly TabItem<'board' | 'live' | 'plans'>[] = [
  { id: 'board', label: 'Board', icon: <Briefcase size={13} strokeWidth={1.8} /> },
  { id: 'live', label: 'Live Runs', icon: <Radio size={13} strokeWidth={1.8} /> },
  { id: 'plans', label: 'Projects & Plans', icon: <ListChecks size={13} strokeWidth={1.8} /> },
];

const AUTOMATIONS_SUBTABS: readonly TabItem<'routines' | 'activity'>[] = [
  { id: 'routines', label: 'Routines', icon: <Clock size={13} strokeWidth={1.8} /> },
  { id: 'activity', label: 'Activity Log', icon: <Activity size={13} strokeWidth={1.8} /> },
];

function resolvePrimaryTab(tab: WorkTabId): PrimaryArtifactsTab {
  if (tab === 'live' || tab === 'board' || tab === 'plans') return 'in_progress';
  if (tab === 'routines' || tab === 'activity') return 'automations';
  return tab;
}

export interface WorkViewProps {
  tab: WorkTabId;
  onTabChange: (tab: WorkTabId) => void;
  gateway: Gateway;
  sessionId?: string;
  onOpenChat: (sessionId?: string) => void;
  onNavigate: (dest: string) => void;
}

export function WorkView({
  tab,
  onTabChange,
  gateway,
  sessionId,
  onOpenChat,
  onNavigate,
}: WorkViewProps) {
  const primary = resolvePrimaryTab(tab);
  const [progress, rememberProgress] = useWindowChoice('artifacts.progress', IN_PROGRESS_SUBTABS.map(t => t.id), 'board');
  const [automation, rememberAutomation] = useWindowChoice('artifacts.automation', AUTOMATIONS_SUBTABS.map(t => t.id), 'routines');
  useEffect(() => {
    if (tab === 'live' || tab === 'plans' || tab === 'board') rememberProgress(tab);
    if (tab === 'activity' || tab === 'routines') rememberAutomation(tab);
  }, [tab, rememberProgress, rememberAutomation]);

  function handlePrimarySelect(next: PrimaryArtifactsTab) {
    if (next === 'in_progress') {
      onTabChange(progress);
      return;
    }
    if (next === 'automations') {
      onTabChange(automation);
      return;
    }
    onTabChange(next);
  }

  return (
    <div className="jg-work-shell">
      <PageHeader
        title="Artifacts"
        actions={
          primary === 'library' || primary === 'artifacts' ? (
            <button
              type="button"
              className="jg-plans-btn"
              onClick={() => onNavigate('settings:memory')}
            >
              Memory settings →
            </button>
          ) : undefined
        }
      />
      <TabBar
        tabs={PRIMARY_TABS}
        active={primary}
        onSelect={handlePrimarySelect}
        ariaLabel="Artifacts sections"
      />

      {primary === 'in_progress' && (
        <TabBar
          tabs={IN_PROGRESS_SUBTABS}
          active={tab === 'live' || tab === 'plans' ? tab : 'board'}
          onSelect={(next) => onTabChange(next)}
          ariaLabel="In progress views"
          className="jg-work-subbar"
        />
      )}

      {primary === 'automations' && (
        <TabBar
          tabs={AUTOMATIONS_SUBTABS}
          active={tab === 'activity' ? 'activity' : 'routines'}
          onSelect={(next) => onTabChange(next)}
          ariaLabel="Automations views"
          className="jg-work-subbar"
        />
      )}

      <div className="jg-work-body" data-work-view={tab}>
        <Suspense fallback={<div className="jg-plans-muted" style={{ padding: 20 }}>Loading…</div>}>
          {tab === 'artifacts' ? (
            <ArtifactsHub
              gateway={gateway}
              onOpenTab={(next) => onTabChange(next)}
              onOpenChat={onOpenChat}
              onNavigate={onNavigate}
            />
          ) : tab === 'library' ? (
            <div className="nd-view" style={{ flex: 1, minHeight: 0 }} key="library">
              <NavLibrary gateway={gateway} go={onNavigate} back={() => onTabChange('artifacts')} />
            </div>
          ) : tab === 'live' ? (
            <LiveWorkHost onOpenChat={(sid) => onOpenChat(sid)} />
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
      </div>
    </div>
  );
}
