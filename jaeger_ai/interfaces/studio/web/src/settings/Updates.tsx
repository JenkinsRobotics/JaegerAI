import { useEffect, useState } from 'react';
import { api } from '../api';
import { SettingsPage } from '../SettingsPage';
import { LegacyUpgrade } from './LegacyUpgrade';
export type UpdateState = {
  version: string; product_name?: string; installation: string; can_install: boolean;
  can_restart?: boolean; releases: string; latest_release?: string; release_url?: string;
  update_available?: boolean; pending_version?: string; automatic: boolean;
  checking?: boolean; installing?: boolean; phase?: string; progress?: string; error?: string;
  release_error?: string; message?: string; extras: string[]; available_extras: string[];
  extras_source?: string; last_checked?: number; migration_available?: boolean;
};
export function Updates() {
  const [state, setState] = useState<UpdateState>(), [error, setError] = useState('');
  const [connectionError,setConnectionError]=useState('');
  const [busy, setBusy] = useState(false), [restarting, setRestarting] = useState(false);
  const [selected, setSelected] = useState<string[] | null>(null);
  const [automaticChoice, setAutomaticChoice] = useState<boolean | null>(null);
  const [reinstall, setReinstall] = useState(false);
  const [reviewed,setReviewed]=useState(false);
  async function refresh() {
    const next = await api<UpdateState>('/api/updates');
    setState(next);
    window.dispatchEvent(new Event('jaeger-update-status'));
    return next;
  }
  useEffect(() => {
    let live = true;
    async function read() {
      try {
        const next = await api<UpdateState>('/api/updates');
        if (live) { setState(next); setConnectionError(''); }
      } catch (e) { if (live && !restarting) setConnectionError(String(e)); }
    }
    void read();
    const timer = setInterval(() => void read(), 1500);
    return () => { live = false; clearInterval(timer); };
  }, [restarting]);
  async function action(path: string, body: unknown = {}) {
    setBusy(true); setError('');
    try { await api(path, body); await refresh(); }
    catch (e) { setError(String(e)); }
    finally { setBusy(false); }
  }
  async function changeAutomatic(automatic: boolean) {
    setAutomaticChoice(automatic);
    await action('/api/updates/preferences', { automatic });
    setAutomaticChoice(null);
  }
  async function restart() {
    setBusy(true); setError('');
    try {
      await api('/app/restart', {});
      setRestarting(true);
      // The native desktop reopens itself; a browser waits for the same endpoint.
      const expected = state?.pending_version?.replace(/^v/, '');
      for (let i = 0; i < 90; i++) {
        await new Promise(resolve => setTimeout(resolve, 1000));
        try {
          const next = await api<UpdateState>('/api/updates');
          if (next.phase === 'failed') { setState(next); setRestarting(false); return; }
          if (next.version === expected && !next.pending_version) { location.reload(); return; }
        } catch { /* the owned service is restarting */ }
      }
      setError('The restart is taking longer than expected. Reopen the app to inspect Updates.');
      setRestarting(false);
    } catch (e) { setError(String(e)); }
    finally { setBusy(false); }
  }
  const locked = busy || state?.installing || restarting;
  const extras = selected ?? state?.extras ?? [];
  const reviewRequired=state?.extras_source === 'review' && !reviewed;
  return <SettingsPage title="Updates" hint="Check, install and restart without changing your conversations or settings.">
    {(error || connectionError || state?.error) && <p role="alert">{error || connectionError || state?.error}</p>}
    {state && <section className="settings-section">
      <div className="setting-row"><b>{state.product_name || 'Jaeger Agent'} · Running version</b><span>{state.version}</span></div>
      <div className="setting-row"><b>Installation</b><span>{state.installation === 'package' ? 'Packaged application' : state.installation === 'source' ? 'Source checkout' : 'Managed by host application'}</span></div>
      <div className="setting-row"><label htmlFor="automatic-updates">Check automatically at startup and daily</label>
        <input id="automatic-updates" type="checkbox" checked={automaticChoice ?? state.automatic !== false} disabled={locked} onChange={e => void changeAutomatic(e.target.checked)}/></div>
      {state.latest_release && <div className="setting-row"><b>Latest release</b><a href={state.release_url} target="_blank" rel="noreferrer">{state.latest_release}</a></div>}
      {state.pending_version ? <p role="status">{state.pending_version} is prepared. You are still running {state.version} until restart.</p>
        : state.latest_release && !state.update_available && !state.installing && <p role="status">Up to date</p>}
      {state.release_error && <p role="status">{state.release_error}</p>}
      {state.progress && <p role="status">{restarting ? 'Restarting the application…' : state.progress}</p>}
      <p>{state.message}</p>
      {state.can_install && !state.pending_version && <details open={state.extras_source === 'review' ? true : undefined}><summary>Installation extras</summary>
        <p>{state.extras_source === 'recorded' ? 'Your saved installation profile is preserved.' : 'This older installation did not record requested extras. Review these suggestions from installed package requirements; your selection will be saved.'}</p>
        {(state.available_extras || []).map(extra => <label key={extra} className="setting-row"><span>{extra}</span><input type="checkbox" checked={extras.includes(extra)} disabled={locked} onChange={e => setSelected(e.target.checked ? [...extras,extra] : extras.filter(x=>x!==extra))}/></label>)}
        {state.extras_source === 'review' && <label className="setting-row"><span>I reviewed the extras for this installation</span><input type="checkbox" checked={reviewed} onChange={e=>setReviewed(e.target.checked)} disabled={locked}/></label>}
      </details>}
      <div className="settings-buttons">
        <button disabled={locked || state.checking} onClick={() => void action('/api/updates/check')}>{state.checking ? 'Checking…' : 'Check for updates'}</button>
        {state.can_install && state.latest_release && !state.pending_version && state.update_available && <button disabled={locked || reviewRequired} onClick={() => void action('/api/updates/install', {tag:state.latest_release,extras})}>{state.installing ? 'Preparing update…' : `Install ${state.latest_release}`}</button>}
        {state.can_restart && state.pending_version && <button disabled={locked} onClick={() => void restart()}>Restart now</button>}
        <a href={state.releases} target="_blank" rel="noreferrer">Releases ↗</a>
      </div>
      {state.can_install && state.latest_release && !state.update_available && !state.pending_version && <details><summary>Repair installation</summary>
        <p>Refetch this release and repair its selected dependencies in a separate environment.</p>
        <label><input type="checkbox" checked={reinstall} onChange={e => setReinstall(e.target.checked)} disabled={locked}/> Reinstall this release</label>
        <button disabled={locked || !reinstall || reviewRequired} onClick={() => void action('/api/updates/install', {tag:state.latest_release,extras,reinstall:true})}>Reinstall {state.latest_release}</button>
      </details>}
    </section>}
    {state?.migration_available !== false && <LegacyUpgrade/>}
  </SettingsPage>;
}
