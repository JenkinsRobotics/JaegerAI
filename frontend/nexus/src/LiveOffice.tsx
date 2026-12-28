// Live Office destination powered by the shared jaeger.work.live.v1 live feed and OfficeLiveWorkView adapter.
import { useState } from 'react';
import { Briefcase, MessageSquare, RefreshCw, Activity } from 'lucide-react';
import { PageHeader } from './ui/PageHeader.tsx';
import { useLiveWorkFeed } from './work/useLiveWorkFeed.ts';
import { OfficeLiveWorkView } from './work/OfficeLiveWorkView.tsx';

export function LiveOffice({
  onOpenChat,
  onOpenWork,
  onOpenLogs,
}: {
  onOpenChat: () => void;
  onOpenWork: () => void;
  onOpenLogs: () => void;
}) {
  const { snapshot, connection, error, refresh } = useLiveWorkFeed();
  const [selectedPlanId, setSelectedPlanId] = useState<string | null>(null);
  const runningCount = snapshot?.runs.length ?? 0;

  return (
    <div className="jg-work-shell">
      <PageHeader
        title="Live Office"
        subtitle="Real-time active runs, current tools, assigned steps, and system health"
        badge={runningCount + ' running'}
        actions={
          <>
            <button type="button" className="jg-plans-btn" onClick={onOpenChat}>
              <MessageSquare size={13} /> Chat
            </button>
            <button type="button" className="jg-plans-btn" onClick={onOpenWork}>
              <Briefcase size={13} /> Work
            </button>
            <button type="button" className="jg-plans-btn" onClick={onOpenLogs}>
              <Activity size={13} /> Activity
            </button>
            <button type="button" className="jg-plans-btn" onClick={refresh}>
              <RefreshCw size={13} /> Refresh
            </button>
          </>
        }
      />
      <div className="jg-work-body" style={{ padding: 20 }}>
        {error ? <div className="jg-plans-notice" role="alert" style={{ marginBottom: 12 }}>{error}</div> : null}
        <OfficeLiveWorkView
          snapshot={snapshot}
          connection={connection}
          error={error}
          selectedPlanId={selectedPlanId}
          onSelectPlan={setSelectedPlanId}
          onOpenChat={() => onOpenChat()}
        />
      </div>
    </div>
  );
}
