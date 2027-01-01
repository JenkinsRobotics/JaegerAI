// Pluggable Live Work host: view selector over the shared useLiveWorkFeed() stream.

import { Suspense, useState } from 'react';
import { RefreshCw } from 'lucide-react';
import { ViewEmptyState, ViewErrorState, ViewLoadingState } from '../ui/ViewState.tsx';
import { getLiveWorkView, listLiveWorkViews } from './liveWorkRegistry.ts';
import { useLiveWorkFeed } from './useLiveWorkFeed.ts';
import './live-work.css';

export interface LiveWorkHostProps {
  projectId?: string;
  planId?: string;
  onOpenPlan?: (id: string, label: string) => void;
  initialViewId?: string;
  onOpenChat: (sessionId: string) => void;
}

export function LiveWorkHost({
  projectId, planId, onOpenPlan,
  initialViewId = 'checklist',
  onOpenChat,
}: LiveWorkHostProps) {
  const views = listLiveWorkViews();
  const [activeViewId, setActiveViewId] = useState<string>(() =>
    getLiveWorkView(initialViewId)?.id ?? views[0]?.id ?? 'checklist',
  );
  const [selectedPlanId, setSelectedPlanId] = useState<string | null>(null);
  const { snapshot, connection, error, refresh } = useLiveWorkFeed(
    projectId ? { projectId } : undefined,
  );

  const activePlugin = getLiveWorkView(activeViewId) ?? views[0];
  const ActiveComponent = activePlugin?.Component;

  return (
    <div className="jg-live-host">
      <div className="jg-live-toolbar">
        <select className="jg-work-filter" aria-label="Live work view mode" value={activePlugin?.id}
          onChange={event => setActiveViewId(event.target.value)}>
          {views.map(plugin => <option key={plugin.id} value={plugin.id}>{plugin.label}</option>)}
        </select>

        <div className="jg-live-toolbar-right">
          <span className={`jg-live-conn-pill jg-live-conn-pill--${connection}`}>
            <span className="jg-live-dot" aria-hidden="true" />
            {connection === 'live'
              ? 'Live'
              : connection === 'resyncing'
                ? 'Resyncing…'
                : connection === 'loading'
                  ? 'Connecting…'
                  : 'Disconnected'}
          </span>
          <button type="button" className="jg-live-action-btn" onClick={refresh}>
            <RefreshCw size={12} /> Refresh
          </button>
        </div>
      </div>

      {error ? (
        <ViewErrorState compact title="Live feed connection issue" message={error} onRetry={refresh} />
      ) : null}

      {error && !snapshot ? null : planId && snapshot && !snapshot.plans.some(plan => plan.plan_id === planId) ? (
        <ViewEmptyState title="Plan no longer live" description="Open Live runs to choose another plan." />
      ) : ActiveComponent ? (
        <Suspense fallback={<ViewLoadingState title="Loading live work view…" />}>
          <ActiveComponent
            snapshot={snapshot}
            connection={connection}
            error={error}
            selectedPlanId={planId ?? selectedPlanId}
            onSelectPlan={id => {
              const plan = snapshot?.plans.find(row => row.plan_id === id);
              if (plan && onOpenPlan) onOpenPlan(plan.plan_id, plan.title || plan.plan_id);
              else setSelectedPlanId(id);
            }}
            onOpenChat={onOpenChat}
          />
        </Suspense>
      ) : (
        <ViewEmptyState
          title="No live work views registered"
          description="Register a LiveWorkViewPlugin to inspect live agent work."
        />
      )}
    </div>
  );
}
