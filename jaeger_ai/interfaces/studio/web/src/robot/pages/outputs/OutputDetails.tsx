// The chosen output in full, with everything that can be changed about it.
import type { Panel } from '../../avatar.ts';
import { deviceName, type AudioDevice, type Output, type Voice } from './outputs.ts';
import { OutputPreview } from './OutputPreview.tsx';
import { SIZES, type VirtualDisplay } from './virtualDisplays.ts';

type Props = {
  output: Output; viewer: string; panel: Panel | null; display?: VirtualDisplay; startup: boolean; canStartUp: boolean;
  voice: Voice | null; devices: AudioDevice[]; busy: boolean;
  onSwitch: (o: Output, on: boolean) => void; onDisplay: (d: VirtualDisplay) => void; onStartup: (d: VirtualDisplay, on: boolean) => void;
  onRemove: (d: VirtualDisplay) => void; onVoice: (patch: Partial<Voice>) => void; go: (id: string) => void;
};

export function OutputDetails({ output, viewer, panel, display, startup, canStartUp, voice, devices, busy, onSwitch, onDisplay, onStartup, onRemove, onVoice, go }: Props) {
  const sound = output.type === 'speaker' || output.type === 'microphone', input = output.type === 'microphone';
  const chosen = voice ? (input ? voice.input_device : voice.output_device) : null;
  return (
    <>
      <div className="output-art output-big"><OutputPreview output={output} viewer={viewer} order={panel?.order ?? 'RGB'} live /></div>
      <h3>{output.name}</h3>
      <p>{output.what} · {output.status}</p>
      {output.on !== null ? <label className="output-field"><span>{output.type === 'virtual' ? 'Open in a window' : input ? 'Listen on this microphone' : 'Speak replies'}</span>
        <input type="checkbox" role="switch" className="output-switch" checked={output.on} disabled={busy} onChange={e => onSwitch(output, e.target.checked)} /></label> : null}
      {display ? <>
        <label className="output-field"><span>Name</span><input disabled={busy} value={display.name} maxLength={40} onChange={e => onDisplay({ ...display, name: e.target.value })} /></label>
        <label className="output-field"><span>Size</span><select disabled={busy} value={display.size} onChange={e => onDisplay({ ...display, size: +e.target.value })}>{SIZES.map(s => <option key={s} value={s}>{s} × {s}</option>)}</select></label>
        {canStartUp ? <label className="output-field"><span>Open at startup, where I leave it</span><input type="checkbox" role="switch" className="output-switch" disabled={busy} checked={startup} onChange={e => onStartup(display, e.target.checked)} /></label> : null}
        <button className="ghost" disabled={busy} onClick={() => onRemove(display)}>Remove display</button>
      </> : null}
      {sound && voice ? <>
        <label className="output-field"><span>Device</span>
          <select value={chosen ?? ''} disabled={busy} onChange={e => onVoice({ [input ? 'input_device' : 'output_device']: e.target.value === '' ? null : Number(e.target.value) })}>
            <option value="">System default</option>
            {devices.filter(d => (input ? d.inputs : d.outputs) > 0).map(d => <option key={d.id} value={d.id}>{d.name}</option>)}
            {chosen !== null && chosen !== '' && !devices.some(d => d.id === Number(chosen)) ? <option value={chosen}>{deviceName(devices, chosen)}</option> : null}
          </select></label>
        <dl><dt>{input ? 'Hearing model' : 'Voice'}</dt><dd>{input ? voice.hearing : voice.voice}</dd></dl>
        <button className="ghost" onClick={() => go('voice')}>More in Voice settings</button>
      </> : null}
      {output.type === 'panel' && panel ? <>
        <dl>
          <dt>Size</dt><dd>{panel.width} × {panel.height}</dd>
          <dt>Colour order</dt><dd>{panel.order}</dd>
          <dt>Brightness</dt><dd>{panel.brightness}</dd>
          <dt>Gamma</dt><dd>{panel.gamma}</dd>
          <dt>Rotation</dt><dd>{panel.rotate}°{panel.flip ? ', flipped' : ''}</dd>
          <dt>Driver reads</dt><dd><code>/hardware/stream</code></dd>
        </dl>
        <button className="ghost" onClick={() => go('display-settings')}>Change in Display settings</button>
      </> : null}
    </>
  );
}
