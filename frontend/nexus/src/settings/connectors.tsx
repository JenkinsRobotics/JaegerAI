import { useCallback, useEffect, useMemo, useState } from 'react';
import type {
  McpCatalogPreset,
  McpOAuthFlow,
  McpServer,
  McpServerTool,
  McpToolPermission,
  McpToolPolicy,
} from '../gateway/types';
import {
  authStateBadge,
  badgeStyleForTone,
  diffToolPermissions,
  formatOAuthSummary,
  summarizeToolPermissions,
  supportsOAuth,
} from './connectors-helpers';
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

type ToolsPanelState = {
  open: boolean;
  loading: boolean;
  error: string;
  filter: string;
  policy: McpToolPolicy | null;
  tools: McpServerTool[];
  draftPerms: Record<string, McpToolPermission>;
  draftGated: boolean;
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

function permDraftFromTools(tools: McpServerTool[]): Record<string, McpToolPermission> {
  const out: Record<string, McpToolPermission> = {};
  for (const t of tools) out[t.name] = t.permission;
  return out;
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
  const [oauthFlows, setOauthFlows] = useState<Record<string, McpOAuthFlow>>({});
  const [callbackUrls, setCallbackUrls] = useState<Record<string, string>>({});
  const [toolsPanels, setToolsPanels] = useState<Record<string, ToolsPanelState>>({});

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

  async function onStartOAuth(server: McpServer) {
    if (!gateway.startMcpOAuth) return;
    setBusy('oauth-start:' + server.name);
    setError('');
    setNotice('');
    try {
      const res = await gateway.startMcpOAuth({
        name: server.name,
        ...(server.url ? { url: server.url } : {}),
        openBrowser: true,
      });
      setOauthFlows((prev) => ({ ...prev, [server.name]: res.flow }));
      setNotice(
        res.browserOpened
          ? 'Opened OAuth sign-in for ' + server.name + '. If the callback does not finish automatically, paste the redirect URL below.'
          : 'Started OAuth flow for ' + server.name + '. Open the authorization link or paste the redirect URL below.',
      );
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Failed to start OAuth for ' + server.name + '.');
    } finally {
      setBusy(null);
    }
  }

  async function onCheckOAuthStatus(serverName: string, flowId: string) {
    if (!gateway.getMcpOAuthStatus) return;
    setBusy('oauth-status:' + serverName);
    setError('');
    setNotice('');
    try {
      const res = await gateway.getMcpOAuthStatus(flowId);
      if (res.servers.length > 0) syncServers(res.servers);
      if (res.flow) {
        setOauthFlows((prev) => ({ ...prev, [serverName]: res.flow! }));
        if (res.flow.status === 'completed') {
          setNotice('OAuth completed for ' + serverName + '.');
        } else if (res.flow.error) {
          setError(res.flow.error);
        } else {
          setNotice('OAuth status for ' + serverName + ': ' + res.flow.status + '.');
        }
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Failed to check OAuth status for ' + serverName + '.');
    } finally {
      setBusy(null);
    }
  }

  async function onCompleteOAuth(serverName: string) {
    if (!gateway.completeMcpOAuth) return;
    const callbackUrl = (callbackUrls[serverName] ?? '').trim();
    if (!callbackUrl) {
      setError('Paste the redirect callback URL before completing OAuth.');
      return;
    }
    const flow = oauthFlows[serverName];
    setBusy('oauth-complete:' + serverName);
    setError('');
    setNotice('');
    try {
      const res = await gateway.completeMcpOAuth({
        ...(flow?.flowId ? { flowId: flow.flowId } : {}),
        callbackUrl,
      });
      if (res.servers.length > 0) syncServers(res.servers);
      if (res.flow) {
        setOauthFlows((prev) => ({ ...prev, [serverName]: res.flow! }));
      }
      setCallbackUrls((prev) => ({ ...prev, [serverName]: '' }));
      setNotice(res.message || 'Completed OAuth for ' + serverName + '.');
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Failed to complete OAuth for ' + serverName + '.');
    } finally {
      setBusy(null);
    }
  }

  async function onRefreshOAuth(serverName: string) {
    if (!gateway.refreshMcpOAuth) return;
    setBusy('oauth-refresh:' + serverName);
    setError('');
    setNotice('');
    try {
      const res = await gateway.refreshMcpOAuth(serverName);
      if (res.servers.length > 0) syncServers(res.servers);
      setNotice('Refreshed OAuth token for ' + serverName + '.');
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Failed to refresh OAuth token for ' + serverName + '.');
    } finally {
      setBusy(null);
    }
  }

  async function onClearOAuth(serverName: string) {
    if (!gateway.clearMcpOAuth) return;
    setBusy('oauth-clear:' + serverName);
    setError('');
    setNotice('');
    try {
      const res = await gateway.clearMcpOAuth(serverName);
      if (res.servers.length > 0) syncServers(res.servers);
      setOauthFlows((prev) => {
        const next = { ...prev };
        delete next[serverName];
        return next;
      });
      setCallbackUrls((prev) => {
        const next = { ...prev };
        delete next[serverName];
        return next;
      });
      setNotice(res.cleared ? 'Cleared OAuth credentials for ' + serverName + '.' : 'No saved OAuth token found for ' + serverName + '.');
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Failed to clear OAuth credentials for ' + serverName + '.');
    } finally {
      setBusy(null);
    }
  }

  const loadToolsForServer = useCallback(async (serverName: string) => {
    if (!gateway.listMcpServerTools) return;
    setToolsPanels((prev) => ({
      ...prev,
      [serverName]: {
        open: true,
        loading: true,
        error: '',
        filter: prev[serverName]?.filter ?? '',
        policy: prev[serverName]?.policy ?? null,
        tools: prev[serverName]?.tools ?? [],
        draftPerms: prev[serverName]?.draftPerms ?? {},
        draftGated: prev[serverName]?.draftGated ?? true,
      },
    }));
    try {
      const res = await gateway.listMcpServerTools(serverName);
      setToolsPanels((prev) => ({
        ...prev,
        [serverName]: {
          open: true,
          loading: false,
          error: '',
          filter: prev[serverName]?.filter ?? '',
          policy: res.policy,
          tools: res.tools,
          draftPerms: permDraftFromTools(res.tools),
          draftGated: res.policy.gated,
        },
      }));
    } catch (e) {
      setToolsPanels((prev) => ({
        ...prev,
        [serverName]: {
          ...(prev[serverName] ?? {
            open: true,
            filter: '',
            policy: null,
            tools: [],
            draftPerms: {},
            draftGated: true,
          }),
          open: true,
          loading: false,
          error: e instanceof Error ? e.message : 'Failed to load tools for ' + serverName + '.',
        },
      }));
    }
  }, [gateway]);

  function toggleToolsPanel(serverName: string) {
    const existing = toolsPanels[serverName];
    if (existing?.open) {
      setToolsPanels((prev) => ({
        ...prev,
        [serverName]: { ...existing, open: false },
      }));
      return;
    }
    void loadToolsForServer(serverName);
  }

  async function onSaveToolPolicy(serverName: string) {
    if (!gateway.patchMcpServerPolicy) return;
    const panel = toolsPanels[serverName];
    if (!panel) return;
    const permDiff = diffToolPermissions(panel.tools, panel.draftPerms);
    const gatedChanged = panel.policy !== null && panel.draftGated !== panel.policy.gated;
    if (Object.keys(permDiff).length === 0 && !gatedChanged) {
      setNotice('No permission changes to save for ' + serverName + '.');
      return;
    }
    setBusy('policy:' + serverName);
    setError('');
    setNotice('');
    try {
      const res = await gateway.patchMcpServerPolicy(serverName, {
        ...(Object.keys(permDiff).length > 0 ? { permissions: permDiff } : {}),
        ...(gatedChanged ? { gated: panel.draftGated } : {}),
        connect: false,
      });
      if (res.servers.length > 0) syncServers(res.servers);
      setToolsPanels((prev) => ({
        ...prev,
        [serverName]: {
          ...(prev[serverName] ?? panel),
          open: true,
          loading: false,
          error: '',
          policy: res.policy,
          tools: res.tools,
          draftPerms: permDraftFromTools(res.tools),
          draftGated: res.policy.gated,
        },
      }));
      setNotice('Saved tool permissions for ' + serverName + '.');
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Failed to save tool permissions for ' + serverName + '.');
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
        accountLabel: installDraft.accountLabel.trim(),
        url: installDraft.url.trim(),
        token: installDraft.token.trim(),
        instructions: installDraft.instructions,
        connect: installDraft.connect,
      });
      syncServers(updated);
      setInstallingPresetId(null);
      setInstallDraft(null);
      setNotice('Installed ' + preset.title + '.');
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
        <p>Manage connected MCP servers, OAuth sign-in, per-tool permissions, multi-account labels, and per-connector instructions.</p>
        <div className="ns-card">
          <div className="ns-line">
            <div>
              <strong>
                {loading
                  ? 'Loading MCP servers…'
                  : servers.length + ' configured server' + (servers.length === 1 ? '' : 's')}
              </strong>
              <p>Changes to instructions, OAuth tokens, or tool permissions apply immediately when saved.</p>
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
            const isBusy =
              busy === 'save:' + server.name ||
              busy === 'delete:' + server.name ||
              busy === 'policy:' + server.name ||
              (busy !== null && busy.startsWith('oauth-') && busy.endsWith(':' + server.name));
            const badge = authStateBadge(server.authState);
            const badgeStyle = badgeStyleForTone(badge.tone);
            const oauthSummary = formatOAuthSummary(server.oauth);
            const showOAuth = supportsOAuth(server);
            const activeFlow = oauthFlows[server.name];
            const panel = toolsPanels[server.name];
            const toolCounts = panel ? summarizeToolPermissions(panel.tools) : null;
            const filteredTools = panel
              ? panel.tools.filter((t) => {
                  const q = panel.filter.trim().toLowerCase();
                  if (!q) return true;
                  return t.name.toLowerCase().includes(q) || t.description.toLowerCase().includes(q);
                })
              : [];
            const hasPermEdits =
              panel !== undefined &&
              (Object.keys(diffToolPermissions(panel.tools, panel.draftPerms)).length > 0 ||
                (panel.policy !== null && panel.draftGated !== panel.policy.gated));

            return (
              <div className="ns-line" key={server.name} style={{ flexDirection: 'column', alignItems: 'stretch', gap: 10 }}>
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', gap: 12, flexWrap: 'wrap' }}>
                  <div>
                    <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                      <strong style={{ display: 'inline' }}>
                        {server.name}
                        {server.accountLabel ? ' · ' + server.accountLabel : ''}
                      </strong>
                      <span
                        data-auth-state={server.authState}
                        style={{
                          ...badgeStyle,
                          borderRadius: 999,
                          padding: '1px 8px',
                          fontSize: '0.82em',
                          fontWeight: 600,
                          lineHeight: '18px',
                        }}
                      >
                        {badge.label}
                      </span>
                    </div>
                    <p>
                      {server.toolsCount} tool{server.toolsCount === 1 ? '' : 's'} · {server.transport}
                      {server.presetId ? ' · preset: ' + server.presetId : ''}
                      {server.url ? ' · ' + server.url : ''}
                    </p>
                    {oauthSummary && <small style={{ display: 'block', opacity: 0.8 }}>{oauthSummary}</small>}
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
                  {gateway.listMcpServerTools && (
                    <button type="button" disabled={isBusy} onClick={() => toggleToolsPanel(server.name)}>
                      {panel?.open ? 'Hide tools & permissions' : 'Tools & permissions'}
                    </button>
                  )}
                  {showOAuth && gateway.startMcpOAuth && (
                    <button type="button" disabled={isBusy} onClick={() => void onStartOAuth(server)}>
                      {busy === 'oauth-start:' + server.name
                        ? 'Starting OAuth…'
                        : server.oauth
                          ? 'Reconnect OAuth'
                          : 'Sign in (OAuth)'}
                    </button>
                  )}
                  {server.oauth && gateway.refreshMcpOAuth && (
                    <button type="button" disabled={isBusy} onClick={() => void onRefreshOAuth(server.name)}>
                      {busy === 'oauth-refresh:' + server.name ? 'Refreshing…' : 'Refresh token'}
                    </button>
                  )}
                  {server.oauth && gateway.clearMcpOAuth && (
                    <button type="button" disabled={isBusy} onClick={() => void onClearOAuth(server.name)}>
                      {busy === 'oauth-clear:' + server.name ? 'Clearing…' : 'Clear OAuth'}
                    </button>
                  )}
                  <button type="button" disabled={isBusy} onClick={() => void onDeleteServer(server.name)}>
                    {busy === 'delete:' + server.name ? 'Removing…' : 'Remove'}
                  </button>
                </div>

                {activeFlow && (
                  <div
                    style={{
                      display: 'grid',
                      gap: 8,
                      padding: 10,
                      borderRadius: 8,
                      border: '1px solid var(--line)',
                      background: 'rgba(133, 133, 174, 0.08)',
                    }}
                  >
                    <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                      <small>
                        OAuth flow <code>{activeFlow.flowId}</code> · status: <strong>{activeFlow.status}</strong>
                      </small>
                      <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
                        {activeFlow.authorizationUrl && (
                          <a href={activeFlow.authorizationUrl} target="_blank" rel="noreferrer" className="ns-link">
                            Open authorization page
                          </a>
                        )}
                        {gateway.getMcpOAuthStatus && (
                          <button
                            type="button"
                            disabled={isBusy}
                            onClick={() => void onCheckOAuthStatus(server.name, activeFlow.flowId)}
                          >
                            {busy === 'oauth-status:' + server.name ? 'Checking…' : 'Check status'}
                          </button>
                        )}
                      </div>
                    </div>
                    {activeFlow.error && <p role="alert">{activeFlow.error}</p>}
                    {gateway.completeMcpOAuth && activeFlow.status === 'pending' && (
                      <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
                        <input
                          type="url"
                          aria-label={'OAuth callback URL for ' + server.name}
                          placeholder="Paste redirect callback URL (http://127.0.0.1:.../callback?code=...&state=...)"
                          style={{ flex: '1 1 260px' }}
                          value={callbackUrls[server.name] ?? ''}
                          disabled={isBusy}
                          onChange={(e) =>
                            setCallbackUrls((prev) => ({ ...prev, [server.name]: e.target.value }))
                          }
                        />
                        <button
                          type="button"
                          disabled={isBusy || !(callbackUrls[server.name] ?? '').trim()}
                          onClick={() => void onCompleteOAuth(server.name)}
                        >
                          {busy === 'oauth-complete:' + server.name ? 'Completing…' : 'Complete OAuth'}
                        </button>
                      </div>
                    )}
                  </div>
                )}

                {panel?.open && (
                  <div
                    style={{
                      display: 'grid',
                      gap: 8,
                      padding: 10,
                      borderRadius: 8,
                      border: '1px solid var(--line)',
                      background: 'rgba(133, 133, 174, 0.06)',
                    }}
                  >
                    <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                      <div>
                        <strong>Per-tool permissions</strong>
                        {toolCounts && (
                          <small style={{ display: 'block', opacity: 0.78 }}>
                            {toolCounts.total} tool{toolCounts.total === 1 ? '' : 's'} · {toolCounts.allow} allow · {toolCounts.ask} ask · {toolCounts.block} block
                          </small>
                        )}
                      </div>
                      <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
                        <button type="button" disabled={panel.loading || isBusy} onClick={() => void loadToolsForServer(server.name)}>
                          {panel.loading ? 'Loading…' : 'Refresh tools'}
                        </button>
                        {gateway.patchMcpServerPolicy && (
                          <button
                            type="button"
                            disabled={panel.loading || isBusy || !hasPermEdits}
                            onClick={() => void onSaveToolPolicy(server.name)}
                          >
                            {busy === 'policy:' + server.name ? 'Saving…' : 'Save permissions'}
                          </button>
                        )}
                      </div>
                    </div>

                    {panel.error && <p role="alert">{panel.error}</p>}

                    {panel.policy && (
                      <label style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}>
                        <input
                          type="checkbox"
                          checked={panel.draftGated}
                          disabled={panel.loading || isBusy}
                          onChange={(e) =>
                            setToolsPanels((prev) => ({
                              ...prev,
                              [server.name]: { ...panel, draftGated: e.target.checked },
                            }))
                          }
                        />
                        <small>Require approval for non-read-only tools (gated)</small>
                      </label>
                    )}

                    {panel.tools.length > 5 && (
                      <input
                        type="search"
                        aria-label={'Filter tools for ' + server.name}
                        placeholder="Filter tools by name or description"
                        value={panel.filter}
                        onChange={(e) =>
                          setToolsPanels((prev) => ({
                            ...prev,
                            [server.name]: { ...panel, filter: e.target.value },
                          }))
                        }
                      />
                    )}

                    {!panel.loading && panel.tools.length === 0 && (
                      <small style={{ opacity: 0.75 }}>
                        No tools discovered yet. Connect or reload this server to inspect and configure per-tool permissions.
                      </small>
                    )}

                    {filteredTools.map((tool) => {
                      const currentPerm = panel.draftPerms[tool.name] ?? tool.permission;
                      return (
                        <div
                          key={tool.name}
                          style={{
                            display: 'flex',
                            justifyContent: 'space-between',
                            alignItems: 'center',
                            gap: 10,
                            paddingTop: 6,
                            borderTop: '1px solid var(--line)',
                            flexWrap: 'wrap',
                          }}
                        >
                          <div style={{ flex: '1 1 200px' }}>
                            <code style={{ fontWeight: 600 }}>{tool.name}</code>
                            {tool.description && <small style={{ display: 'block', opacity: 0.75 }}>{tool.description}</small>}
                          </div>
                          <select
                            aria-label={'Permission for ' + server.name + ' tool ' + tool.name}
                            value={currentPerm}
                            disabled={isBusy || !gateway.patchMcpServerPolicy}
                            onChange={(e) => {
                              const nextPerm = e.target.value as McpToolPermission;
                              setToolsPanels((prev) => ({
                                ...prev,
                                [server.name]: {
                                  ...panel,
                                  draftPerms: { ...panel.draftPerms, [tool.name]: nextPerm },
                                },
                              }));
                            }}
                          >
                            <option value="allow">Allow (read-only)</option>
                            <option value="ask">Ask</option>
                            <option value="block">Block</option>
                          </select>
                        </div>
                      );
                    })}
                  </div>
                )}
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
