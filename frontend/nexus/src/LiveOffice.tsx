// Lightweight optional Live Office status panel (3D isometric diorama, VRM performer controls,
// and vanity CPU/GPU/RAM widgets removed; live multi-agent status preserved).
import { useEffect, useState } from 'react';
import { Bot, Briefcase, MessageSquare, RefreshCw, Activity } from 'lucide-react';
import { workRequest } from './gateway/work.ts';
import { PageHeader } from './ui/PageHeader.tsx';

type LiveSubagent = {
  agent_id: string;
  role: string;
  title?: string;
  task?: string;
  status: string;
  started_at?: number;
  summary?: string;
};

export function LiveOffice({
  onOpenChat,
  onOpenWork,
  onOpenLogs,
}: {
  onOpenChat: () => void;
  onOpenWork: () => void;
  onOpenLogs: () => void;
}) {
  const [agents, setAgents] = useState<LiveSubagent[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [tick, setTick] = useState(0);

  useEffect(() => {
    let alive = true;
    setLoading(true);
    setError(null);
    workRequest<{ subagents?: LiveSubagent[] }>('/v1/autonomy/subagents')
      .then((res) => {
        if (!alive) return;
        setAgents(Array.isArray(res.subagents) ? res.subagents : []);
        setLoading(false);
      })
      .catch((err: unknown) => {
        if (!alive) return;
        setError(err instanceof Error ? err.message : 'Unable to reach Gateway');
        setLoading(false);
      });
    const timer = setInterval(() => setTick((t) => t + 1), 15000);
    return () => {
      alive = false;
      clearInterval(timer);
    };
  }, [tick]);

  const running = agents.filter((a) => a.status === 'running');
  const recent = agents.filter((a) => a.status !== 'running').slice(0, 12);

  return (
    <div className="jg-work-shell">
      <PageHeader
        title="Live Office"
        subtitle="Lightweight live agent status panel"
        badge={running.length + ' running'}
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
            <button type="button" className="jg-plans-btn" onClick={() => setTick((t) => t + 1)}>
              <RefreshCw size={13} /> Refresh
            </button>
          </>
        }
      />
      <div className="jg-work-body" style={{ padding: 20, display: 'flex', flexDirection: 'column', gap: 16 }}>
        {error ? <div className="jg-plans-notice" role="alert">{error}</div> : null}
        {loading && agents.length === 0 ? (
          <p className="jg-plans-muted">Loading active agents…</p>
        ) : (
          <>
            <section className="jg-plans-main">
              <div className="jg-plans-head">
                <h2><Bot size={14} style={{ verticalAlign: '-2px', marginRight: 6 }} />Active Agents ({running.length})</h2>
              </div>
              {running.length === 0 ? (
                <p className="jg-plans-muted">No agents currently running.</p>
              ) : (
                running.map((a) => (
                  <div key={a.agent_id} className="jg-plans-card">
                    <div className="jg-plans-card-head">
                      <strong>{a.title || a.role}</strong>
                      <span className="jg-plans-muted">{a.role.replaceAll('_', ' ')} · running</span>
                    </div>
                    {a.task ? <p className="jg-plans-muted">{a.task.slice(0, 180)}</p> : null}
                  </div>
                ))
              )}
            </section>

            <section className="jg-plans-main">
              <div className="jg-plans-head">
                <h2>Recent Runs ({recent.length})</h2>
              </div>
              {recent.length === 0 ? (
                <p className="jg-plans-muted">No recent completed runs.</p>
              ) : (
                recent.map((a) => (
                  <div key={a.agent_id} className="jg-plans-card">
                    <div className="jg-plans-card-head">
                      <strong>{a.title || a.role}</strong>
                      <span className="jg-plans-muted">{a.role.replaceAll('_', ' ')} · {a.status}</span>
                    </div>
                    {a.summary ? <p className="jg-plans-muted">{a.summary.slice(0, 180)}</p> : null}
                  </div>
                ))
              )}
            </section>
          </>
        )}
      </div>
    </div>
  );
}
