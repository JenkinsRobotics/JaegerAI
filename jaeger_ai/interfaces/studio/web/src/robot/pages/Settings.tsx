// Settings: the avatar's stream, the players, and the hardware panel's calibration. The panel's values apply at
// once (the hardware stream reads them for every frame); the others are used from the next start, and say so.
import { useEffect, useRef, useState } from 'react';
import { saveSettings, settings as load, type Settings as All } from '../avatar.ts';
import type { Health } from '../agent.ts';
import './settings.css';

const ORDERS = ['RGB', 'GRB', 'BGR', 'RBG', 'GBR', 'BRG'];

// A number is saved when the field is left or Enter is pressed, never while it is being typed: "64" must not pass through 6.
function Field({ label, hint, value, onChange, ...input }: { label: string; hint?: string; value: number; onChange: (v: number) => Promise<boolean> } & Omit<React.InputHTMLAttributes<HTMLInputElement>, 'onChange' | 'value'>) {
  const [draft, setDraft] = useState<string | null>(null);
  const pending = useRef<{ draft: string } | null>(null);
  const commit = async (field: HTMLInputElement) => {
    if (draft === null || draft === pending.current?.draft) return;
    if (!draft || !field.validity.valid || (pending.current === null && field.valueAsNumber === value)) {
      setDraft(null);
      return;
    }
    const edit = { draft };
    pending.current = edit;
    const saved = await onChange(field.valueAsNumber);
    if (pending.current === edit) {
      pending.current = null;
      if (saved) setDraft(current => current === draft ? null : current);
    }
  };
  return <label>{label}<input type="number" value={draft ?? value} onChange={e => setDraft(e.target.value)}
    onBlur={e => void commit(e.currentTarget)} onKeyDown={e => {
      if (e.key === 'Enter') { e.preventDefault(); e.currentTarget.blur(); }
    }} {...input} />{hint ? <small>{hint}</small> : null}</label>;
}

export function Settings({ health }: { health: Health | null }) {
  const [s, setS] = useState<All | null>(null), [note, setNote] = useState('');
  const saves = useRef<Promise<unknown>>(Promise.resolve());
  useEffect(() => { load().then(r => setS(r.settings), () => setNote('Jaeger AI is not answering.')); }, []);
  if (!s) return <div className="settings"><p>{note || 'Loading…'}</p></div>;
  const change = (table: keyof All, key: string, value: unknown) => {
    const save = saves.current.then(async () => {
      try {
        const reply = await saveSettings({ [table]: { [key]: value } });
        if (reply.error) { setNote(reply.error); return false; }
        setS(reply.settings);
        setNote('Applied. The agent is still running.');
        return true;
      } catch {
        setNote('Jaeger AI is not answering.');
        return false;
      }
    });
    saves.current = save;
    return save;
  };
  return (
    <div className="settings">
      <header><h2>Display</h2>{note ? <p className="note" role="status">{note}</p> : null}</header>
      <section><h3>Hardware panel</h3><p>What the avatar's stream is converted to for the real display. These apply at once.</p>
        <div className="fields">
          <Field label="Width" aria-label="Width of hardware panel" value={s.panel.width} min={1} max={1024} onChange={v => change('panel', 'width', v)} />
          <Field label="Height" aria-label="Height of hardware panel" value={s.panel.height} min={1} max={1024} onChange={v => change('panel', 'height', v)} />
          <Field label="Brightness" hint="0 to 1" value={s.panel.brightness} min={0} max={1} step={0.05} onChange={v => change('panel', 'brightness', v)} />
          <Field label="Gamma" hint="LEDs want about 2.2" value={s.panel.gamma} min={0.5} max={4} step={0.1} onChange={v => change('panel', 'gamma', v)} />
          <label>Colour order<select value={s.panel.order} onChange={e => change('panel', 'order', e.target.value)}>{ORDERS.map(o => <option key={o}>{o}</option>)}</select></label>
          <label>Mounted turned<select value={s.panel.rotate ?? 0} onChange={e => change('panel', 'rotate', +e.target.value)}>{[0, 90, 180, 270].map(t => <option key={t} value={t}>{t}°</option>)}</select><small>clockwise</small></label>
          <label>Mounted mirrored<select value={s.panel.flip ? 'yes' : 'no'} onChange={e => change('panel', 'flip', e.target.value === 'yes')}><option>no</option><option>yes</option></select></label>
        </div></section>
      <section><h3>Avatar stream</h3><p>The size and rate the avatar is drawn at. Smaller is less to draw and move. Changes apply while the agent runs.</p>
        <div className="fields">
          <Field label="Width" aria-label="Width of avatar stream" value={s.stream.width ?? 512} min={32} max={1024} onChange={v => change('stream', 'width', v)} />
          <Field label="Height" aria-label="Height of avatar stream" value={s.stream.height ?? 512} min={32} max={1024} onChange={v => change('stream', 'height', v)} />
          <Field label="Frames a second" value={s.stream.fps ?? 30} min={1} max={60} onChange={v => change('stream', 'fps', v)} />
          <label>3D drawn with<select value={s.stream.gpu ?? 'webgpu'} onChange={e => change('stream', 'gpu', e.target.value)}><option value="webgpu">WebGPU</option><option value="webgl">WebGL</option></select><small>WebGPU falls back to WebGL where it is missing</small></label>
        </div></section>
      <section><h3>Avatar and players</h3>
        <div className="fields">
          <label>Avatar<input defaultValue={s.player.avatar ?? ''} placeholder="the pinned bundle" onBlur={e => {
            const name = e.target.value.trim();
            if (name !== (s.player.avatar ?? '')) void change('player', 'avatar', name);
          }} /><small>pack or pack/look; choose one in the Avatar library</small></label>
          <Field label="Most players at once" value={s.players.most ?? 4} min={1} max={8} onChange={v => change('players', 'most', v)} />
        </div></section>
      <section><h3>Agent</h3>
        <dl><dt>Brain</dt><dd>{health?.brain ?? '—'}</dd><dt>Voice</dt><dd>{health?.voice ?? '—'}</dd><dt>Hearing</dt><dd>{health?.hearing ?? '—'}</dd></dl>
        <p>The agent's model, voice and hearing are chosen when the robot starts; they are shown here, not changed here.</p></section>
    </div>
  );
}
