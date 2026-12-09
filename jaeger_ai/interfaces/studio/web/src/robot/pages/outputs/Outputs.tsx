// Outputs: where this robot shows and sounds, as one list. Displays are the hardware panel and virtual displays,
// all showing the avatar the agent wears; sound is the speaker and the microphone. Choosing an output shows its
// details, where it is switched, opened, changed or removed. Trying out a pack is the Pack demo page.
import { useEffect, useRef, useState } from 'react';
import { api } from '../../../api';
import { Icon } from '../../../app-shell/AppShell';
import type { Device, Settings } from '../../../types';
import { settings as loadRobot, type Panel } from '../../avatar.ts';
import { BarMenu } from '../library/BarMenu.tsx';
import '../library/library.css';
import { OutputDetails } from './OutputDetails.tsx';
import { OutputGrid } from './OutputGrid.tsx';
import { OutputList } from './OutputList.tsx';
import { listOutputs, shown as filter, type AudioDevice, type Kind, type Output, type Voice } from './outputs.ts';
import { added, canStartUp, closeWindow, load, openWindows, popOut, save, setStartup, startupDisplays, type VirtualDisplay } from './virtualDisplays.ts';
import './outputs.css';

type AvatarView = { enabled: boolean; url: string; renderer_url?: string; error: string };
type View = 'list' | 'grid';
const KINDS: [Kind | 'all', string][] = [['all', 'All'], ['display', 'Displays'], ['sound', 'Sound']];

export function Outputs({ go }: { go: (id: string) => void }) {
  const [avatar, setAvatar] = useState<AvatarView>(), [panel, setPanel] = useState<Panel | null>(null);
  const [voice, setVoice] = useState<Voice | null>(null), [devices, setDevices] = useState<AudioDevice[]>([]);
  const [displays, setDisplays] = useState(load), [open, setOpen] = useState<string[]>([]), [startup, setStartupIds] = useState<string[]>([]);
  const [kind, setKind] = useState<Kind | 'all'>('all'), [find, setFind] = useState(''), [chosen, setChosen] = useState('');
  const [view, setView] = useState<View>(() => (localStorage.getItem('outputs-view') === 'grid' ? 'grid' : 'list'));
  const [details, setDetails] = useState(() => localStorage.getItem('outputs-details') !== '0');
  const [note, setNote] = useState(''), [busy, setBusy] = useState(false);
  const pending = useRef(false);

  useEffect(() => {
    const slow = () => {
      api<AvatarView>('/api/avatar').then(setAvatar, () => undefined);
      loadRobot().then(r => setPanel(r.settings.panel ?? null), () => undefined);
      api<Settings>('/api/settings').then(s => setVoice(s.voice), () => undefined);
      api<Device>('/api/device').then(d => setDevices(d.audio_devices ?? []), () => undefined);
    };
    // Windows are opened and closed outside this page: the avatar view's button, a window's own close button.
    const fast = () => { setDisplays(load()); openWindows().then(setOpen, () => undefined); startupDisplays().then(setStartupIds, () => undefined); };
    slow(); fast();
    const timers = [setInterval(slow, 6000), setInterval(fast, 2000)];
    return () => timers.forEach(clearInterval);
  }, []);

  const all = listOutputs(panel, displays, open, startup, voice, devices), rows = filter(all, kind, find), picked = all.find(o => o.id === chosen);
  const keep = (next: VirtualDisplay[]) => setDisplays(save(next));
  const show = (v: View) => { setView(v); localStorage.setItem('outputs-view', v); };
  const run = async (action: () => Promise<void>) => {
    if (pending.current) return;
    pending.current = true; setBusy(true); setNote('');
    try { await action(); }
    catch (e) { setNote(e instanceof Error ? e.message : String(e)); }
    finally { pending.current = false; setBusy(false); }
  };
  const saveVoice = (patch: Partial<Voice>) => run(async () => {
    setVoice((await api<{ settings: Settings }>('/api/chat/settings', { voice: patch })).settings.voice);
  });
  const flip = (o: Output, on: boolean) => {
    const display = displays.find(d => d.id === o.id);
    if (display) void run(async () => { await (on ? popOut(display) : closeWindow(display.id)); setOpen(await openWindows()); });
    else if (o.type === 'speaker') {
      // Starting the shared pipeline must not resume a previously configured microphone.
      void saveVoice(on && voice?.enabled === false
        ? { enabled: true, speak_replies: true, microphone_enabled: false }
        : { speak_replies: on });
    } else if (o.type === 'microphone') {
      void saveVoice(on && voice?.enabled === false
        ? { enabled: true, microphone_enabled: true, speak_replies: false }
        : { microphone_enabled: on });
    }
  };
  const create = () => { const next = added(displays, 512); keep(next); setChosen(next[next.length - 1].id); setDetails(true); localStorage.setItem('outputs-details', '1'); setFind(''); setKind(k => (k === 'sound' ? 'all' : k)); };
  const remove = (d: VirtualDisplay) => { void run(async () => { setStartupIds(await setStartup(d, false)); await closeWindow(d.id); keep(displays.filter(r => r.id !== d.id)); setChosen(''); }); };
  const viewer = avatar?.renderer_url || avatar?.url || '';   // the avatar's own page: it draws without another window open

  return (
    <div className="library outputs">
      <div className="library-bar">
        <div className="chips" role="group" aria-label="Kind of output">{KINDS.map(([k, label]) => <button key={k} aria-pressed={kind === k} onClick={() => setKind(k)}>{label}</button>)}</div>
        <input type="search" placeholder="Filter outputs" value={find} onChange={e => setFind(e.target.value)} aria-label="Filter outputs" />
        <span className="library-tools">
          <button className="bar-button" disabled={busy} onClick={create}><Icon name="plus" /><span>New display</span></button>
          <BarMenu label="View" icon={view === 'list' ? 'list' : 'dashboard'} value={view} onChoose={show}
            options={[{ id: 'list', label: 'List view', icon: 'list' }, { id: 'grid', label: 'Grid view', icon: 'dashboard' }]} />
          <button className="bar-button" aria-pressed={details} onClick={() => { setDetails(!details); localStorage.setItem('outputs-details', details ? '0' : '1'); }}><Icon name="sidebar-right" /><span>Details</span></button>
        </span>
      </div>
      {note ? <p className="note" role="alert">{note}</p> : null}
      <div className="library-body">
        <div className="library-main">
          {view === 'list' ? <OutputList outputs={rows} chosen={chosen} busy={busy} onChoose={setChosen} onSwitch={flip} />
            : <OutputGrid outputs={rows} chosen={chosen} busy={busy} viewer={viewer} order={panel?.order ?? 'RGB'} onChoose={setChosen} onSwitch={flip} />}
          {all.length && !rows.length ? <p className="library-none">No output matches.</p> : null}
        </div>
        {details ? <aside className="pack-details output-details" aria-label="Details">
          {picked ? <OutputDetails output={picked} viewer={viewer} panel={panel} display={displays.find(d => d.id === picked.id)} startup={startup.includes(picked.id)} canStartUp={canStartUp()}
              voice={voice} devices={devices} busy={busy} onSwitch={flip} onVoice={p => void saveVoice(p)} go={go} onRemove={remove}
              onDisplay={d => keep(displays.map(r => (r.id === d.id ? d : r)))}
              onStartup={(d, on) => void run(async () => { if (on && !open.includes(d.id)) await popOut(d); setStartupIds(await setStartup(d, on)); setOpen(await openWindows()); })} />
            : <p className="pack-nothing"><Icon name="display" />Select an output to see its details.</p>}
        </aside> : null}
      </div>
    </div>
  );
}
