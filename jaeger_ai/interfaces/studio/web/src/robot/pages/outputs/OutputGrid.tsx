// The outputs as cards: displays show what they show.
import type { Output } from './outputs.ts';
import { Switch } from './OutputList.tsx';
import { OutputPreview } from './OutputPreview.tsx';

type Props = { outputs: Output[]; chosen: string; busy: boolean; viewer: string; order: string; onChoose: (id: string) => void; onSwitch: (o: Output, on: boolean) => void };

export function OutputGrid({ outputs, chosen, viewer, order, onChoose, onSwitch, busy }: Props) {
  return (
    <div className="pack-gallery output-grid">{outputs.map(o => (
      <div key={o.id} className="pack-card" role="button" tabIndex={0} aria-pressed={chosen === o.id} onClick={() => onChoose(o.id)} onKeyDown={e => { if (e.target === e.currentTarget && (e.key === 'Enter' || e.key === ' ')) { e.preventDefault(); onChoose(o.id); } }}>
        <span className="pack-art output-art"><OutputPreview output={o} viewer={viewer} order={order} live /></span>
        <span className="output-line"><b>{o.name}</b><Switch busy={busy} output={o} onSwitch={onSwitch} /></span>
        <small>{o.what} · {o.detail}</small>
      </div>))}
    </div>
  );
}
