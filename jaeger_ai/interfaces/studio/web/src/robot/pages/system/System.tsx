// System: what is running. The agent, its voice and its hearing each say which module fills that part, on what
// compute, with which model. They are chosen when the app starts; this page shows them and can start the app again.
import { useEffect, useState } from 'react';
import { call, said } from '../../api.ts';
import '../pages.css';

type Part = Record<string, string | number | boolean | null>;
type Report = { runtime?: string; renderer?: string; ready: boolean; why: string; parts: Record<string, Part>; tools: number | null; context: number | null; avatar: string; can_restart: boolean };
const TITLES: Record<string, string> = { agent: 'Agent', voice: 'Voice', hearing: 'Hearing' };

export function System() {
  const [r, setR] = useState<Report | null>(null), [note, setNote] = useState('');
  useEffect(() => { const tick = () => call<Report>('system').then(setR, e => setNote(said(e))); tick(); const t = setInterval(tick, 3000); return () => clearInterval(t); }, []);
  if (!r) return <div className="tool-page"><p>{note || 'Loading…'}</p></div>;
  return (
    <div className="tool-page">
      <header><h2>System</h2><p>{r.ready ? 'The agent is ready.' : r.why || 'The agent is loading.'}</p></header>
      {note ? <p className="note" role="alert">{note}</p> : null}
      <div className="panel"><h3>Now</h3><dl>
        <dt>Avatar</dt><dd>{r.avatar || '—'}</dd><dt>Drawn with</dt><dd>{r.renderer || '—'}</dd><dt>Tools</dt><dd>{r.tools ?? '—'}</dd><dt>Context</dt><dd>{r.context ? `${r.context} tokens` : '—'}</dd></dl></div>
      {Object.entries(r.parts).map(([name, part]) => (
        <div className="panel" key={name}><h3>{TITLES[name] ?? name}</h3><dl>{Object.entries(part).map(([k, v]) => <><dt key={k}>{k.replaceAll('_', ' ')}</dt><dd key={k + 'v'}>{String(v)}</dd></>)}</dl></div>))}
      <div className="panel"><h3>{r.runtime === 'operator' ? 'Restart runtime' : 'Start again'}</h3>
        <p>{r.runtime === 'operator' ? 'Reloads the primary agent, speech and hearing with the saved configuration. Conversations and workspace files stay in place. Stop active tasks before restarting.' : 'Closes the app and opens it with the saved settings.'}</p>
        <button className="primary" disabled={!r.can_restart} onClick={() => call('app/restart', {}).catch(e => setNote(said(e)))}>{r.runtime === 'operator' ? 'Restart runtime' : 'Start again'}</button>
        {r.can_restart ? null : <small> Not available in this run (the app was started without its own window).</small>}</div>
    </div>
  );
}
