import { lazy, Suspense } from 'react';
import { Briefcase, Clock, Inbox as InboxIcon, ListChecks, Activity, Radio } from 'lucide-react';
import type { Gateway } from '../gateway/index.ts';
import { PageHeader } from '../ui/PageHeader.tsx';
import { TabBar, type TabItem } from '../ui/TabBar.tsx';
import { ProjectsPlansTab } from './ProjectsPlansTab.tsx';
import { LiveWorkHost } from './LiveWorkHost.tsx';
import { WorkReviewBridge } from './WorkReviewBridge.tsx';
import { WorkProfiles } from './WorkProfiles.tsx';
import { appendReviewDraft } from './reviewDraft.ts';
import { composerDraftStore } from '../chat/composer-store.ts';
import NavRoutines from '../destinations/routines.tsx';
import NavInbox from '../destinations/inbox.tsx';
import './work-tabs.css';

const LazyBoard = lazy(() => import('../Work.tsx').then((m) => ({ default: m.Work })));
const LazyActivity = lazy(() => import('../Logs.tsx').then((m) => ({ default: m.Logs })));

export type WorkTabId = 'live' | 'board' | 'plans' | 'routines' | 'inbox' | 'activity';

const WORK_TABS: readonly TabItem<WorkTabId>[] = [
  { id: 'live', label: 'Live', icon: <Radio size={14} strokeWidth={1.8} /> },
  { id: 'board', label: 'Board', icon: <Briefcase size={14} strokeWidth={1.8} /> },
  { id: 'plans', label: 'Projects & Plans', icon: <ListChecks size={14} strokeWidth={1.8} /> },
  { id: 'routines', label: 'Routines', icon: <Clock size={14} strokeWidth={1.8} /> },
  { id: 'inbox', label: 'Inbox', icon: <InboxIcon size={14} strokeWidth={1.8} /> },
  { id: 'activity', label: 'Activity', icon: <Activity size={14} strokeWidth={1.8} /> },
];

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
  return (
    <div className="jg-work-shell">
      <PageHeader
        title="Work"
      />
      <TabBar tabs={WORK_TABS} active={tab} onSelect={onTabChange} ariaLabel="Work sections" />
      <div className="jg-work-body" data-work-view={tab}>
        <Suspense fallback={<div className="jg-plans-muted" style={{ padding: 20 }}>Loading…</div>}>
          {tab === 'live' ? (
            <LiveWorkHost onOpenChat={(sid) => onOpenChat(sid)} />
          ) : tab === 'board' ? (
            <WorkReviewBridge sessionId={sessionId} openChat={() => onOpenChat()}>
              <LazyBoard
                session={sessionId}
                canJump={() => false}
                onCoachDraft={(text) => { appendReviewDraft(composerDraftStore, sessionId, text); onOpenChat(); }}
                onJump={() => onOpenChat()}
              />
              {gateway.workProfiles ? <WorkProfiles request={gateway.workProfiles} /> : null}
            </WorkReviewBridge>
          ) : tab === 'plans' ? (
            <ProjectsPlansTab />
          ) : tab === 'routines' ? (
            <NavRoutines gateway={gateway} go={onNavigate} back={() => onTabChange('board')} />
          ) : tab === 'inbox' ? (
            <NavInbox gateway={gateway} go={onNavigate} back={() => onTabChange('board')} />
          ) : (
            <LazyActivity onOpenOfficeWork={() => onTabChange('board')} />
          )}
        </Suspense>
      </div>
    </div>
  );
}
