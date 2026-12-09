/** Live Gateway MCP Add-ons panel: view, reload, quick-add presets, or configure custom MCP servers. */
import { useCallback, useEffect, useState } from 'react';
import { api } from '../api';

type McpOAuthInfo = {
  scope?: string;
  has_refresh_token?: boolean;
  expires_in_s?: number | null;
  expired?: boolean;
};

type McpServer = {
  name: string;
  transport: string;
  url?: string;
  connected: boolean;
  tools_count: number;
  error?: string;
  last_checked_at?: number;
  oauth?: McpOAuthInfo;
};

type McpPreset = {
  preset_id: string;
  label?: string;
  name?: string;
  description?: string;
  transport?: string;
  url?: string;
  command?: string;
};

export function GatewayMcpAddons() {
  const [servers, setServers] = useState<McpServer[]>([]);
  const [presets, setPresets] = useState<McpPreset[]>([]);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState('');
  const [authorizationUrl, setAuthorizationUrl] = useState('');
  const [showCustom, setShowCustom] = useState(false);
  const [name, setName] = useState('');
  const [transport, setTransport] = useState<'streamable_http' | 'stdio' | 'sse'>('streamable_http');
  const [url, setUrl] = useState('');
  const [command, setCommand] = useState('');
  const [argsText, setArgsText] = useState('');
  const [bearerToken, setBearerToken] = useState('');
  const [oauthScope, setOauthScope] = useState('');

  const confirmServers = (items: McpServer[] | undefined, target?: { name: string; present: boolean }) => {
    if (!Array.isArray(items) || !items.every(server => typeof server?.name === 'string') ||
        (target && items.some(server => server.name === target.name) !== target.present)) {
      throw new Error('Gateway did not confirm the MCP add-on change.');
    }
    setServers(items);
    return items;
  };

  const finishCustom = () => {
    setName('');
    setTransport('streamable_http');
    setUrl('');
    setCommand('');
    setArgsText('');
    setBearerToken('');
    setOauthScope('');
    setShowCustom(false);
  };

  const load = useCallback(async () => {
    try {
      const res = await api<{ servers?: McpServer[]; presets?: McpPreset[] }>('/v1/mcp/servers');
      setServers(Array.isArray(res?.servers) ? res.servers : []);
      setPresets(Array.isArray(res?.presets) ? res.presets : []);
    } catch (e) {
      setNotice((e as Error).message || 'Could not load Gateway MCP add-ons.');
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const reloadAll = async () => {
    setBusy(true);
    setNotice('');
    try {
      const res = await fetch('/v1/mcp/reload', { method: 'POST', headers: { 'X-Jaeger-Request': '1' } });
      const data = (await res.json().catch(() => ({}))) as { ok?: boolean; servers?: McpServer[]; error?: string };
      if (!res.ok || data.ok === false) {
        setNotice(data.error || `Reload failed (HTTP ${res.status}).`);
      } else {
        confirmServers(data.servers);
        setNotice('MCP add-ons reloaded from ~/.jaeger/mcp_servers.json.');
      }
    } catch (e) {
      setNotice((e as Error).message || 'Reload failed.');
    } finally {
      setBusy(false);
    }
  };

  const addPreset = async (presetId: string) => {
    setBusy(true);
    setNotice('');
    try {
      const res = await fetch('/v1/mcp/servers', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'X-Jaeger-Request': '1' },
        body: JSON.stringify({ preset: presetId, connect: true }),
      });
      const data = (await res.json().catch(() => ({}))) as { ok?: boolean; servers?: McpServer[]; error?: string };
      if (!res.ok || data.ok === false) {
        setNotice(data.error || `Could not install preset ${presetId}.`);
      } else {
        const confirmed = confirmServers(data.servers, { name: presetId, present: true });
        const connected = confirmed.find(server => server.name === presetId)?.connected === true;
        setNotice(connected
          ? `Installed and connected MCP add-on "${presetId}".`
          : `Installed MCP add-on "${presetId}". Connection is unavailable.`);
      }
    } catch (e) {
      setNotice((e as Error).message || 'Could not install preset.');
    } finally {
      setBusy(false);
    }
  };

  const saveCustom = async (e: React.FormEvent) => {
    e.preventDefault();
    const cleanName = name.trim();
    if (busy || !cleanName) return;
    setBusy(true);
    setNotice('');
    try {
      const body: Record<string, unknown> = {
        name: cleanName,
        transport,
        connect: true,
      };
      if (transport === 'stdio') {
        body.command = command.trim();
        body.args = argsText.trim() ? argsText.trim().split(/\s+/) : [];
      } else {
        body.url = url.trim();
        if (bearerToken.trim()) body.bearer_token = bearerToken.trim();
      }
      const res = await fetch('/v1/mcp/servers', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'X-Jaeger-Request': '1' },
        body: JSON.stringify(body),
      });
      const data = (await res.json().catch(() => ({}))) as { ok?: boolean; servers?: McpServer[]; error?: string };
      if (!res.ok || data.ok === false) {
        setNotice(data.error || `Could not save add-on (HTTP ${res.status}).`);
      } else {
        confirmServers(data.servers, { name: cleanName, present: true });
        setNotice(`Saved MCP add-on "${cleanName}".`);
        finishCustom();
      }
    } catch (err) {
      setNotice((err as Error).message || 'Could not save add-on.');
    } finally {
      setBusy(false);
    }
  };

  const startOAuth = async (srvName: string, srvUrl: string, scopeStr = '', onConnected?: () => void) => {
    const cleanName = srvName.trim();
    const cleanUrl = srvUrl.trim();
    if (!cleanName || !cleanUrl) {
      setNotice('Enter both an add-on name and remote MCP server URL to connect via OAuth.');
      return;
    }
    setBusy(true);
    setAuthorizationUrl('');
    setNotice(`Starting OAuth 2.1 PKCE handshake for "${cleanName}"…`);
    try {
      const res = await fetch('/v1/mcp/oauth/start', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'X-Jaeger-Request': '1' },
        body: JSON.stringify({ name: cleanName, url: cleanUrl, scope: scopeStr.trim(), open_browser: true }),
      });
      const data = (await res.json().catch(() => ({}))) as {
        ok?: boolean;
        flow_id?: string;
        authorization_url?: string;
        browser_opened?: boolean;
        error?: string;
      };
      if (!res.ok || data.ok === false || !data.flow_id) {
        setNotice(data.error || `OAuth start failed (HTTP ${res.status}).`);
        return;
      }
      const fallbackUrl = data.browser_opened === false && /^https?:\/\//i.test(data.authorization_url ?? '')
        ? data.authorization_url : undefined;
      setAuthorizationUrl(fallbackUrl ?? '');
      setNotice(data.browser_opened === false
        ? `Could not open browser authorization for "${cleanName}".`
        : `Browser authorization opened for "${cleanName}". Approve access in your browser to finish connecting.`);
      const flowId = data.flow_id;
      // Give the Gateway's five-minute authorization window time to expire.
      for (let i = 0; i < 151; i++) {
        await new Promise((r) => setTimeout(r, 2000));
        const st = await api<{ ok?: boolean; flow?: { status?: string; error?: string }; servers?: McpServer[] }>(
          `/v1/mcp/oauth/status?flow_id=${encodeURIComponent(flowId)}`,
        ).catch(() => null);
        const status = st?.flow?.status;
        if (status === 'completed') {
          const confirmed = confirmServers(st?.ok === false ? undefined : st?.servers, { name: cleanName, present: true });
          const connected = confirmed.find(server => server.name === cleanName)?.connected === true;
          setNotice(connected ? `OAuth connected "${cleanName}" with automatic token refresh.`
            : `Authorized "${cleanName}" with OAuth. Connection is unavailable.`);
          onConnected?.();
          return;
        }
        if (status === 'error' || status === 'expired') {
          setNotice(st?.flow?.error || `OAuth authorization ${status} for "${cleanName}".`);
          return;
        }
      }
      setNotice(`OAuth authorization timed out for "${cleanName}". Try connecting again.`);
    } catch (e) {
      setNotice((e as Error).message || 'OAuth start failed.');
    } finally {
      setAuthorizationUrl('');
      setBusy(false);
    }
  };

  const refreshOAuth = async (srvName: string) => {
    setBusy(true);
    setNotice('');
    try {
      const res = await fetch('/v1/mcp/oauth/refresh', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'X-Jaeger-Request': '1' },
        body: JSON.stringify({ name: srvName }),
      });
      const data = (await res.json().catch(() => ({}))) as { ok?: boolean; servers?: McpServer[]; error?: string };
      if (!res.ok || data.ok === false) {
        setNotice(data.error || `OAuth refresh failed for "${srvName}".`);
      } else {
        const confirmed = confirmServers(data.servers, { name: srvName, present: true });
        const connected = confirmed.find(server => server.name === srvName)?.connected === true;
        setNotice(connected ? `Refreshed OAuth token and reconnected "${srvName}".`
          : `Refreshed OAuth token for "${srvName}". Connection is unavailable.`);
      }
    } catch (e) {
      setNotice((e as Error).message || 'OAuth refresh failed.');
    } finally {
      setBusy(false);
    }
  };

  const removeServer = async (srvName: string) => {
    setBusy(true);
    setNotice('');
    try {
      const res = await fetch(`/v1/mcp/servers/${encodeURIComponent(srvName)}`, {
        method: 'DELETE',
        headers: { 'X-Jaeger-Request': '1' },
      });
      const data = (await res.json().catch(() => ({}))) as { ok?: boolean; servers?: McpServer[]; error?: string };
      if (!res.ok || data.ok === false) {
        setNotice(data.error || `Could not remove ${srvName}.`);
      } else {
        confirmServers(data.servers, { name: srvName, present: false });
        setNotice(`Removed MCP add-on "${srvName}".`);
      }
    } catch (e) {
      setNotice((e as Error).message || 'Remove failed.');
    } finally {
      setBusy(false);
    }
  };

  const configuredNames = new Set(servers.map((s) => s.name.toLowerCase()));
  const availablePresets = presets.filter((p) => !configuredNames.has(String(p.preset_id || '').toLowerCase()));

  return (
    <section
      className="settings-section gateway-mcp-addons"
      aria-label="Gateway MCP Add-ons"
      style={{
        border: '1px solid var(--aether-color-border, #344253)',
        borderRadius: 12,
        padding: '14px 16px',
        marginBottom: 18,
        background: 'var(--aether-color-bg-panel)',
        color: 'var(--aether-color-text)',
      }}
    >
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 10, marginBottom: 10 }}>
        <div>
          <h3 style={{ margin: 0, fontSize: 15 }}>Live Gateway MCP Add-ons ({servers.length})</h3>
          <p style={{ margin: '2px 0 0', fontSize: 12, color: 'var(--aether-color-text-soft, var(--aether-color-text))' }}>
            Connected MCP tool servers managed in <code>~/.jaeger/mcp_servers.json</code>.
          </p>
        </div>
        <div className="page-actions" style={{ display: 'flex', gap: 8 }}>
          <button type="button" disabled={busy} onClick={() => setShowCustom((v) => !v)}>
            {showCustom ? 'Close custom form' : '+ Add custom MCP'}
          </button>
          <button type="button" disabled={busy} onClick={() => void reloadAll()}>
            {busy ? 'Reloading…' : 'Reload all MCP'}
          </button>
        </div>
      </div>

      {notice && (
        <p role="status" className="dim" style={{ margin: '0 0 10px', fontSize: 12 }}>
          {notice}
        </p>
      )}
      {authorizationUrl && <a href={authorizationUrl} target="_blank" rel="noreferrer">Open authorization in a new tab</a>}

      {showCustom && (
        <form
          onSubmit={(e) => void saveCustom(e)}
          style={{
            display: 'grid',
            gap: 8,
            padding: 12,
            marginBottom: 12,
            borderRadius: 10,
            border: '1px solid var(--aether-color-border-control, #46596f)',
            background: 'var(--aether-color-bg-inset, #243142)',
          }}
        >
          <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(180px, 1fr))', gap: 8 }}>
            <label style={{ display: 'grid', gap: 4, fontSize: 12 }}>
              Add-on name
              <input aria-label="MCP add-on name" required placeholder="e.g. monarch" value={name} onChange={(e) => setName(e.target.value)} />
            </label>
            <label style={{ display: 'grid', gap: 4, fontSize: 12 }}>
              Transport
              <select aria-label="MCP transport" value={transport} onChange={(e) => setTransport(e.target.value as 'streamable_http' | 'stdio' | 'sse')}>
                <option value="streamable_http">Remote HTTP (streamable_http)</option>
                <option value="sse">Remote SSE (sse)</option>
                <option value="stdio">Local Command (stdio)</option>
              </select>
            </label>
          </div>
          {transport === 'stdio' ? (
            <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(180px, 1fr))', gap: 8 }}>
              <label style={{ display: 'grid', gap: 4, fontSize: 12 }}>
                Command
                <input aria-label="MCP command" required placeholder="npx" value={command} onChange={(e) => setCommand(e.target.value)} />
              </label>
              <label style={{ display: 'grid', gap: 4, fontSize: 12 }}>
                Arguments (space-separated)
                <input aria-label="MCP arguments" placeholder="-y @example/mcp-server" value={argsText} onChange={(e) => setArgsText(e.target.value)} />
              </label>
            </div>
          ) : (
            <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(180px, 1fr))', gap: 8 }}>
              <label style={{ display: 'grid', gap: 4, fontSize: 12 }}>
                Server URL
                <input aria-label="MCP server URL" required type="url" placeholder="https://api.example.com/mcp" value={url} onChange={(e) => setUrl(e.target.value)} />
              </label>
              <label style={{ display: 'grid', gap: 4, fontSize: 12 }}>
                Bearer token (optional)
                <input aria-label="MCP bearer token" type="password" placeholder="Optional static API token" value={bearerToken} onChange={(e) => setBearerToken(e.target.value)} />
              </label>
              <label style={{ display: 'grid', gap: 4, fontSize: 12 }}>
                OAuth scopes (optional)
                <input aria-label="MCP OAuth scopes" placeholder="e.g. mcp:read mcp:write" value={oauthScope} onChange={(e) => setOauthScope(e.target.value)} />
              </label>
            </div>
          )}
          <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8 }}>
            <button type="submit" className="primary" disabled={busy}>
              Save &amp; connect add-on
            </button>
            {transport !== 'stdio' && (
              <button type="button" disabled={busy || !name.trim() || !url.trim()} onClick={() => void startOAuth(name, url, oauthScope, finishCustom)}>
                Connect with OAuth
              </button>
            )}
          </div>
        </form>
      )}

      {servers.length > 0 ? (
        <div style={{ display: 'grid', gap: 8 }}>
          {servers.map((srv) => (
            <div
              key={srv.name}
              style={{
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'space-between',
                gap: 10,
                flexWrap: 'wrap',
                padding: '8px 12px',
                borderRadius: 8,
                border: '1px solid var(--aether-color-border-subtle, #2a3646)',
                background: 'var(--aether-color-bg-control, #202c3b)',
              }}
            >
              <div style={{ minWidth: 0, flex: '1 1 220px' }}>
                <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                  <strong>{srv.name}</strong>
                  <span style={{ fontSize: 11, color: 'var(--aether-color-text-soft, var(--aether-color-text))' }}>({srv.transport})</span>
                  <span
                    style={{
                      fontSize: 11,
                      fontWeight: 600,
                      padding: '2px 8px',
                      borderRadius: 999,
                      border: srv.connected ? '1px solid rgba(34,197,94,0.55)' : '1px solid rgba(239,68,68,0.55)',
                      background: srv.connected ? 'rgba(34,197,94,0.16)' : 'rgba(239,68,68,0.14)',
                      color: 'var(--aether-color-text)',
                    }}
                  >
                    {srv.connected ? `Connected · ${srv.tools_count} tools` : 'Disconnected'}
                  </span>
                  {srv.oauth && (
                    <span
                      style={{
                        fontSize: 11,
                        padding: '2px 8px',
                        borderRadius: 999,
                        border: '1px solid var(--aether-color-border-control, #46596f)',
                        color: 'var(--aether-color-text-soft, var(--aether-color-text))',
                      }}
                    >
                      OAuth{srv.oauth.scope ? ` · ${srv.oauth.scope}` : ''}{srv.oauth.has_refresh_token ? ' · auto-refresh' : ''}
                    </span>
                  )}
                </div>
                {srv.error && (
                  <p style={{ margin: '4px 0 0', fontSize: 11, color: 'var(--aether-color-text)', overflowWrap: 'anywhere' }}>
                    Error: {srv.error}
                  </p>
                )}
              </div>
              <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
                {srv.transport !== 'stdio' && srv.url && (
                  <button type="button" disabled={busy} onClick={() => void startOAuth(srv.name, srv.url || '', srv.oauth?.scope || '')}>
                    {srv.oauth ? 'Re-auth OAuth' : 'OAuth Connect'}
                  </button>
                )}
                {srv.oauth?.has_refresh_token && (
                  <button type="button" disabled={busy} onClick={() => void refreshOAuth(srv.name)}>
                    Refresh token
                  </button>
                )}
                <button type="button" disabled={busy} onClick={() => void removeServer(srv.name)}>
                  Remove
                </button>
              </div>
            </div>
          ))}
        </div>
      ) : (
        <p className="dim" style={{ margin: 0, fontSize: 12 }}>
          No Gateway MCP add-ons connected yet.
        </p>
      )}

      {availablePresets.length > 0 && (
        <div style={{ marginTop: 12, display: 'flex', alignItems: 'center', flexWrap: 'wrap', gap: 6 }}>
          <span style={{ fontSize: 12, color: 'var(--aether-color-text-soft, var(--aether-color-text))' }}>Quick-add preset:</span>
          {availablePresets.map((p) => (
            <button
              key={p.preset_id}
              type="button"
              disabled={busy}
              title={p.description || p.preset_id}
              onClick={() => void addPreset(p.preset_id)}
              style={{ fontSize: 12, minHeight: 28, padding: '3px 10px' }}
            >
              + {p.label || p.name || p.preset_id}
            </button>
          ))}
        </div>
      )}
    </section>
  );
}
