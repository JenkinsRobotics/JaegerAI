// The outputs as a table: one row each, with its switch.
import type { Output } from './outputs.ts';
import { OutputPreview } from './OutputPreview.tsx';

type Props = { outputs: Output[]; chosen: string; busy: boolean; onChoose: (id: string) => void; onSwitch: (o: Output, on: boolean) => void };

export function Switch({ output, onSwitch, busy }: { output: Output; busy: boolean; onSwitch: (o: Output, on: boolean) => void }) {
  return output.on === null ? <span aria-hidden="true">—</span>
    : <input type="checkbox" role="switch" className="output-switch" aria-label={`${output.name} on`} checked={output.on} disabled={busy} onClick={e => e.stopPropagation()} onChange={e => onSwitch(output, e.target.checked)} />;
}

export function OutputList({ outputs, chosen, onChoose, onSwitch, busy }: Props) {
  return (
    <table className="pack-list output-list">
      <thead><tr><th>Name</th><th>Type</th><th>Details</th><th>Status</th><th>On</th></tr></thead>
      <tbody>{outputs.map(o => (
        <tr key={o.id} aria-selected={chosen === o.id} onClick={() => onChoose(o.id)}>
          <td><button className="pack-name" onClick={e => { e.stopPropagation(); onChoose(o.id); }}>
            <span className="pack-thumb output-thumb"><OutputPreview output={o} viewer="" order="RGB" live={false} /></span>
            <span><b>{o.name}</b><small>{o.kind === 'display' ? 'Display' : 'Sound'}</small></span>
          </button></td>
          <td>{o.what}</td><td>{o.detail}</td><td>{o.status}</td>
          <td><Switch busy={busy} output={o} onSwitch={onSwitch} /></td>
        </tr>))}
      </tbody>
    </table>
  );
}
