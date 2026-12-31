import { useEffect, useState } from 'react';
import type { Gateway } from '../gateway/index.ts';

/** Render real session events, never message content, tool arguments, or a pretend terminal. */
export function EventLog({ gateway }: { gateway: Gateway }) {
  const [entries, setEntries] = useState<string[]>([]);
  useEffect(() => gateway.onEvent((event) => {
    if (event.type === 'message.delta' || event.type === 'history') return;
    const detail = 'state' in event ? event.state : 'tool' in event ? event.tool : '';
    const entry = `${new Date().toLocaleTimeString()}  ${event.type} ${detail}`;
    setEntries((old) => [entry, ...old].slice(0, 100));
  }), [gateway]);
  return (
    <div className="nx-events">
      {entries.length ? entries.map((line, i) => <div key={i}>{line}</div>) : 'Waiting for chat activity…'}
    </div>
  );
}
