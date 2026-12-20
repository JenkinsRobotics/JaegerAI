// Replaceable Hermes-style Remote Machines collapsible section for the left sidebar & mobile drawer.
// Wired exclusively through Gateway (src/gateway/*) to H23 /v1/peers and /v1/remote/hosts.
import { useCallback, useEffect, useState } from 'react';
import { Check, ChevronDown, ChevronRight, RefreshCw } from 'lucide-react';
import type { Gateway, PeerLinkRecord, RemoteHostRecord } from '../gateway/types.ts';
import {
  formatMachineMeta,
  loadSelectedMachineId,
  mergeRemoteMachines,
  resolveSelectedMachineId,
  saveSelectedMachineId,
  summarizeMachines,
  type RemoteMachine,
} from './remote-machines.ts';
import './remote-machines.css';

const OPEN_STORAGE_KEY = 'nx-shell-jaeger-ai-remote-machines';
const POLL_INTERVAL_MS = 30_000;

function readOpenPref(): boolean {
  try {
    const v = localStorage.getItem(OPEN_STORAGE_KEY);
    return v ? v === '1' : true;
  } catch {
    return true;
  }
}

function writeOpenPref(open: boolean): void {
  try {
    localStorage.setItem(OPEN_STORAGE_KEY, open ? '1' : '0');
  } catch {
    // Device preference only.
  }
}

export type RemoteMachinesSectionProps = {
  gateway: Gateway;
  localLabel?: string;
  localOnline: boolean;
  onSelectMachine?: (machine: RemoteMachine) => void;
};

export function RemoteMachinesSection({
  gateway,
  localLabel = 'Mac Studio',
  localOnline,
  onSelectMachine,
}: RemoteMachinesSectionProps) {
  const [open, setOpen] = useState<boolean>(readOpenPref);
  const [loading, setLoading] = useState<boolean>(false);
  const [peers, setPeers] = useState<PeerLinkRecord[]>([]);
  const [remoteHosts, setRemoteHosts] = useState<RemoteHostRecord[]>([]);
  const [errorNote, setErrorNote] = useState<string>('');
  const [selectedId, setSelectedId] = useState<string>(() => loadSelectedMachineId() ?? 'local:this-host');

  const refresh = useCallback(async () => {
    setLoading(true);
    let hadError = false;
    const [peerRes, remoteRes] = await Promise.allSettled([
      gateway.listPeers ? gateway.listPeers() : Promise.resolve({ peers: [], summary: { total: 0, enabled: 0, online: 0 } }),
      gateway.listRemoteHosts ? gateway.listRemoteHosts() : Promise.resolve([]),
    ]);
    if (peerRes.status === 'fulfilled') {
      setPeers(peerRes.value.peers);
    } else {
      hadError = true;
    }
    if (remoteRes.status === 'fulfilled') {
      setRemoteHosts(remoteRes.value);
    } else if (!gateway.listPeers) {
      hadError = true;
    }
    setErrorNote(hadError && !localOnline ? 'Offline — local host only' : '');
    setLoading(false);
  }, [gateway, localOnline]);

  useEffect(() => {
    void refresh();
    const timer = setInterval(() => void refresh(), POLL_INTERVAL_MS);
    return () => clearInterval(timer);
  }, [refresh]);

  const machines = mergeRemoteMachines({
    localLabel,
    localOnline,
    peers,
    remoteHosts,
  });
  const activeId = resolveSelectedMachineId(machines, selectedId);
  const summary = summarizeMachines(machines);

  const toggle = () => {
    setOpen((prev) => {
      const next = !prev;
      writeOpenPref(next);
      return next;
    });
  };

  const pick = (machine: RemoteMachine) => {
    setSelectedId(machine.id);
    saveSelectedMachineId(machine.id);
    onSelectMachine?.(machine);
    try {
      window.dispatchEvent(new CustomEvent('jaeger:active-machine-changed', { detail: machine }));
    } catch {
      // Ignore in non-DOM environments.
    }
  };

  return (
    <section className="nx-machines" aria-label="Remote Machines" data-testid="remote-machines-section">
      <div className="nx-machines-head">
        <button
          type="button"
          className="nx-machines-toggle"
          aria-expanded={open}
          aria-controls="nexus-remote-machines-list"
          onClick={toggle}
        >
          {open ? <ChevronDown size={14} aria-hidden="true" /> : <ChevronRight size={14} aria-hidden="true" />}
          <span className="nx-machines-title">Remote Machines</span>
          <span className="nx-machines-count" aria-label={`${summary.online} of ${summary.total} online`}>
            {summary.online}/{summary.total}
          </span>
        </button>
        <button
          type="button"
          className="nx-machines-refresh"
          aria-label="Refresh remote machines"
          title="Refresh remote machines"
          disabled={loading}
          onClick={() => void refresh()}
        >
          <RefreshCw size={13} aria-hidden="true" />
        </button>
      </div>
      <div id="nexus-remote-machines-list" className="nx-machines-list" role="listbox" aria-label="Available hosts" hidden={!open}>
        {machines.map((machine) => {
          const active = machine.id === activeId;
          const meta = formatMachineMeta(machine);
          const tip = machine.host ? machine.label + ' · ' + meta + ' (' + machine.host + ')' : machine.label + ' · ' + meta;
          return (
            <button
              key={machine.id}
              type="button"
              role="option"
              aria-selected={active}
              data-active={active ? 'true' : 'false'}
              data-machine-id={machine.id}
              data-machine-status={machine.status}
              className="nx-machine-row"
              title={tip}
              onClick={() => pick(machine)}
            >
              <span className="nx-machine-dot" data-status={machine.status} aria-hidden="true" />
              <span className="nx-machine-info">
                <span className="nx-machine-name">{machine.label}</span>
                <span className="nx-machine-meta">{meta}</span>
              </span>
              {active ? <Check size={14} className="nx-machine-check" aria-hidden="true" /> : null}
            </button>
          );
        })}
        {loading && machines.length <= 1 ? (
          <p className="nx-machines-note" role="status">Checking remote hosts…</p>
        ) : null}
        {!loading && errorNote ? (
          <p className="nx-machines-note" role="status">{errorNote}</p>
        ) : null}
        {!loading && !errorNote && machines.length <= 1 ? (
          <p className="nx-machines-note">No remote peers registered yet.</p>
        ) : null}
      </div>
    </section>
  );
}
