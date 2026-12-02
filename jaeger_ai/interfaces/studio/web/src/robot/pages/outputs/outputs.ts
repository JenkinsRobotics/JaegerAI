// Every output of this robot as one list: the hardware panel, virtual displays, the speaker and the microphone.
import type { Device, Settings } from '../../../types';
import type { Panel } from '../../avatar.ts';
import type { VirtualDisplay } from './virtualDisplays.ts';

export type Kind = 'display' | 'sound';
export type Output = {
  id: string; kind: Kind; type: 'panel' | 'virtual' | 'speaker' | 'microphone'; name: string;
  /** What kind of thing it is, in words. */
  what: string;
  /** Size or device. */
  detail: string;
  /** On, off, or null when it has no switch. */
  on: boolean | null;
  status: string;
};
export type Voice = Settings['voice'];
export type AudioDevice = Device['audio_devices'][number];

export const deviceName = (devices: AudioDevice[], chosen: string | number | null) =>
  chosen === null || chosen === '' ? 'System default' : devices.find(d => d.id === Number(chosen))?.name ?? `Device ${chosen} (not connected)`;

export function listOutputs(panel: Panel | null, displays: VirtualDisplay[], open: string[], startup: string[], voice: Voice | null, devices: AudioDevice[]): Output[] {
  const rows: Output[] = [];
  if (panel) rows.push({ id: 'panel', kind: 'display', type: 'panel', name: 'Hardware panel', what: 'Physical panel', detail: `${panel.width} × ${panel.height} · ${panel.order}`, on: null, status: 'Panel configured' });
  for (const d of displays) {
    const shown = open.includes(d.id);
    rows.push({ id: d.id, kind: 'display', type: 'virtual', name: d.name, what: 'Virtual display', detail: `${d.size} × ${d.size}`, on: shown,
      status: `${shown ? 'Open in a window' : 'Closed'}${startup.includes(d.id) ? ' · opens at startup' : ''}` });
  }
  if (voice) {
    const speaking = voice.enabled && voice.speak_replies, listening = voice.enabled && voice.microphone_enabled;
    rows.push({ id: 'speaker', kind: 'sound', type: 'speaker', name: 'Speaker', what: 'Sound output', detail: deviceName(devices, voice.output_device), on: speaking, status: speaking ? 'Replies are spoken' : 'Silent' });
    rows.push({ id: 'microphone', kind: 'sound', type: 'microphone', name: 'Microphone', what: 'Sound input', detail: deviceName(devices, voice.input_device), on: listening, status: listening ? 'Listening' : 'Not listening' });
  }
  return rows;
}

export const shown = (rows: Output[], kind: Kind | 'all', find: string) => {
  const words = find.trim().toLowerCase();
  return rows.filter(r => (kind === 'all' || r.kind === kind) && (!words || `${r.name} ${r.what} ${r.detail}`.toLowerCase().includes(words)));
};
