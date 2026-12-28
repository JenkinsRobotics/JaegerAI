import { useState, type ReactNode } from 'react';
import { FooterIcon } from './FooterIcon.tsx';
import type { FooterAPI } from '../gateway/index.ts';
import type { useStatusBar } from './useStatusBar.ts';
import { FooterMenu, type Target } from './FooterMenu.tsx';
import { Activity, OctagonAlert } from 'lucide-react';
import { estopChipLabel, loadStatusCollapsed, saveStatusCollapsed, workspaceLabel, versionChipLabel } from './model.ts';
import { isFullAccessMode, TRUST_TIERS } from '../chat/live-plan.ts';
import { openStatusSheet } from './statusEvents.ts';
import './status.css';

const browserStorage = (): Storage | null => { try { return window.localStorage; } catch { return null; } };

function ToggleGlyph(): ReactNode {
  return (
    <svg className="nx-sb-glyph" viewBox="0 0 13.3333 13.3333" aria-hidden="true" focusable="false">
      <path d="M1.33333 0H12V1.33333H1.33333V0ZM0 1.33333H1.33333V12H0V1.33333ZM12 1.33333H13.3333V12H12V1.33333ZM1.33333 12H12V13.3333H1.33333V12ZM1.33333 8H12V9.33333H1.33333V8Z" fill="currentColor" />
    </svg>
  );
}

const labels = {
  workspace: 'Workspace',
  status: 'Status',
  trust: 'Trust tier',
  estop: 'E-Stop',
  approvals: 'Approvals',
  client: 'Client version',
  backend: 'Backend version',
};
type Id = keyof typeof labels;
const ids = Object.keys(labels) as Id[];
const fixed = (id: Id) => id === 'client' || id === 'backend';
const defaults = { order: ids, visible: ['workspace', 'status', 'trust', 'estop', 'approvals', 'client', 'backend'] as Id[] };
const prefKey = 'nexus.status.items.v4';

function preferences() {
  try {
    const stored = JSON.parse(browserStorage()?.getItem(prefKey) ?? 'null');
    if (Array.isArray(stored?.order) && Array.isArray(stored?.visible)) {
      const order = Array.from(new Set<Id>([...stored.order, ...ids])).filter((id) => ids.includes(id) && !fixed(id));
      return { order: order.concat(ids.filter(fixed)), visible: ids.filter((id) => stored.visible.includes(id)) };
    }
  } catch { /* Ignore invalid storage. */ }
  return defaults;
}

export type StatusBarProps = {
  bar: ReturnType<typeof useStatusBar>;
  sid: string | null;
  api?: FooterAPI;
  target: Target | null;
  open: (target: Target | null) => void;
  intro: () => void;
  files: () => void;
};

export function StatusBar({ bar, sid, api, target, open, intro, files }: StatusBarProps) {
  const { facts, pending, cwd, executionMode, canSetExecutionMode, setExecutionMode } = bar;
  const [collapsed, setCollapsed] = useState(() => loadStatusCollapsed(browserStorage()));
  const [prefs, setPrefs] = useState(preferences);
  const [trustBusy, setTrustBusy] = useState(false);
  const visible = prefs.order.filter((id) => prefs.visible.includes(id) || (id === 'estop' && Boolean(facts.estop?.active)));

  function save(next: typeof defaults) {
    setPrefs(next);
    try { browserStorage()?.setItem(prefKey, JSON.stringify(next)); } catch { /* Session only. */ }
  }

  function move(from: Id, to: Id) {
    if (!ids.includes(from) || !to || from === to || fixed(from) || fixed(to)) return;
    const order = prefs.order.filter((id) => id !== from);
    order.splice(prefs.order.indexOf(to), 0, from);
    save({ ...prefs, order });
  }

  function chip(id: Id) {
    const shared = { key: id, className: 'nx-sb-chip', 'data-chip': id, draggable: !fixed(id) };
    const { key, ...attrs } = shared;
    const drag = {
      onDragStart: (e: React.DragEvent) => e.dataTransfer.setData('application/x-nexus-chip', id),
      onDragOver: (e: React.DragEvent) => { if (!fixed(id) && e.dataTransfer.types.includes('application/x-nexus-chip')) e.preventDefault(); },
      onDrop: (e: React.DragEvent) => { e.preventDefault(); move(e.dataTransfer.getData('application/x-nexus-chip') as Id, id); },
      onKeyDown: (e: React.KeyboardEvent) => {
        if (e.altKey && (e.key === 'ArrowLeft' || e.key === 'ArrowRight')) {
          e.preventDefault();
          move(id, visible[visible.indexOf(id) + (e.key === 'ArrowLeft' ? -1 : 1)]);
        }
      },
    };

    if (id === 'status') {
      const online = facts.healthy !== false;
      return (
        <button
          key={key}
          type="button"
          {...attrs}
          {...drag}
          data-tone={online ? 'ok' : 'warn'}
          title="Open Jaeger Status, machines & 40-module health"
          onClick={() => openStatusSheet({ section: 'overview' })}
        >
          <Activity size={12} aria-hidden="true" />
          <span>{online ? 'Status' : 'Status · Offline'}</span>
        </button>
      );
    }

    if (id === 'trust') {
      if (!executionMode || !canSetExecutionMode) return null;
      const currentMode = String(executionMode.autonomyMode || '').trim().toLowerCase();
      const full = isFullAccessMode(currentMode);
      return (
        <div key={key} className="jg-trust-seg" data-chip="trust" role="group" aria-label="Execution trust tier">
          <span className="jg-trust-label">Trust</span>
          {TRUST_TIERS.map((tier) => (
            <button
              key={tier.id}
              type="button"
              className="jg-trust-btn"
              data-tier={tier.id}
              title={tier.hint}
              disabled={trustBusy}
              aria-pressed={currentMode === tier.id}
              onClick={() => {
                if (trustBusy || currentMode === tier.id) return;
                setTrustBusy(true);
                void setExecutionMode(tier.id).catch(() => {}).finally(() => setTrustBusy(false));
              }}
            >
              {tier.label}
            </button>
          ))}
          {full && <span className="jg-trust-full" title="Full host access active — click Ask, Edits, or Auto to step down">Full</span>}
        </div>
      );
    }

    return (
      <button
        key={key}
        type="button"
        {...attrs}
        {...drag}
        aria-haspopup="dialog"
        aria-expanded={target?.panel === id}
        title={id === 'workspace' ? cwd || labels[id] : id === 'estop' && facts.estop?.active ? (facts.estop.reason ? 'E-Stop active: ' + facts.estop.reason : 'E-Stop active: dispatch & routines paused') : labels[id]}
        data-pending={(id === 'approvals' && pending > 0) || undefined}
        data-tone={id === 'approvals' ? (facts.approvalsMode === 'Off' || facts.approvalsMode === 'unknown' ? 'warn' : 'ok') : undefined}
        data-active={(id === 'estop' && facts.estop?.active) || undefined}
        onClick={(e) => open(target?.panel === id ? null : { panel: id, anchor: e.currentTarget })}
      >
        {id === 'workspace' ? (
          <><FooterIcon name="folder" size={12} /><span>{workspaceLabel(cwd)}</span></>
        ) : id === 'approvals' ? (
          <><FooterIcon name="shield" size={13} /><span>{facts.approvalsMode === 'unknown' ? 'Unknown' : facts.approvalsMode}</span>{pending > 0 && <b className="nx-sb-count">{pending}</b>}</>
        ) : id === 'estop' ? (
          <><OctagonAlert size={13} aria-hidden="true" /><span>{estopChipLabel(facts.estop)}</span></>
        ) : (
          <><FooterIcon name="hash" size={12} /><span>{versionChipLabel(id, id === 'client' ? facts.uiVersion : facts.version)}</span></>
        )}
      </button>
    );
  }

  const customize = (
    <>
      <h3>Status bar</h3>
      {prefs.order.map((id) => (
        <label key={id}>
          <input
            type="checkbox"
            checked={prefs.visible.includes(id)}
            onChange={(e) => save({ ...prefs, visible: e.target.checked ? [...visible, id] : visible.filter((i) => i !== id) })}
          />
          {labels[id]}
        </label>
      ))}
      <hr />
      <button onClick={() => save(defaults)}>Reset to defaults</button>
      <small>Drag items on the bar or use Alt + ← / →. Versions stay last.</small>
    </>
  );

  return (
    <>
      <span
        className="nx-status-bar"
        data-collapsed={collapsed || undefined}
        onContextMenu={(e) => { e.preventDefault(); open({ panel: 'customize', anchor: e.currentTarget }); }}
        onKeyDown={(e) => { if (e.shiftKey && e.key === 'F10') { e.preventDefault(); open({ panel: 'customize', anchor: e.target as HTMLElement }); } }}
      >
        {!collapsed && <span className="nx-sb-chips">{visible.map(chip)}</span>}
        <button
          className="nx-sb-toggle"
          type="button"
          aria-expanded={!collapsed}
          aria-label={collapsed ? 'Show status bar' : 'Collapse status bar'}
          onClick={() => { open(null); saveStatusCollapsed(browserStorage(), !collapsed); setCollapsed(!collapsed); }}
        >
          <ToggleGlyph />
        </button>
      </span>
      {target && (
        <FooterMenu
          key={target.panel}
          target={target}
          api={api}
          sid={sid}
          close={() => open(null)}
          cwd={cwd}
          mode={facts.approvalsMode}
          version={target.panel === 'client' ? facts.uiVersion : facts.version}
          account={bar.account}
          estop={facts.estop ?? null}
          onSetEstop={bar.setEstop}
          refresh={bar.refresh}
          intro={intro}
          files={files}
          customize={customize}
        />
      )}
    </>
  );
}
