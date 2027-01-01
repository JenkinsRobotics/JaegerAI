import { useEffect, useRef, useState } from 'react';
import type { TabProps } from './shared';

import { UI_VERSION } from '../status/model.ts';
type Target = 'client' | 'backend';
const text = (value: unknown) => typeof value === 'string' && value.trim() !== 'unknown' ? value.trim() : '';

function VersionRow({gateway, target, version}: Pick<TabProps, 'gateway'> & {target: Target; version: string}) {
  const api = gateway?.footer;
  const [release, setRelease] = useState<{latest:string; notes:string; available:boolean} | null>(null);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState('');
  const [notes, setNotes] = useState(false);
  const [confirm, setConfirm] = useState(false);
  const request = useRef(0);
  useEffect(() => {
    setRelease(null); setConfirm(false); setNotes(false); setMessage(''); setBusy(false);
    return () => { request.current++; };
  }, [gateway, target]);

  async function check() {
    const id = ++request.current;
    setBusy(true); setMessage('Checking…'); setConfirm(false); setRelease(null);
    try {
      const result = await api?.updates(target);
      if (!result || !text(result.latest) || typeof result.available !== 'boolean') throw Error();
      if (id !== request.current) return;
      setRelease(result);
      setMessage(`${result.available ? `Available: ${result.latest}` : 'Up to date'} · Checked ${new Date().toLocaleTimeString()}`);
    } catch {
      if (id === request.current) setMessage('Update check unavailable.');
    } finally {
      if (id === request.current) setBusy(false);
    }
  }

  async function apply() {
    if (!api || !release?.available || !confirm) return;
    const id = ++request.current;
    setBusy(true); setConfirm(false); setMessage('Requesting update…');
    try {
      await api.apply(target, release.latest);
      if (id === request.current) {
        setRelease(null); setNotes(false); setMessage('Update requested. Installation has not been verified.');
      }
    } catch {
      if (id === request.current) setMessage('Update request not confirmed.');
    } finally {
      if (id === request.current) setBusy(false);
    }
  }

  return <div className="ns-line">
    <div><strong>{target === 'client' ? 'JaegerAI Nexus' : 'Jaeger gateway'}</strong>
      <p aria-live="polite">{version ? `Version ${version}` : 'Version unavailable'}{message && ` · ${message}`}</p>
      {notes && !busy && <p style={{whiteSpace:'pre-wrap'}}>{text(release?.notes) || 'Release notes unavailable.'}</p>}
      {confirm && <p>Request the update to {release?.latest}?</p>}
    </div>
    {target === 'client' && <button type="button" disabled={busy} aria-expanded={notes} onClick={() => {
      if (!notes && !release) void check();
      setNotes(!notes);
    }}>What’s new</button>}
    {confirm ? <>
      <button type="button" onClick={() => setConfirm(false)}>Cancel</button>
      <button type="button" onClick={apply}>Confirm update</button>
    </> : <>
      <button type="button" disabled={busy} onClick={check}>Check for updates</button>
      {release?.available && <button type="button" disabled={busy} onClick={() => setConfirm(true)}>Update now</button>}
    </>}
  </div>;
}

export default function Page({gateway,open}:TabProps) {
  const [version,setVersion] = useState('')
  useEffect(() => {
    let live=true
    gateway.health().then(result=>{ if(live)setVersion(text(result?.version)) }).catch(()=>{if(live)setVersion('')})
    return ()=>{live=false}
  },[gateway])
  return <section><h2>Installed versions</h2><div className="ns-card">
    <VersionRow gateway={gateway} target="client" version={UI_VERSION}/>
    <VersionRow gateway={gateway} target="backend" version={version}/>
    <button className="ns-row" onClick={()=>open('system')}>System diagnostics</button>
  </div></section>
}
