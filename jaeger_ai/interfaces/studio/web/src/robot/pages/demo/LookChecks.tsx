// What the engine says about each look of the pack: whether it plays here, and why not when it does not.
import type { Look } from '../../players.ts';
import type { Shelf } from '../../packs.ts';

export function LookChecks({ pack, onStage, onShow }: { pack: Shelf; onStage: string; onShow: (l: Look) => void }) {
  return (
    <div className="demo-checks">
      <dl>
        <dt>Version</dt><dd>{pack.version || '—'}</dd>
        <dt>Author</dt><dd>{pack.author || '—'}</dd>
        <dt>License</dt><dd>{pack.license || '—'}</dd>
      </dl>
      {pack.description ? <p className="demo-dim">{pack.description}</p> : null}
      <ul>{pack.looks.map(l => (
        <li key={l.key}>
          <span className={l.body ? 'ok' : 'bad'} aria-hidden="true">{l.body ? '✓' : '!'}</span>
          <div><b>{l.key ? l.key.replaceAll('_', ' ') : 'unreadable'}</b>
            <small>{[l.format, l.adapter].filter(Boolean).join(' · ')}</small>
            <small>{l.body ? (l.playable ? 'Plays as clips and as a body.' : 'Plays as a live body through the renderer.') : l.reason}</small></div>
          {l.body ? <button className="ghost" disabled={onStage === l.key} onClick={() => onShow(l)}>{onStage === l.key ? 'On stage' : 'Show'}</button> : null}
        </li>))}</ul>
    </div>
  );
}
