import { useEffect, useState } from 'react';
import { ArrowUpRight, ShieldAlert, X } from 'lucide-react';
import type { Gateway } from '../gateway/index.ts';
import type { RemoteHostRecord } from '../gateway/types.ts';
import { RemoteMachinesSection } from '../app-shell/RemoteMachinesSection.tsx';
import { TabBar, type TabItem } from '../ui/TabBar.tsx';
import { ModuleStatusTable } from './ModuleStatusTable.tsx';
import './status-sheet.css';

export type StatusSheetSection = 'overview' | 'machines' | 'modules';

export interface StatusSheetProps {
  open: boolean;
  initialSection?: StatusSheetSection;
  gateway: Gateway;
  activeModel?: string;
  gatewayConnected: boolean;
  pendingApprovals?: number;
  estopActive?: boolean;
  onToggleEstop?: () => void;
  onOpenSystemDiagnostics: () => void;
  onClose: () => void;
}

const SHEET_TABS: readonly TabItem<StatusSheetSection>[] = [
  { id: 'overview', label: 'Overview' },
  { id: 'machines', label: 'Machines' },
  { id: 'modules', label: '40-Module Status' },
];

export function StatusSheet({
  open,
  initialSection = 'overview',
  gateway,
  activeModel,
  gatewayConnected,
  pendingApprovals = 0,
  estopActive = false,
  onToggleEstop,
  onOpenSystemDiagnostics,
  onClose,
}: StatusSheetProps) {
  const [section, setSection] = useState<StatusSheetSection>(initialSection);
  const [healthText, setHealthText] = useState<string>(gatewayConnected ? 'Online' : 'Offline');
  const [version, setVersion] = useState<string>('');
  const [hosts, setHosts] = useState<RemoteHostRecord[]>([]);

  useEffect(() => {
    if (open) setSection(initialSection);
  }, [open, initialSection]);

  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        e.preventDefault();
        onClose();
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [open, onClose]);

  useEffect(() => {
    if (!open) return;
    let alive = true;
    gateway
      .health()
      .then((h) => {
        if (!alive) return;
        const rec = h as unknown as Record<string, unknown>;
        setHealthText(rec.ok !== false ? 'Online' : 'Degraded');
        setVersion(typeof rec.version === 'string' ? rec.version : '');
      })
      .catch(() => {
        if (alive) setHealthText('Unreachable');
      });
    gateway.settings
      ?.read('gateway')
      .then((d) => {
        if (!alive) return;
        const raw = (d as Record<string, unknown>).hosts ?? (d as Record<string, unknown>).remote_hosts;
        if (Array.isArray(raw)) setHosts(raw as RemoteHostRecord[]);
      })
      .catch(() => {});
    return () => {
      alive = false;
    };
  }, [open, gateway]);

  if (!open) return null;

  return (
    <div
      className="jg-status-backdrop"
      role="dialog"
      aria-modal="true"
      aria-label="Jaeger Status"
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div className="jg-status-sheet">
        <div className="jg-status-sheet-head">
          <h2>Jaeger Status</h2>
          <button type="button" className="jg-status-btn" onClick={onClose} aria-label="Close status sheet">
            <X size={14} /> Close
          </button>
        </div>

        <TabBar tabs={SHEET_TABS} active={section} onSelect={setSection} ariaLabel="Status sections" />

        <div className="jg-status-sheet-body">
          {section === 'overview' ? (
            <>
              <div className="jg-status-grid">
                <div className="jg-status-kv">
                  <span className="jg-status-kv-label">Gateway</span>
                  <span className="jg-status-kv-val">
                    {healthText}
                    {version ? ' · v' + version : ''}
                  </span>
                </div>
                <div className="jg-status-kv">
                  <span className="jg-status-kv-label">Active Model</span>
                  <span className="jg-status-kv-val">{activeModel || 'Default routing'}</span>
                </div>
                <div className="jg-status-kv">
                  <span className="jg-status-kv-label">Pending Approvals</span>
                  <span className="jg-status-kv-val">{pendingApprovals}</span>
                </div>
                <div className="jg-status-kv">
                  <span className="jg-status-kv-label">Connected Machines</span>
                  <span className="jg-status-kv-val">{hosts.length + 1} (This Mac + {hosts.length} remote)</span>
                </div>
              </div>

              <div className="jg-status-estop" data-active={estopActive ? 'true' : 'false'}>
                <div>
                  <strong>
                    <ShieldAlert size={14} style={{ verticalAlign: '-2px', marginRight: 6 }} />
                    Emergency Stop (E-Stop)
                  </strong>
                  <p className="jg-status-muted">
                    {estopActive
                      ? 'E-Stop is active. Autonomous runs and tool execution are halted.'
                      : 'Normal operation. Activate E-Stop to halt all active runs immediately.'}
                  </p>
                </div>
                {onToggleEstop ? (
                  <button
                    type="button"
                    className={estopActive ? 'jg-status-btn' : 'jg-status-btn jg-status-btn--danger'}
                    onClick={onToggleEstop}
                  >
                    {estopActive ? 'Clear E-Stop' : 'Activate E-Stop'}
                  </button>
                ) : null}
              </div>

              <div>
                <h3 style={{ margin: '0 0 8px', fontSize: 13 }}>Module Evidence Summary</h3>
                <ModuleStatusTable />
              </div>
            </>
          ) : null}

          {section === 'machines' ? (
            <RemoteMachinesSection gateway={gateway} localOnline={gatewayConnected} />
          ) : null}

          {section === 'modules' ? <ModuleStatusTable /> : null}
        </div>

        <div className="jg-status-sheet-foot">
          <span className="jg-status-muted">Read-only status view · live Gateway telemetry</span>
          <button
            type="button"
            className="jg-status-btn"
            onClick={() => {
              onClose();
              onOpenSystemDiagnostics();
            }}
          >
            System diagnostics <ArrowUpRight size={13} />
          </button>
        </div>
      </div>
    </div>
  );
}
