import { useEffect, useRef, useState } from 'react';
import type { TabProps } from './shared';

type Info = Record<string, unknown>;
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
  const settings = gateway?.settings;
  const [info, setInfo] = useState<Info>({});
  const [version, setVersion] = useState('');
  const [feedback, setFeedback] = useState('');
  const [busy, setBusy] = useState(false);
  const generation = useRef(0);
  useEffect(() => {
    let active = true;
    setVersion(''); setInfo({}); setFeedback(''); setBusy(false);
    async function refresh() {
      try {
        const health = await gateway?.health();
        if (active) setVersion(text(health?.version));
      } catch { /* Keep the unavailable label. */ }
    }
    async function read() {
      try {
        const data = await settings?.read('about');
        if (active && data && data.ok !== false && !data.error) setInfo(data);
      } catch { /* Gateway health remains independent of settings. */ }
    }
    void refresh(); void read();
    return () => { active = false; generation.current++; };
  }, [gateway, settings]);

  async function action(name: string, input?: Info) {
    const id = generation.current;
    setBusy(true); setFeedback('');
    try {
      const result = await settings?.action('about', name, input);
      if (id !== generation.current) return;
      if (!result || result.ok === false || result.error || result.available === false) throw Error();
      if (name === 'uninstall_summary') {
        const summary = text(result.summary);
        if (!summary) throw Error();
        setFeedback(summary);
      } else {
        const data = await settings?.read('about');
        if (id !== generation.current) return;
        if (!data || data.ok === false || data.available === false || data.error || data[name] !== input?.[name]) throw Error();
        setInfo(data);
      }
    } catch {
      if (id === generation.current) setFeedback(name === 'uninstall_summary' ? 'Uninstall options unavailable.' : 'Update preference not confirmed.');
    } finally {
      if (id === generation.current) setBusy(false);
    }
  }

  const channel = text(info.channel);
  const choices = Array.isArray(info.channels) ? info.channels.map(text).filter(Boolean) : [];
  const details = [['Build', info.build], ['Commit', info.commit], ['Platform', info.platform], ['Architecture', info.arch]] as const;
  return <>
    <section><h2>Version</h2><div className="ns-card">
      <VersionRow gateway={gateway} target="client" version={text(info.appVersion)} />
      <VersionRow gateway={gateway} target="backend" version={version || text(info.backendVersion)} />
      {channel && <div className="ns-line"><div><strong>Update channel</strong><p>{channel}</p></div>
        {choices.includes(channel) && choices.length > 1 && <select aria-label="Update channel" disabled={busy} value={channel} onChange={event => {
          const next = event.target.value;
          if (window.confirm(`Switch JaegerAI Nexus to ${next}?`)) void action('channel', {channel: next});
        }}>{choices.map(choice => <option key={choice}>{choice}</option>)}</select>}
      </div>}
      {typeof info.prestage === 'boolean' && <div className="ns-line"><div><strong>Prepare updates in the background</strong><p>Download updates before you install them.</p></div>
        <input type="checkbox" aria-label="Prepare updates in the background" disabled={busy} checked={info.prestage} onChange={event => void action('prestage', {prestage: event.target.checked})} />
      </div>}
    </div></section>
    {details.some(([,value]) => text(value)) && <details><summary>Advanced</summary><div className="ns-card">
      {details.map(([label,value]) => text(value) && <div key={label} className="ns-line"><div><strong>{label}</strong><p>{text(value)}</p></div></div>)}
    </div></details>}
    <section><h2>Uninstall</h2><div className="ns-card"><div className="ns-line">
      <div><strong>Uninstall JaegerAI</strong><p>Review removal options for this installation.</p></div>
      <button type="button" disabled={busy} onClick={() => void action('uninstall_summary')}>Review options</button>
    </div></div></section>
    <p role="status">{busy ? 'Checking…' : feedback}</p>
  </>;
}
