import { notifyRunEvent } from '../../../../../packages/jaeger-ui-features/src/runNotifications';
import { useEffect, useRef, useState } from 'react';

type Approval = { approval_id: string; tool_name: string; prompt: string; session_id?: string };
type Queued = { request_id: string; prompt: string };
type Snapshot = { active: boolean; queue: Queued[]; approvals: Approval[] };
const empty: Snapshot = { active: false, queue: [], approvals: [] };

async function request(path: string, init?: RequestInit) {
  const response = await fetch(path, init);
  const data = await response.json();
  if (!response.ok || data.ok === false) throw new Error(data.error || 'Gateway unavailable');
  return data;
}

export function useRunState(session?: string) {
  const seen = useRef(new Set<string>());
  const [snapshot, setSnapshot] = useState(empty);
  const [revision, setRevision] = useState(0);
  const [error, setError] = useState('');
  useEffect(() => {
    setSnapshot(empty);
    setError('');
  }, [session]);
  useEffect(() => {
    if (!session) return;
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    const id = encodeURIComponent(session);
    const poll = async () => {
      const init = { signal: controller.signal };
      try {
        // Poll all pending approvals across Main Chat and background workers so nothing is ever missed.
        const [state, pending] = await Promise.all([request('/v1/sessions/' + id + '/queue', init),
          request('/v1/approvals', init)]);
        if (!controller.signal.aborted) {
          const approvals: Approval[] = pending.approvals;
          for (const item of approvals) {
            if (!seen.current.has(item.approval_id)) {
              notifyRunEvent('approval.requested', 'jaeger-approval-' + item.approval_id);
            }
          }
          seen.current = new Set(approvals.map(item => item.approval_id));
          setSnapshot({ active: state.active, queue: state.queue, approvals: pending.approvals });
          setError('');
        }
      } catch {
        if (!controller.signal.aborted) setError('Queue and approvals unavailable. Reconnecting…');
      } finally { if (!controller.signal.aborted) timer = setTimeout(poll, 1800); }
    };
    void poll();
    return () => { controller.abort(); clearTimeout(timer); };
  }, [session, revision]);
  return { ...snapshot, session, error, refresh: () => setRevision(r => r + 1) };
}

export function RunControls({run}: {run: ReturnType<typeof useRunState>}) {
  const [busy, setBusy] = useState(false), [error, setError] = useState('');
  async function act(path: string, method: string, decision?: string, always?: boolean) {
    setBusy(true); setError('');
    try {
      const payload = decision ? (always ? {decision, always: true} : {decision}) : undefined;
      await request(path, {method, headers: {'Content-Type':'application/json', 'X-Jaeger': '1'},
        body: payload ? JSON.stringify(payload) : undefined});
      run.refresh();
    } catch (e) { setError((e as Error).message); } finally { setBusy(false); }
  }
  return <div className="nx-run-controls">
    {run.approvals.map(a => {
      const isSchedule = a.tool_name === 'schedule-proposal';
      const resolveUrl = '/v1/approvals/' + encodeURIComponent(a.approval_id) + '/resolve';
      return <div key={a.approval_id} className="nx-decision" role="alertdialog" aria-label={`${a.tool_name} permission request`}>
        <div className="nx-decision-head">
          <strong>Permission required · {a.tool_name}</strong>
          <span className="nx-decision-badge">Waiting for you</span>
        </div>
        <p className="nx-decision-prompt">{a.prompt}</p>
        <div className="nx-decision-actions">
          <button className="nx-btn-approve" disabled={busy}
            onClick={() => act(resolveUrl, 'POST', 'approve')}>Approve once</button>
          {!isSchedule && <button className="nx-btn-always" disabled={busy}
            onClick={() => act(resolveUrl, 'POST', 'allow_always', true)}>Always allow</button>}
          <button className="nx-btn-deny" disabled={busy}
            onClick={() => act(resolveUrl, 'POST', 'deny')}>Deny</button>
        </div>
      </div>;
    })}
    {run.queue.map(q => <div key={q.request_id} className="nx-queued">
      <span>Queued · {q.prompt.replace(/^\[In character: [\s\S]*?\]\n\n/, '')}</span>
      <button type="button" disabled={busy} onClick={() => act('/v1/sessions/' + encodeURIComponent(run.session!) + '/queue/' + encodeURIComponent(q.request_id) + '/steer', 'POST')}>Steer now</button>
      <button type="button" disabled={busy} onClick={() => act('/v1/sessions/' + encodeURIComponent(run.session!) + '/queue/' + encodeURIComponent(q.request_id), 'DELETE')}>Remove</button></div>)}
    {(error || run.error) && <small role="status">{error || run.error}</small>}
  </div>;
}
