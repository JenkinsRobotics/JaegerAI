import { useEffect, useState } from 'react';
import type { TabProps } from './shared.ts';
import { Glyph } from './Glyph.tsx';
import {
  getAuthorizedSettings,
  getExecutionMode,
  setExecutionMode,
  updateAuthorizedSettings,
  type AuthorizedSettingsConfig,
  type AutonomyMode,
  type ExecutionModeOption,
} from '../gateway/agentConfig.ts';
import { PhoneEditor, usePhoneTabs } from '../registry/PhoneTabs.tsx';

/** Canonical AutonomyMode values (jaeger_contracts/types.py:120-127). */
const MODES: readonly { id: AutonomyMode; label: string; desc: string }[] = [
  { id: 'read_only', label: 'Read only', desc: 'Inspect and answer without editing files or running commands.' },
  { id: 'ask_on_write', label: 'Ask for approval', desc: 'Always ask before editing files, running commands, or sending externally.' },
  { id: 'auto_accept_edits', label: 'Auto-approve edits', desc: 'Approve workspace file edits automatically; ask for shell commands and external actions.' },
  { id: 'workspace_sandbox', label: 'Auto-approve workspace', desc: 'Allow routine edits and commands in the workspace sandbox. Ask when needed.' },
  { id: 'full_access', label: 'Full access', desc: 'Run commands, edits, and local work without nagging (hard safety floor still holds).' },
];

export default function General({ gateway, open }: TabProps) {
  const [cwd, setCwd] = useState<string>('');
  const [mode, setMode] = useState<string>('');
  const [serverModes, setServerModes] = useState<ExecutionModeOption[] | undefined>(undefined);
  const [authCfg, setAuthCfg] = useState<AuthorizedSettingsConfig | null>(null);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [phoneTabsList, changePhoneTabs] = usePhoneTabs();

  useEffect(() => {
    let alive = true;
    gateway.workspace?.defaultCwd?.().then((v) => { if (alive && v) setCwd(v); }).catch(() => {});
    getExecutionMode()
      .then((m) => {
        if (!alive) return;
        if (m.autonomy_mode) setMode(m.autonomy_mode);
        setServerModes(m.options);
      })
      .catch((err: unknown) => {
        if (alive) setError(err instanceof Error ? err.message : 'Unable to load execution mode');
      });
    getAuthorizedSettings()
      .then((s) => { if (alive) setAuthCfg(s); })
      .catch(() => {});
    return () => { alive = false; };
  }, [gateway]);

  async function changeMode(next: AutonomyMode) {
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const updated = await setExecutionMode(next);
      setMode(updated.autonomy_mode || next);
      setNotice('Default execution mode set to ' + (updated.autonomy_mode || next) + '.');
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : 'Failed to update execution mode');
    } finally {
      setBusy(false);
    }
  }

  async function toggleAuthorized(key: keyof AuthorizedSettingsConfig, value: boolean) {
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const updated = await updateAuthorizedSettings({ [key]: value });
      setAuthCfg(updated);
      setNotice('Authorized settings saved.');
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : 'Failed to save authorized settings');
    } finally {
      setBusy(false);
    }
  }

  const disabledModes = new Set((serverModes ?? []).filter((m) => m.disabled).map((m) => m.id));

  return (
    <section>
      {notice ? <p role="status" className="ns-line">{notice}</p> : null}
      {error ? <p role="alert" className="ns-line">{error}</p> : null}

      <h2>Workspace</h2>
      <div className="ns-card">
        <div className="ns-line">
          <strong>Default working directory</strong>
          <div style={{ fontSize: 12, opacity: 0.75 }}>{cwd || 'Configured by Gateway'}</div>
        </div>
        <button type="button" className="ns-row" onClick={() => open('layouts')}>
          <Glyph name="colors-swatch" />
          <span><strong>Workbench Layouts</strong><small>Customize split panels and workspace presets</small></span>
          <Glyph name="chevron-right" />
        </button>
        <button type="button" className="ns-row" onClick={() => open('worktrees')}>
          <Glyph name="archive" />
          <span><strong>Worktree Pool</strong><small>Manage isolated git worktrees for parallel agent runs</small></span>
          <Glyph name="chevron-right" />
        </button>
      </div>

      <h2>Default Execution Mode</h2>
      <div className="ns-card">
        {MODES.map((m) => (
          <label key={m.id} className="ns-row" style={{ cursor: 'pointer' }}>
            <input
              type="radio"
              name="jg-exec-mode"
              checked={mode === m.id}
              disabled={busy || disabledModes.has(m.id)}
              onChange={() => void changeMode(m.id)}
            />
            <span>
              <strong>{m.label}</strong>
              <small>{m.desc}{disabledModes.has(m.id) ? ' (unavailable in this build)' : ''}</small>
            </span>
          </label>
        ))}
      </div>

      <h2>Authorized Runs</h2>
      <div className="ns-card">
        <label className="ns-row" style={{ cursor: 'pointer' }}>
          <input
            type="checkbox"
            checked={authCfg?.direct_chat ?? true}
            disabled={busy || !authCfg}
            onChange={(e) => void toggleAuthorized('direct_chat', e.target.checked)}
          />
          <span>
            <strong>Direct Chat</strong>
            <small>Allow authorized direct-chat tasks (tone and sensitivity controls).</small>
          </span>
        </label>
        <label className="ns-row" style={{ cursor: 'pointer' }}>
          <input
            type="checkbox"
            checked={authCfg?.owner_autonomy ?? true}
            disabled={busy || !authCfg}
            onChange={(e) => void toggleAuthorized('owner_autonomy', e.target.checked)}
          />
          <span>
            <strong>Owner Autonomy</strong>
            <small>Allow routine grants for owner-authorized autonomous work.</small>
          </span>
        </label>
      </div>

      <h2>Phone Bottom Bar</h2>
      <div className="ns-card" style={{ padding: 12 }}>
        <PhoneEditor tabs={phoneTabsList} change={changePhoneTabs} />
      </div>
    </section>
  );
}
