// What an output looks like: the panel's own stream, the avatar for a virtual display, an icon for sound.
import { Icon } from '../../../app-shell/AppShell';
import { StreamView, usePageVisible } from '../../StreamView.tsx';
import type { Output } from './outputs.ts';

export function OutputPreview({ output, viewer, order, live }: { output: Output; viewer: string; order: string; live: boolean }) {
  const visible = usePageVisible();
  if (output.type === 'panel') return live ? <StreamView url="hardware/stream" order={order} label="Hardware panel" /> : <Icon name="display" />;
  if (output.type === 'virtual') return live && viewer && visible ? <iframe src={viewer} title={`${output.name}: the avatar`} /> : <Icon name="window" />;
  return <Icon name={output.type === 'speaker' ? 'audio' : 'mic'} />;
}
