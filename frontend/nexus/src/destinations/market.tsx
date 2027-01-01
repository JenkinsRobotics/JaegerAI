import { workflowActive } from '../gateway/plugin-pages.ts';
/* Adapted from Hermes Desktop capabilities/index.tsx and catalog/catalog-browser.tsx.
MIT License

Copyright (c) 2025 Nous Research

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.*/
import {useCallback, useEffect, useState} from 'react';
import {Check, Cpu, LayoutGrid, List, Mail, Package, Plus, Search, SlidersHorizontal} from 'lucide-react';
import type {MailStewardStatusSnapshot, SystemModuleEntry, SystemModulesSnapshot} from '../gateway/types';
import {deriveMarketAddonState, formatMailStewardError} from '../settings/mail-steward-model';
import type {MarketProps} from './shared';
import './market.css';
import '../settings/settings.css';
import PluginManager from '../settings/plugins.tsx';
import type { WorkSection } from '../registry/sections.ts';

const tabs = {tools: 'Jaeger tools', plugins: 'Plugins', skills: 'Skills'};
type Tab = keyof typeof tabs;
type Kind = Exclude<Tab, 'tools'>;
type Entry = {id:string; label:string; description:string; installed:boolean; installable?:boolean};
// destinations.read('market', {kind: 'plugins'|'skills'}) -> {items: Entry[]} (public metadata only).
// destinations.action('market','install',{kind,id}) -> {id,installed:true}; re-read for authoritative state.
function isEntry(value: unknown): value is Entry {
  if (!value || typeof value !== 'object') return false;
  const e = value as Partial<Entry>;
  return typeof e.id === 'string' && !!e.id && typeof e.label === 'string' && !!e.label &&
    typeof e.description === 'string' && typeof e.installed === 'boolean';
}

function Catalog({gateway, kind, matches, clear}: Pick<MarketProps,'gateway'> & {
  kind: Kind; matches:(text:string)=>boolean; clear:()=>void;
}) {
  const [entries,setEntries] = useState<Entry[] | null>(null);
  const [revision,reload] = useState(0);
  const [message,setMessage] = useState('');
  const [pending,setPending] = useState<string>();
  const api = gateway.destinations;
  useEffect(() => {
    let current = true;
    setEntries(null);
    setMessage('');
    async function load() {
      try {
        const data = await api?.read('market',{kind});
        if (!Array.isArray(data?.items) || !data.items.every(isEntry)) throw Error();
        if (current) setEntries(data.items);
      } catch {
        if (current) setMessage(`${tabs[kind]} catalog unavailable.`);
      }
    }
    void load();
    return () => { current = false; };
  },[api,kind,revision]);

  async function install(entry:Entry) {
    if (pending || !window.confirm(`Install ${entry.label} in Jaeger? This will not add a sidebar shortcut.`)) return;
    setPending(entry.id);
    setMessage('');
    try {
      const result = await api?.action('market','install',{kind,id:entry.id});
      if (result?.id !== entry.id || result.installed !== true) throw Error();
      reload(r=>r+1);
    } catch {
      setMessage('Installation not confirmed. Refresh the catalog before trying again.');
    } finally { setPending(undefined); }
  }
  const visible = entries?.filter(e=>matches(`${e.label} ${e.description}`));
  return <>
    {message && <p role="status">{message} <button onClick={()=>reload(r=>r+1)}>Refresh</button></p>}
    {!entries && !message && <p role="status">Loading {kind}…</p>}
    {entries && !entries.length && <p>No {kind} available.</p>}
    {!!entries?.length && !visible?.length && <NoResults clear={clear}/>}
    <div className="nm-grid">{visible?.map(e=><article key={e.id}>
      <div className="nm-name"><Package size={20}/>{e.label}</div>
      <p>{e.description}</p>
      {e.installed ? <span>Installed</span> : e.installable === true ?
        <button disabled={!!pending || !!message} onClick={()=>void install(e)}>{pending===e.id?'Installing…':'Install'}</button> :
        <span>Install unavailable</span>}
    </article>)}</div>
  </>;
}

function AutomatedEmailAddon({gateway, go, matches}: Pick<MarketProps, 'gateway' | 'go'> & {matches:(text:string)=>boolean}) {
  const [inactive, setInactive] = useState(false);
  const [snapshot, setSnapshot] = useState<MailStewardStatusSnapshot | null>(null);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');

  const load = useCallback(async () => {
    if (!gateway.getMailStewardStatus) {
      setSnapshot(null);
      setLoading(false);
      setError('Mail Steward add-on API unavailable on this gateway.');
      return;
    }
    setLoading(true);
    setError('');
    try {
      const catalog = await gateway.listPlugins?.();
      if (!workflowActive(catalog?.plugins, 'mail-manager')) {
        setSnapshot(null);
        setInactive(true);
        return;
      }
      setInactive(false);
      const next = await gateway.getMailStewardStatus();
      setSnapshot(next);
    } catch (err) {
      setSnapshot(null);
      setError(formatMailStewardError(err, 'Mail Steward add-on unavailable.'));
    } finally {
      setLoading(false);
    }
  }, [gateway]);

  useEffect(() => { void load(); }, [load]);

  const title = 'Automated Email Management';
  const summary = 'Gateway-owned Apple Mail organization, filing rules, recoverable Trash routing, and read-only preview. Enabling runs under Jaeger without an open chat; disabling stops the worker and preserves saved settings.';
  if (!matches(`${title} ${summary} mail steward apple mail email addon`)) return null;

  if (inactive) return null;
  const view = deriveMarketAddonState(snapshot, loading, error);

  async function onToggle() {
    if (saving || !view.available) return;
    setSaving(true);
    setError('');
    try {
      if (view.enabled) {
        if (!gateway.disableMailSteward) throw new Error('Disable endpoint unavailable.');
        const res = await gateway.disableMailSteward();
        setSnapshot({
          settings: {
            enabled: res.settings.enabled,
            execution_mode: res.settings.execution_mode,
            cadence_seconds: res.settings.cadence_seconds,
            max_messages_per_run: res.settings.max_messages_per_run,
            max_actions_per_run: res.settings.max_actions_per_run,
            filing_opt_in: res.settings.filing_opt_in,
            marketing_trash_opt_in: res.settings.marketing_trash_opt_in,
            account_selection_mode: res.settings.account_selection_mode,
            excluded_account_count: res.settings.excluded_accounts.length,
            account_count: Object.keys(res.settings.accounts).length,
            rule_count: res.settings.rules.length,
            live_gates: res.settings.live_gates,
          },
          state: res.state,
        });
      } else {
        if (!gateway.updateMailStewardSettings) throw new Error('Settings endpoint unavailable.');
        const res = await gateway.updateMailStewardSettings({enabled: true});
        setSnapshot({
          settings: {
            enabled: res.settings.enabled,
            execution_mode: res.settings.execution_mode,
            cadence_seconds: res.settings.cadence_seconds,
            max_messages_per_run: res.settings.max_messages_per_run,
            max_actions_per_run: res.settings.max_actions_per_run,
            filing_opt_in: res.settings.filing_opt_in,
            marketing_trash_opt_in: res.settings.marketing_trash_opt_in,
            account_selection_mode: res.settings.account_selection_mode,
            excluded_account_count: res.settings.excluded_accounts.length,
            account_count: Object.keys(res.settings.accounts).length,
            rule_count: res.settings.rules.length,
            live_gates: res.settings.live_gates,
          },
          state: res.state,
        });
      }
    } catch (err) {
      setError(formatMailStewardError(err, 'Failed to update Automated Email Management.'));
    } finally {
      setSaving(false);
    }
  }

  return (
    <section className="nm-addons" aria-label="Optional gateway add-ons">
      <div className="nm-section-head">
        <h2>Optional add-ons</h2>
        <p>Enablement controls gateway-owned background services independently from sidebar shortcuts and plugin installs.</p>
      </div>
      <div className="nm-grid">
        <article className="nm-addon-card" data-enabled={view.enabled}>
          <div className="nm-name"><Mail size={20}/>{title}</div>
          <p>{summary}</p>
          <p className="nm-addon-meta" role="status">
            <strong>{view.statusLabel}</strong>
            {view.runStateLabel ? ` · ${view.runStateLabel}` : ''}
          </p>
          {view.error && (
            <p className="nm-addon-error" role="alert">
              {view.error}{' '}
              <button type="button" onClick={() => void load()}>Retry</button>
            </p>
          )}
          <div className="nm-addon-actions">
            <button
              type="button"
              role="switch"
              disabled={saving || !view.available}
              aria-checked={view.enabled}
              aria-label={view.enabled ? 'Disable Automated Email Management' : 'Enable Automated Email Management'}
              onClick={() => void onToggle()}
            >
              {saving ? 'Saving…' : view.toggleLabel}
            </button>
            {view.showConfigure && (
              <button
                type="button"
                className="nm-configure-btn"
                onClick={() => go('settings:mail-steward')}
              >
                <SlidersHorizontal size={14}/>Configure
              </button>
            )}
          </div>
        </article>
      </div>
    </section>
  );
}

function SystemModulesSection({gateway, matches}: Pick<MarketProps, 'gateway'> & {matches:(text:string)=>boolean}) {
  const [snap, setSnap] = useState<SystemModulesSnapshot | null>(null);
  const [loading, setLoading] = useState(true);
  const [savingId, setSavingId] = useState<string | null>(null);
  const [error, setError] = useState('');

  const load = useCallback(async () => {
    if (!gateway.getSystemModules) {
      setLoading(false);
      return;
    }
    setLoading(true);
    setError('');
    try {
      setSnap(await gateway.getSystemModules());
    } catch {
      setError('Could not load Jaeger feature modules.');
    } finally {
      setLoading(false);
    }
  }, [gateway]);

  useEffect(() => { void load(); }, [load]);

  if (!gateway.getSystemModules) return null;

  const visible = (snap?.modules ?? []).filter(m =>
    matches(`${m.label} ${m.description} ${m.id} ${m.kind}`)
  );

  async function onToggle(mod: SystemModuleEntry) {
    if (savingId || !gateway.setSystemModule) return;
    setSavingId(mod.id);
    setError('');
    try {
      setSnap(await gateway.setSystemModule(mod.id, !mod.enabled));
    } catch {
      setError(`Could not update ${mod.label}.`);
    } finally {
      setSavingId(null);
    }
  }

  async function onPreset(presetId: string) {
    if (savingId || !gateway.applyModulePreset) return;
    setSavingId(`preset:${presetId}`);
    setError('');
    try {
      setSnap(await gateway.applyModulePreset(presetId));
    } catch {
      setError(`Could not apply ${presetId} preset.`);
    } finally {
      setSavingId(null);
    }
  }

  const kindLabel = (k: string) =>
    k === 'input' ? 'Sense / Input' : k === 'interface' ? 'Hardware & Interface' : 'Platform Capability';

  return (
    <section className="nm-addons" aria-label="Jaeger features and modules">
      <div className="nm-section-head">
        <h2>Features &amp; modules</h2>
        <p>Every Jaeger capability, hardware interface, and sense is listed here—toggle any feature on or off at runtime.</p>
      </div>
      {!!snap?.presets.length && (
        <div className="nm-presets" role="group" aria-label="Module presets">
          {snap.presets.map(p => (
            <button
              key={p.id}
              type="button"
              disabled={!!savingId}
              aria-pressed={snap.preset === p.id}
              title={p.description}
              onClick={() => void onPreset(p.id)}
            >
              {p.label}
            </button>
          ))}
        </div>
      )}
      {error && (
        <p className="nm-addon-error" role="alert">
          {error}{' '}
          <button type="button" onClick={() => void load()}>Retry</button>
        </p>
      )}
      {loading && !snap && <p role="status">Loading Jaeger modules…</p>}
      {snap && !!visible.length && (
        <div className="nm-grid">
          {visible.map(mod => {
            const busy = savingId === mod.id;
            const status = mod.enabled
              ? (mod.running ? 'Enabled · Running' : 'Enabled')
              : 'Off';
            return (
              <article key={mod.id} className="nm-addon-card" data-enabled={mod.enabled}>
                <div className="nm-name"><Cpu size={18}/>{mod.label}</div>
                <p>{mod.description}</p>
                <p className="nm-addon-meta">
                  <strong>{status}</strong> · {kindLabel(mod.kind)}
                  {mod.requires_hardware ? ' · Hardware' : ''}
                </p>
                <div className="nm-addon-actions">
                  <button
                    type="button"
                    role="switch"
                    disabled={!!savingId}
                    aria-checked={mod.enabled}
                    aria-label={mod.enabled ? `Turn off ${mod.label}` : `Turn on ${mod.label}`}
                    onClick={() => void onToggle(mod)}
                  >
                    {busy ? 'Saving…' : mod.enabled ? 'Turn off' : 'Turn on'}
                  </button>
                </div>
              </article>
            );
          })}
        </div>
      )}
    </section>
  );
}

function NoResults({clear}:{clear:()=>void}) {
  return <p role="status">No matches. <button onClick={clear}>Clear search</button></p>;
}

export default function Page({gateway,go,items,pinned,busy,note,toggle,section}:MarketProps & {section: WorkSection}) {
  const tab = section === 'skills' || section === 'plugins' ? section : 'tools';
  const [query,setQuery] = useState('');
  const [list,setList] = useState(false);
  const [onlyPinned,setOnlyPinned] = useState(false);
  const matches = (text:string)=>text.toLowerCase().includes(query.trim().toLowerCase());
  const tools = items.filter(item=>matches(item.label) && (!onlyPinned || pinned.includes(item.id)));
  function clear() { setQuery(''); setOnlyPinned(false); }
  if (section === 'updates') return <PluginUpdates gateway={gateway} />;
  if (section === 'installed' || (section === 'plugins' && gateway.listPluginCatalog && gateway.settings)) {
    return <div className="ns jg-extension-manager">
      <PluginManager gateway={gateway} open={tab => go('settings:' + tab)} installedOnly={section === 'installed'} />
      {section === 'installed' && <button onClick={() => go('settings:skills')}>Manage installed skills</button>}
    </div>;
  }
  return <section className="nd-market" data-list={list} aria-label="Extensions">
    <div className="nm-bar">
      <div className="nm-controls">
        <label><Search size={15}/><input type="search" aria-label={`Search ${tabs[tab]}`} placeholder={`Search ${tabs[tab]}`}
          value={query} onChange={e=>setQuery(e.target.value)}/></label>
        {tab==='tools' && <button aria-pressed={onlyPinned} onClick={()=>setOnlyPinned(!onlyPinned)}>In sidebar</button>}
        <button aria-label={list?'Grid view':'List view'} onClick={()=>setList(!list)}>{list?<LayoutGrid size={16}/>:<List size={16}/>}</button>
      </div>
    </div>
    {tab!=='tools' ? <Catalog key={tab} kind={tab} gateway={gateway} matches={matches} clear={clear}/> : <>
      <SystemModulesSection gateway={gateway} matches={matches}/>
      <AutomatedEmailAddon gateway={gateway} go={go} matches={matches}/>
      <div className="nm-section-head">
        <h2>Sidebar shortcuts</h2>
        <p>Pin or unpin Jaeger tools in the sidebar. Shortcuts do not install or enable background services.</p>
      </div>
      {(note || busy) && <p role="status">{note || 'Saving sidebar…'}</p>}
      {!items.length ? <p>Jaeger tools unavailable.</p> : !tools.length && <p role="status">
        {onlyPinned && !query.trim()?'No tools in the sidebar.':'No matching tools.'} <button onClick={clear}>Show all tools</button>
      </p>}
      <div className="nm-grid">{tools.map(item=>{
        const added = pinned.includes(item.id);
        const action = added?'Remove from sidebar':'Add to sidebar';
        return <article key={item.id}>
          <button className="nm-name" aria-label={`Open ${item.label}`} onClick={()=>go(item.id)}>{item.icon}{item.label}</button>
          <button disabled={busy} aria-label={`${action}: ${item.label}`} aria-pressed={added} onClick={()=>toggle(item.id)}>
            {added?<Check size={14}/>:<Plus size={14}/>}{action}
          </button>
        </article>;
      })}</div>
    </>}
  </section>;
}

function PluginUpdates({ gateway }: Pick<MarketProps, 'gateway'>) {
  const [rows, show] = useState<string[]>();
  const [error, report] = useState(false);
  useEffect(() => {
    let active = true;
    async function compare() {
      if (!gateway.listPlugins || !gateway.listPluginCatalog) throw Error();
      const [installed, available] = await Promise.all([gateway.listPlugins(), gateway.listPluginCatalog()]);
      const versions = new Map(available.map(entry => [entry.id, entry.version]));
      const changes = installed.plugins.flatMap(plugin => {
        const next = versions.get(plugin.id);
        return next && next.localeCompare(plugin.version, 'en', { numeric: true }) > 0
          ? [plugin.name + ' · ' + plugin.version + ' → ' + next] : [];
      });
      if (active) show(changes);
    }
    void compare().catch(() => { if (active) report(true); });
    return () => { active = false; };
  }, [gateway]);
  return <section className="nd-market"><h2>Plugin updates</h2>
    {error ? <p role="alert">Could not compare installed plugins with the catalog.</p> :
      !rows ? <p role="status">Checking catalog…</p> : !rows.length ? <p>No newer versions in the catalog.</p> :
        rows.map(row => <p key={row}>{row}</p>)}
  </section>;
}
