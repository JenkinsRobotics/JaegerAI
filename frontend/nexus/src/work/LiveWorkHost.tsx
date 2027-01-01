// Pluggable Live Work host: one-click view switcher over the shared useLiveWorkFeed() stream.

import { Suspense, useState } from 'react';
import { RefreshCw } from 'lucide-react';
import { ViewEmptyState, ViewErrorState, ViewLoadingState } from '../ui/ViewState.tsx';
import { getLiveWorkView, listLiveWorkViews } from './liveWorkRegistry.ts';
import { useLiveWorkFeed } from './useLiveWorkFeed.ts';
import './live-work.css';

export interface LiveWorkHostProps {
  projectId?: string;
  initialViewId?: string;
  onOpenChat: (sessionId: string) => void;
}

export function LiveWorkHost({
  projectId,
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
        <div className="jg-live-switcher" role="group" aria-label="Live work view mode">
          {views.map((plugin) => (
            <button
              key={plugin.id}
              type="button"
              className="jg-live-switch-btn"
              aria-pressed={activePlugin?.id === plugin.id}
              onClick={() => setActiveViewId(plugin.id)}
            >
              {plugin.icon}
              <span>{plugin.label}</span>
            </button>
          ))}
        </div>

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

      {error && !snapshot ? null : ActiveComponent ? (
        <Suspense fallback={<ViewLoadingState title="Loading live work view…" />}>
          <ActiveComponent
            snapshot={snapshot}
            connection={connection}
            error={error}
            selectedPlanId={selectedPlanId}
            onSelectPlan={setSelectedPlanId}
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
