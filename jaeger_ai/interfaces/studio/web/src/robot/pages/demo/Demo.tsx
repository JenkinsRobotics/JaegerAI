// Pack demo: one look of one pack on a stage of its own, to see how it animates, what it offers and what files the
// pack holds. The stage is a virtual player: the avatar the agent wears does not change.
import { useEffect, useId, useLayoutEffect, useRef, useState, type KeyboardEvent } from 'react';
import { looks as loadLooks, popOut, type Look } from '../../players.ts';
import { DEMO_LOOK, packs as loadPacks, shelve, type Pack } from '../../packs.ts';
import { usePageVisible } from '../../StreamView';
import { Animate } from './Animate.tsx';
import { LookChecks } from './LookChecks.tsx';
import { PackFiles } from './PackFiles.tsx';
import { useDemoPlayer } from './useDemoPlayer.ts';
import './demo.css';

const SIZES = [128, 256, 512], TABS = ['Animate', 'Assets', 'Looks'] as const;

export function Demo() {
  const tabsId = useId();
  const [looks, setLooks] = useState<Look[]>([]), [rows, setRows] = useState<Pack[]>([]), [error, setError] = useState('');
  const [wanted] = useState(() => { const w = sessionStorage.getItem(DEMO_LOOK) ?? ''; sessionStorage.removeItem(DEMO_LOOK); return w; });
  const [pack, setPack] = useState(wanted.split('/')[0]), [key, setKey] = useState(wanted.split('/')[1] ?? ''), [size, setSize] = useState(512);
  const [tab, setTab] = useState<typeof TABS[number]>('Animate');
  const [message, setMessage] = useState<{ id: string; text: string }>();
  const currentPlayer = useRef<string | undefined>(undefined);
  useEffect(() => {
    loadLooks().then(all => { setLooks(all); setPack(p => p || all.find(l => l.body)?.pack || ''); }, e => setError(String(e.message)));
    loadPacks().then(setRows, () => undefined);
  }, []);
  const shelf = shelve(rows, looks), open = shelf.find(p => p.pack === pack);
  const bodies = open?.looks.filter(l => l.body) ?? [], look = bodies.find(l => l.key === key) ?? bodies[0];
  const { player, note } = useDemoPlayer(look ? `${look.pack}/${look.key}` : '', size), visible = usePageVisible();
  const playerId = player?.id;
  useLayoutEffect(() => {
    currentPlayer.current = playerId;
    return () => { currentPlayer.current = undefined; };
  }, [playerId]);
  const told = message?.id === playerId ? message?.text : '';

  function reportPlayerNote(id: string, text: string) {
    if (currentPlayer.current === id) setMessage({ id, text });
  }

  function moveTab(event: KeyboardEvent<HTMLDivElement>) {
    const current = TABS.indexOf(tab);
    const count = TABS.length;
    const positions: Record<string, number | undefined> = {
      ArrowLeft: (current + count - 1) % count, ArrowRight: (current + 1) % count, Home: 0, End: count - 1,
    };
    const next = positions[event.key];
    if (next === undefined) return;
    event.preventDefault();
    setTab(TABS[next]);
    event.currentTarget.querySelectorAll<HTMLButtonElement>('[role="tab"]')[next]?.focus();
  }

  return (
    <div className="demo">
      <div className="demo-bar">
        <h2 className="jg-page-title">Pack demo</h2>
        <label>Pack <select aria-label="Pack" value={pack} onChange={e => { setPack(e.target.value); setKey(''); }}>{shelf.map(p => <option key={p.pack} value={p.pack}>{p.name}</option>)}</select></label>
        <label>Look <select aria-label="Look" value={look?.key ?? ''} onChange={e => setKey(e.target.value)} disabled={!bodies.length}>{bodies.map(l => <option key={l.key} value={l.key}>{l.key.replaceAll('_', ' ')} · {l.adapter}</option>)}</select></label>
        <label>Size <select value={size} onChange={e => setSize(+e.target.value)}>{SIZES.map(s => <option key={s} value={s}>{s} × {s}</option>)}</select></label>
        <button className="ghost" disabled={!player} onClick={() => player && popOut(player).catch(e => reportPlayerNote(player.id, String(e.message)))}>Pop out</button>
      </div>
      <div className="demo-body">
        <div className="demo-stage">
          {player && visible ? <iframe src={player.viewer} title={`${player.look} on the demo stage`} /> : <p className="demo-dim">{error || note || (look ? 'Opening the look…' : open ? 'No look of this pack opens as a body. See Looks for the reason.' : 'Loading packs…')}</p>}
          <p className="demo-status" role="status">{told || player?.status || (player ? `${player.look} · ${player.size} × ${player.size} · ${player.fps} fps` : '')}</p>
        </div>
        <aside className="demo-side">
          <div className="demo-tabs" role="tablist" aria-label="Pack demo controls" onKeyDown={moveTab}>
            {TABS.map(t => <button key={t} type="button" role="tab" id={`${tabsId}-${t}`}
              aria-selected={tab === t} aria-controls={`${tabsId}-${t}-panel`}
              tabIndex={tab === t ? 0 : -1} onClick={() => setTab(t)}>{t}</button>)}
          </div>
          {TABS.map(t => (
            <div key={t} className="demo-pane" role="tabpanel" id={`${tabsId}-${t}-panel`}
              aria-labelledby={`${tabsId}-${t}`} hidden={tab !== t}>
              {t === 'Animate' ? (player ? <Animate key={player.id} player={player} onNote={text => reportPlayerNote(player.id, text)} /> : <p className="demo-dim">Controls appear when a look is on stage.</p>)
                : tab === t && open && (t === 'Assets' ? <PackFiles pack={open.pack} />
                  : <LookChecks pack={open} onStage={look?.key ?? ''} onShow={l => setKey(l.key)} />)}
            </div>
          ))}
        </aside>
      </div>
    </div>
  );
}
