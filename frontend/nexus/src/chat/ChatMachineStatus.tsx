// Focused Lego component: compact live Agent Machine Status indicator in the Chat tab.
// Consumes the typed src/gateway/machine-status.ts adapter. Click opens the live StatusSheet via jaeger:open-status.
import { useEffect, useState } from 'react';
import { Monitor } from 'lucide-react';
import type { Gateway } from '../gateway/index.ts';
import {
  formatMachineStatusBadge,
  resolveAgentMachineStatus,
  type AgentMachineStatusSnapshot,
} from '../gateway/machine-status.ts';
import type { ConnectionState } from './state.ts';
import { openChatMachineStatusSheet } from './chat-machine-status-action.ts';
import './chat-machine-status.css';

export type ChatMachineStatusProps = {
  gateway: Gateway;
  connection: ConnectionState;
  onOpenMachine?: () => void;
  pollIntervalMs?: number;
};

const INITIAL_SNAPSHOT: AgentMachineStatusSnapshot = {
  hostLabel: 'Mac Studio',
  tone: 'checking',
  statusText: 'Checking…',
  onlineCount: 0,
  totalCount: 1,
};

export function ChatMachineStatus({
  gateway,
  connection,
  onOpenMachine,
  pollIntervalMs = 20_000,
}: ChatMachineStatusProps) {
  const [snap, setSnap] = useState<AgentMachineStatusSnapshot>(INITIAL_SNAPSHOT);

  useEffect(() => {
    let alive = true;
    const refresh = () => {
      if (typeof document !== 'undefined' && document.hidden) return;
      void resolveAgentMachineStatus(gateway)
        .then((next) => {
          if (alive) setSnap(next);
        })
        .catch(() => {
          if (alive) {
            setSnap((prev) => ({
              ...prev,
              tone: 'offline',
              statusText: 'Offline',
              onlineCount: 0,
            }));
          }
        });
    };
    refresh();
    const timer = pollIntervalMs > 0 ? setInterval(refresh, pollIntervalMs) : null;
    return () => {
      alive = false;
      if (timer) clearInterval(timer);
    };
  }, [gateway, connection, pollIntervalMs]);

  const badge = formatMachineStatusBadge(snap);

  return (
    <button
      type="button"
      className="nx-chat-machine-status"
      data-tone={snap.tone}
      title={badge.title}
      aria-label={badge.title}
      onClick={() => { openChatMachineStatusSheet(); onOpenMachine?.(); }}
    >
      <span className="nx-chat-machine-dot" aria-hidden="true" />
      <Monitor size={12} aria-hidden="true" />
      <span className="nx-chat-machine-host">{badge.label}</span>
      <span className="nx-chat-machine-meta">{badge.meta}</span>
    </button>
  );
}
