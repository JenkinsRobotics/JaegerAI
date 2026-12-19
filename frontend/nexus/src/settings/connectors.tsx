import { useCallback, useEffect, useMemo, useState } from 'react';
import type { McpCatalogPreset, McpServer } from '../gateway/types';
import type { TabProps } from './shared';

type ServerDraft = {
  accountLabel: string;
  instructions: string;
  enabled: boolean;
};

type InstallDraft = {
  accountLabel: string;
  url: string;
  token: string;
  instructions: string;
  connect: boolean;
};

function draftForServer(s: McpServer): ServerDraft {
  return {
    accountLabel: s.accountLabel,
    instructions: s.instructions,
    enabled: s.enabled,
  };
}

function draftForPreset(p: McpCatalogPreset): InstallDraft {
  return {
    accountLabel: '',
    url: p.defaultUrl,
    token: '',
    instructions: p.instructions,
    connect: false,
  };
}

export default function Connectors({ gateway }: TabProps) {
  const [servers, setServers] = useState<McpServer[]>([]);
  const [allPresets, setAllPresets] = useState<McpCatalogPreset[]>([]);
  const [catalog, setCatalog] = useState<McpCatalogPreset[]>([]);
  const [query, setQuery] = useState('');
  const [category, setCategory] = useState('');
  const [loading, setLoading] = useState(true);
  const [searching, setSearching] = useState(false);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [serverDrafts, setServerDrafts] = useState<Record<string, ServerDraft>>({});
  const [installingPresetId, setInstallingPresetId] = useState<string | null>(null);
  const [installDraft, setInstallDraft] = useState<InstallDraft | null>(null);

  const syncServers = useCallback((items: McpServer[]) => {
    setServers(items);
    setServerDrafts((prev) => {
      const next: Record<string, ServerDraft> = {};
      for (const s of items) {
        next[s.name] = prev[s.name] ?? draftForServer(s);
      }
      return next;
    });
  }, []);

  const load = useCallback(async () => {
    if (!gateway.listMcpServers) {
      setError('MCP connectors API is unavailable on this gateway connection.');
      setLoading(false);
      return;
    }
    setLoading(true);
    setError('');
    try {
      const overview = await gateway.listMcpServers();
      setServers(overview.servers);
      setAllPresets(overview.presets);
      setCatalog(overview.presets);
      const nextDrafts: Record<string, ServerDraft> = {};
      for (const s of overview.servers) nextDrafts[s.name] = draftForServer(s);
      setServerDrafts(nextDrafts);
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Failed to load MCP connectors.');
    } finally {
      setLoading(false);
    }
  }, [gateway]);

  useEffect(() => {
    void load();
  }, [load]);

  const categories = useMemo(() => {
    const set = new Set<string>();
    for (const p of allPresets) {
      if (p.category) set.add(p.category);
    }
    return Array.from(set).sort();
  }, [allPresets]);

  const runSearch = useCallback(async (nextQuery: string, nextCategory: string) => {
    if (!gateway.searchMcpCatalog) return;
    setSearching(true);
    setError('');
    try {
      const results = await gateway.searchMcpCatalog(nextQuery, nextCategory);
      setCatalog(results);
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Failed to search MCP catalog.');
    } finally {
      setSearching(false);
    }
  }, [gateway]);

  async function onReload() {
    if (!gateway.reloadMcpServers) return;
    setBusy('reload');
    setError('');
    setNotice('');
    try {
      const updated = await gateway.reloadMcpServers();
      syncServers(updated);
      setNotice('Reloaded ' + updated.length + ' MCP server' + (updated.length === 1 ? '' : 's') + '.');
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Failed to reload MCP servers.');
    } finally {
      setBusy(null);
    }
  }

  async function onPatchServer(name: string, connect: boolean) {
    if (!gateway.patchMcpServer) return;
    const draft = serverDrafts[name];
    if (!draft) return;
    setBusy('save:' + name);
    setError('');
    setNotice('');
    try {
      const updated = await gateway.patchMcpServer(name, {
        accountLabel: draft.accountLabel.trim(),
        instructions: draft.instructions,
        enabled: draft.enabled,
        connect,
      });
      setServers(updated);
      const refreshed = updated.find((s) => s.name === name);
      if (refreshed) {
        setServerDrafts((prev) => ({ ...prev, [name]: draftForServer(refreshed) }));
      }
      setNotice(connect ? 'Saved and reconnected ' + name + '.' : 'Saved settings for ' + name + '.');
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Failed to update ' + name + '.');
    } finally {
      setBusy(null);
    }
  }

  async function onDeleteServer(name: string) {
    if (!gateway.deleteMcpServer) return;
    setBusy('delete:' + name);
    setError('');
    setNotice('');
    try {
      const updated = await gateway.deleteMcpServer(name);
      syncServers(updated);
      setNotice('Removed MCP server ' + name + '.');
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Failed to remove ' + name + '.');
    } finally {
      setBusy(null);
    }
  }

  function openInstallForm(preset: McpCatalogPreset) {
    setInstallingPresetId(preset.presetId);
    setInstallDraft(draftForPreset(preset));
    setError('');
    setNotice('');
  }

  async function onInstallPreset(preset: McpCatalogPreset) {
    if (!gateway.installMcpCatalogPreset || !installDraft) return;
    setBusy('install:' + preset.presetId);
    setError('');
    setNotice('');
    try {
      const updated = await gateway.installMcpCatalogPreset({
        presetId: preset.presetId,
        accountLabel: installDraft.accountLabel.trim() || undefined,
        url: installDraft.url.trim() || undefined,
        token: installDraft.token.trim() || undefined,
        instructions: installDraft.instructions,
        connect: installDraft.connect,
      });
      setServers(updated);
      const nextDrafts: Record<string, ServerDraft> = {};
      for (const s of updated) nextDrafts[s.name] = draftForServer(s);
      setServerDrafts(nextDrafts);
      const acctSuffix = installDraft.accountLabel.trim() ? ' (' + installDraft.accountLabel.trim() + ')' : '';
      setNotice('Installed ' + preset.title + acctSuffix + '.');
      setInstallingPresetId(null);
      setInstallDraft(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Failed to install ' + preset.title + '.');
    } finally {
      setBusy(null);
    }
  }

  return (
    <>
      {error && <p role="alert">{error}</p>}
      {notice && <p role="status">{notice}</p>}

      <section>
        <h2>Configured MCP servers</h2>
        <p>Manage connected MCP servers, multi-account labels, and per-connector instructions.</p>
        <div className="ns-card">
          <div className="ns-line">
            <div>
              <strong>
                {loading
                  ? 'Loading MCP servers…'
                  : servers.length + ' configured server' + (servers.length === 1 ? '' : 's')}
              </strong>
              <p>Changes to instructions or account labels apply immediately when saved.</p>
            </div>
            <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
              <button type="button" disabled={busy !== null || loading} onClick={() => void load()}>
                Refresh
              </button>
              <button type="button" disabled={busy !== null || loading} onClick={() => void onReload()}>
                {busy === 'reload' ? 'Reloading…' : 'Reload all'}
              </button>
            </div>
          </div>

          {!loading && servers.length === 0 && (
            <div className="ns-line">
              <div>
                <strong>No MCP servers configured yet</strong>
                <p>Install a connector from the MCP catalog below to get started.</p>
              </div>
            </div>
          )}

          {servers.map((server) => {
            const draft = serverDrafts[server.name] ?? draftForServer(server);
            const isBusy = busy === 'save:' + server.name || busy === 'delete:' + server.name;
            const statusText = !server.enabled
              ? 'Disabled'
              : server.connected
                ? 'Connected · ' + server.toolsCount + ' tool' + (server.toolsCount === 1 ? '' : 's')
                : 'Not connected';
            return (
              <div className="ns-line" key={server.name} style={{ flexDirection: 'column', alignItems: 'stretch', gap: 10 }}>
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', gap: 12, flexWrap: 'wrap' }}>
                  <div>
                    <strong>
                      {server.name}
                      {server.accountLabel ? ' · ' + server.accountLabel : ''}
                    </strong>
                    <p>
                      {statusText} · {server.transport}
                      {server.presetId ? ' · preset: ' + server.presetId : ''}
                      {server.url ? ' · ' + server.url : ''}
                    </p>
                    {server.error && <p role="alert">{server.error}</p>}
                  </div>
                  <label style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}>
                    <input
                      type="checkbox"
                      checked={draft.enabled}
                      disabled={isBusy}
                      onChange={(e) =>
                        setServerDrafts((prev) => ({
                          ...prev,
                          [server.name]: { ...draft, enabled: e.target.checked },
                        }))
                      }
                    />
                    <span>Enabled</span>
                  </label>
                </div>

                <div style={{ display: 'grid', gap: 8 }}>
                  <label style={{ display: 'grid', gap: 4 }}>
                    <small>Account label (for multi-account connectors)</small>
                    <input
                      type="text"
                      aria-label={'Account label for ' + server.name}
                      placeholder="e.g. work, personal"
                      value={draft.accountLabel}
                      disabled={isBusy}
                      onChange={(e) =>
                        setServerDrafts((prev) => ({
                          ...prev,
                          [server.name]: { ...draft, accountLabel: e.target.value },
                        }))
                      }
                    />
                  </label>

                  <label style={{ display: 'grid', gap: 4 }}>
                    <small>Per-connector instructions</small>
                    <textarea
                      rows={2}
                      aria-label={'Instructions for ' + server.name}
                      placeholder="Optional custom instructions injected when using this connector"
                      value={draft.instructions}
                      disabled={isBusy}
                      onChange={(e) =>
                        setServerDrafts((prev) => ({
                          ...prev,
                          [server.name]: { ...draft, instructions: e.target.value },
                        }))
                      }
                    />
                  </label>
                </div>

                <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
                  <button type="button" disabled={isBusy} onClick={() => void onPatchServer(server.name, false)}>
                    {busy === 'save:' + server.name ? 'Saving…' : 'Save'}
                  </button>
                  <button type="button" disabled={isBusy || !draft.enabled} onClick={() => void onPatchServer(server.name, true)}>
                    Save &amp; connect
                  </button>
                  <button type="button" disabled={isBusy} onClick={() => void onDeleteServer(server.name)}>
                    {busy === 'delete:' + server.name ? 'Removing…' : 'Remove'}
                  </button>
                </div>
              </div>
            );
          })}
        </div>
      </section>

      <section>
        <h2>MCP catalog</h2>
        <p>Search built-in connectors and install one or more account instances.</p>
        <div className="ns-card">
          <div className="ns-line" style={{ gap: 8, flexWrap: 'wrap' }}>
            <input
              type="search"
              aria-label="Search MCP catalog"
              placeholder="Search connectors by name, tag, or description"
              value={query}
              style={{ flex: '1 1 220px' }}
              onChange={(e) => {
                const nextQ = e.target.value;
                setQuery(nextQ);
                void runSearch(nextQ, category);
              }}
            />
            <select
              aria-label="Filter MCP catalog by category"
              value={category}
              onChange={(e) => {
                const nextCat = e.target.value;
                setCategory(nextCat);
                void runSearch(query, nextCat);
              }}
            >
              <option value="">All categories</option>
              {categories.map((cat) => (
                <option key={cat} value={cat}>
                  {cat}
                </option>
              ))}
            </select>
          </div>

          {searching && (
            <div className="ns-line">
              <p role="status">Searching catalog…</p>
            </div>
          )}

          {!searching && catalog.length === 0 && (
            <div className="ns-line">
              <p role="status">No matching MCP connectors.</p>
            </div>
          )}

          {catalog.map((preset) => {
            const installedCount = servers.filter(
              (s) => s.presetId === preset.presetId || s.name === preset.name || s.name.startsWith(preset.name + '__'),
            ).length;
            const isOpen = installingPresetId === preset.presetId && installDraft !== null;
            const isInstalling = busy === 'install:' + preset.presetId;
            return (
              <div className="ns-line" key={preset.presetId} style={{ flexDirection: 'column', alignItems: 'stretch', gap: 10 }}>
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', gap: 12, flexWrap: 'wrap' }}>
                  <div>
                    <strong>
                      {preset.title}
                      {installedCount > 0 ? ' · ' + installedCount + ' installed' : ''}
                    </strong>
                    <p>{preset.description}</p>
                    <small>
                      {preset.category} · {preset.transport}
                      {preset.supportsMultiAccount ? ' · multi-account' : ''}
                      {preset.tags.length > 0 ? ' · ' + preset.tags.join(', ') : ''}
                    </small>
                  </div>
                  <button
                    type="button"
                    disabled={isInstalling}
                    onClick={() => (isOpen ? (setInstallingPresetId(null), setInstallDraft(null)) : openInstallForm(preset))}
                  >
                    {isOpen ? 'Cancel' : installedCount > 0 && preset.supportsMultiAccount ? 'Add account' : 'Install'}
                  </button>
                </div>

                {isOpen && installDraft && (
                  <form
                    style={{ display: 'grid', gap: 8, paddingTop: 6, borderTop: '1px solid var(--line)' }}
                    onSubmit={(e) => {
                      e.preventDefault();
                      void onInstallPreset(preset);
                    }}
                  >
                    <label style={{ display: 'grid', gap: 4 }}>
                      <small>
                        Account label {preset.supportsMultiAccount ? '(recommended for multiple accounts, e.g. work)' : '(optional)'}
                      </small>
                      <input
                        type="text"
                        aria-label={'Install account label for ' + preset.title}
                        placeholder="e.g. work, personal"
                        value={installDraft.accountLabel}
                        disabled={isInstalling}
                        onChange={(e) => setInstallDraft({ ...installDraft, accountLabel: e.target.value })}
                      />
                    </label>

                    {(preset.transport !== 'stdio' || preset.defaultUrl) && (
                      <label style={{ display: 'grid', gap: 4 }}>
                        <small>Endpoint URL</small>
                        <input
                          type="url"
                          aria-label={'Endpoint URL for ' + preset.title}
                          placeholder={preset.defaultUrl || 'http://127.0.0.1:8792/mcp'}
                          value={installDraft.url}
                          disabled={isInstalling}
                          onChange={(e) => setInstallDraft({ ...installDraft, url: e.target.value })}
                        />
                      </label>
                    )}

                    {(preset.requiresToken || preset.transport !== 'stdio') && (
                      <label style={{ display: 'grid', gap: 4 }}>
                        <small>{preset.tokenLabel}</small>
                        <input
                          type="password"
                          aria-label={preset.tokenLabel + ' for ' + preset.title}
                          required={preset.requiresToken}
                          value={installDraft.token}
                          disabled={isInstalling}
                          onChange={(e) => setInstallDraft({ ...installDraft, token: e.target.value })}
                        />
                      </label>
                    )}

                    <label style={{ display: 'grid', gap: 4 }}>
                      <small>Per-connector instructions (optional)</small>
                      <textarea
                        rows={2}
                        aria-label={'Install instructions for ' + preset.title}
                        placeholder="Custom guidance for the agent when calling this connector"
                        value={installDraft.instructions}
                        disabled={isInstalling}
                        onChange={(e) => setInstallDraft({ ...installDraft, instructions: e.target.value })}
                      />
                    </label>

                    <label style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}>
                      <input
                        type="checkbox"
                        checked={installDraft.connect}
                        disabled={isInstalling}
                        onChange={(e) => setInstallDraft({ ...installDraft, connect: e.target.checked })}
                      />
                      <span>Connect immediately after installing</span>
                    </label>

                    <div style={{ display: 'flex', gap: 8 }}>
                      <button type="submit" disabled={isInstalling}>
                        {isInstalling ? 'Installing…' : 'Install ' + preset.title}
                      </button>
                    </div>
                  </form>
                )}
              </div>
            );
          })}
        </div>
      </section>
    </>
  );
}
