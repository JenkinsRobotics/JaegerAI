// Everything the look on stage can be told: its emotions, reactions, actions and clips, its mouth and where it looks.
import { useRef, useState, type KeyboardEvent, type PointerEvent } from 'react';
import { said } from '../../api.ts';
import { control, type Player } from '../../players.ts';

export function Animate({ player, onNote }: { player: Player; onNote: (text: string) => void }) {
  const [emotion, setEmotion] = useState(''), [talking, setTalking] = useState(false), [jaw, setJaw] = useState(0), last = useRef(0);
  const tell = (op: string, value?: unknown) => control(player.id, op, value).then(r => onNote(r.ok ? '' : r.error ?? 'The look refused that.'), e => onNote(said(e)));
  const { emotions, reactions, actions } = player.offers, clips = Object.keys(player.offers.clips ?? {});
  const gazePosition = useRef<[number, number]>([0, 0]);
  const clamp = (value: number) => Math.max(-1, Math.min(1, value));
  const aim = (x: number, y: number) => {
    gazePosition.current = [clamp(x), clamp(y)];
    void tell('gaze', gazePosition.current);
  };

  const gaze = (e: PointerEvent<HTMLDivElement>) => {
    if (e.timeStamp - last.current < 80) return;   // a few times a second is all a face needs
    last.current = e.timeStamp;
    const box = e.currentTarget.getBoundingClientRect();
    aim(((e.clientX - box.left) / box.width) * 2 - 1, ((e.clientY - box.top) / box.height) * 2 - 1);
  };

  function keyboardGaze(event: KeyboardEvent<HTMLDivElement>) {
    const [x, y] = gazePosition.current;
    const positions: Record<string, [number, number] | undefined> = {
      ArrowLeft: [x - 0.2, y], ArrowRight: [x + 0.2, y],
      ArrowUp: [x, y - 0.2], ArrowDown: [x, y + 0.2], Home: [0, 0],
    };
    const next = positions[event.key];
    if (!next) return;
    event.preventDefault();
    aim(...next);
  }
  const group = (title: string, names: string[], op: string, chosen?: string) => names.length ? (
    <section><h4>{title} <small>{names.length}</small></h4>
      <div className="demo-buttons">{names.map(n => <button key={n} aria-pressed={chosen === undefined ? undefined : chosen === n} onClick={() => { if (op === 'emotion') setEmotion(n); void tell(op, n); }}>{n.replaceAll('_', ' ')}</button>)}</div>
    </section>) : null;
  const nothing = !emotions.length && !reactions.length && !actions.length && !clips.length;
  return (
    <div className="demo-animate">
      {nothing ? <p className="demo-dim">{player.status || 'This look has not said what it offers yet. Emotions and actions appear here when its page has loaded.'}</p> : null}
      {group('Emotions', emotions, 'emotion', emotion)}
      {group('Reactions', reactions, 'reaction')}
      {group('Actions', actions, 'act')}
      {group('Clips', clips, 'clip')}
      <section><h4>Mouth</h4>
        <label className="demo-row"><input type="checkbox" checked={talking} onChange={e => { setTalking(e.target.checked); void tell('speaking', e.target.checked); }} /> Speaking</label>
        <label className="demo-row">Jaw <input type="range" min="0" max="1" step="0.05" value={jaw} onChange={e => { setJaw(+e.target.value); void tell('jaw', +e.target.value); }} /><output>{jaw.toFixed(2)}</output></label>
      </section>
      <section><h4>Gaze</h4>
        <div className="demo-gaze" onPointerMove={gaze} onPointerLeave={() => aim(0, 0)}
          onKeyDown={keyboardGaze} role="group" tabIndex={0} aria-label="Preview gaze">
          Move the pointer or use arrow keys. Home centers the gaze.
        </div>
      </section>
      <section><button className="ghost" onClick={() => { gazePosition.current = [0, 0]; setTalking(false); setJaw(0); setEmotion(''); void tell('stop'); }}>Stop everything</button></section>
    </div>
  );
}
