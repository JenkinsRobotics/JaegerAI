import { useEffect, useState } from 'react';
import type { TabProps } from './shared.ts';
import { Glyph } from './Glyph.tsx';
import {
  getAuthorizedSettings,
  getExecutionMode,
  setExecutionMode,
  updateAuthorizedSettings,
  type AuthorizedSettingsConfig,
} from '../gateway/agentConfig.ts';
import { PhoneEditor, usePhoneTabs } from '../registry/PhoneTabs.tsx';

const MODES = [
  { id: 'ask', label: 'Ask before edits', desc: 'Prompt for approval before modifying files or running commands.' },
  { id: 'edits', label: 'Auto-accept edits', desc: 'Apply code edits automatically; ask for shell or external actions.' },
  { id: 'auto', label: 'Autonomous', desc: 'Run routine tasks automatically within permission rules.' },
];

export default function General({ gateway, open }: TabProps) {
  const [cwd, setCwd] = useState<string>('');
  const [mode, setMode] = useState<string>('ask');
  const [authCfg, setAuthCfg] = useState<AuthorizedSettingsConfig | null>(null);
  const [ttl, setTtl] = useState<string>('3600');
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [phoneTabsList, changePhoneTabs] = usePhoneTabs();

  useEffect(() => {
    let alive = true;
    gateway.workspace?.defaultCwd?.().then((v) => { if (alive && v) setCwd(v); }).catch(() => {});
    getExecutionMode().then((m) => { if (alive && m.mode) setMode(m.mode); }).catch(() => {});
    getAuthorizedSettings()
      .then((s) => {
        if (!alive) return;
        setAuthCfg(s);
        if (typeof s.default_ttl_seconds === 'number') setTtl(String(s.default_ttl_seconds));
      })
      .catch(() => {});
    return () => { alive = false; };
  }, [gateway]);

  async function changeMode(next: string) {
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const updated = await setExecutionMode(next);
      setMode(updated.mode);
      setNotice('Default execution mode set to ' + updated.mode + '.');
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : 'Failed to update execution mode');
    } finally {
      setBusy(false);
    }
  }

  async function saveAuthorized(e: React.FormEvent) {
    e.preventDefault();
    const num = Number(ttl);
    if (!Number.isFinite(num) || num < 60) {
      setError('TTL must be at least 60 seconds.');
      return;
    }
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const updated = await updateAuthorizedSettings({ default_ttl_seconds: Math.round(num) });
      setAuthCfg(updated);
      setNotice('Authorized run defaults saved.');
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : 'Failed to save authorized settings');
    } finally {
      setBusy(false);
    }
  }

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
              disabled={busy}
              onChange={() => void changeMode(m.id)}
            />
            <span>
              <strong>{m.label}</strong>
              <small>{m.desc}</small>
            </span>
          </label>
        ))}
      </div>

      <h2>Authorized Runs</h2>
      <form className="ns-card" onSubmit={(e) => void saveAuthorized(e)} style={{ padding: 12, display: 'flex', gap: 10, alignItems: 'center', flexWrap: 'wrap' }}>
        <label style={{ display: 'flex', alignItems: 'center', gap: 8, fontSize: 13 }}>
          Default grant TTL (seconds)
          <input
            type="number"
            min={60}
            step={60}
            value={ttl}
            onChange={(e) => setTtl(e.target.value)}
            disabled={busy}
            style={{ width: 100, padding: '4px 8px' }}
          />
        </label>
        <button type="submit" disabled={busy}>Save</button>
        {authCfg && typeof authCfg.enabled === 'boolean' ? (
          <span style={{ fontSize: 12, opacity: 0.72 }}>Status: {authCfg.enabled ? 'Enabled' : 'Disabled'}</span>
        ) : null}
      </form>

      <h2>Phone Bottom Bar</h2>
      <div className="ns-card" style={{ padding: 12 }}>
        <PhoneEditor tabs={phoneTabsList} change={changePhoneTabs} />
      </div>
    </section>
  );
}
