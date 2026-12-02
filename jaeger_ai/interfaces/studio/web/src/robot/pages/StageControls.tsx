// Under the stage: what the avatar is doing, and a button for everything she can be told. The buttons are the
// avatar's own offers, so they are always what the look on stage can do.
import { useEffect, useState } from 'react';
import { avatar as load, tell, type Avatar } from '../avatar.ts';
import './stage.css';

export function StageControls({ onStop }: { onStop: () => void }) {
  const [a, setA] = useState<Avatar | null>(null), [note, setNote] = useState('');
  useEffect(() => { const tick = () => load().then(setA); tick(); const t = setInterval(tick, 1000); return () => clearInterval(t); }, []);
  if (!a) return null;
  const send = (op: string, value?: string) => tell(op, value).then(r => setNote(r.ok ? '' : r.error ?? 'She cannot do that.'));
  const doing = a.state.speaking ? 'Speaking' : a.state.act || a.state.reaction || (a.state.emotion && a.state.emotion !== 'neutral' ? a.state.emotion : 'Here with you');
  const moves = [...a.offers.reactions.map(r => ['reaction', r]), ...a.offers.actions.map(m => ['act', m])];
  return (
    <div className="stage-controls">
      <div className="doing"><i className={`dot ${a.state.speaking ? 'busy' : 'ok'}`} /><b>{doing}</b>
        <span>{a.look}{a.stream ? ` · ${a.stream.width} × ${a.stream.height} · ${a.stream.fps} fps` : ''}</span>
        <button className="ghost" onClick={() => { onStop(); send('stop'); }}>Stop</button></div>
      {a.status ? <p className="note" role="alert">{a.status}</p> : null}
      {a.offers.emotions.length > 1 ? <div className="tell" aria-label="Emotions">{a.offers.emotions.map(e => <button key={e} className={a.state.emotion === e ? 'on' : ''} onClick={() => send('emotion', e)}>{e}</button>)}</div> : null}
      {moves.length ? <div className="tell" aria-label="Moves">{moves.map(([op, name]) => <button key={op + name} onClick={() => send(op, name)}>{name}</button>)}</div> : null}
      {note ? <p className="note" role="alert">{note}</p> : null}
    </div>
  );
}
