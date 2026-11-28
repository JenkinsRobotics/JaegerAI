import { useState } from "react";
import { Boxes, Plug, RefreshCw, Shield, Trash2 } from "lucide-react";
import { EmptyState, PageHeader, SectionCard, StatGrid, StatusBadge } from "./WorkspaceChrome";

export interface McpServerItem {
  name: string;
  transport: string;
  connected: boolean;
  tools_count: number;
  error?: string;
}

export function IntegrationsPage({
  baseUrl,
  servers,
  onServersChange,
}: {
  baseUrl: string;
  servers: McpServerItem[];
  onServersChange: (next: McpServerItem[]) => void;
}) {
  const [mcpAetherUrl, setMcpAetherUrl] = useState("http://127.0.0.1:8780/mcp");
  const [mcpAetherToken, setMcpAetherToken] = useState("");
  const [mcpNewName, setMcpNewName] = useState("");
  const [mcpNewUrl, setMcpNewUrl] = useState("");
  const [presetBusy, setPresetBusy] = useState("");
  const [notice, setNotice] = useState("");

  const connectedCount = servers.filter((s) => s.connected).length;
  const totalTools = servers.reduce((sum, s) => sum + (s.tools_count || 0), 0);

  return (
    <div className="jg-content jg-workspace-page">
      <PageHeader
        eyebrow="Ecosystem & MCP"
        icon={<Plug size={14} />}
        title="Integrations & MCP Servers"
        subtitle="Bridge Jaeger directly into Aether Studio, Aether-CAD, REA, DaVinci Resolve, Blender, and custom HTTP MCP servers."
        actions={
          <button
            type="button"
            className="jg-btn"
            onClick={async () => {
              const r = await fetch(`${baseUrl}/v1/mcp/reload`, { method: "POST" });
              if (r.ok) {
                onServersChange((await r.json()).servers ?? []);
                setNotice("Hot-reloaded MCP servers.");
              }
            }}
          >
            <RefreshCw size={14} aria-hidden="true" />
            <span>Hot-Reload</span>
          </button>
        }
      />

      <StatGrid
        items={[
          { label: "Configured Servers", value: servers.length },
          { label: "Connected", value: connectedCount, tone: connectedCount > 0 ? "ok" : "default" },
          { label: "External Tools", value: totalTools, tone: totalTools > 0 ? "accent" : "default" },
        ]}
      />

      <SectionCard title="One-Click Ecosystem MCP Presets" subtitle="Native Jenkins Robotics and engineering toolkits.">
        <div className="jg-preset-grid">
          <div className="jg-preset-card">
            <div className="jg-preset-card-head">
              <div className="jg-preset-card-title">
                <Boxes size={16} aria-hidden="true" />
                <strong>Aether Studio &amp; Aether-CAD</strong>
              </div>
              <StatusBadge tone="accent">streamable_http</StatusBadge>
            </div>
            <p className="jg-muted">
              17 CAD part/assembly tools + viewport PNG visual inspection (<code>:8780</code>).
            </p>
            <input
              className="jg-input"
              aria-label="Aether Studio MCP URL"
              placeholder="http://127.0.0.1:8780/mcp"
              value={mcpAetherUrl}
              onChange={(e) => setMcpAetherUrl(e.target.value)}
            />
            <input
              className="jg-input"
              type="password"
              aria-label="Aether Studio Bearer Token"
              placeholder="Agent Connection Bearer Token (optional)"
              value={mcpAetherToken}
              onChange={(e) => setMcpAetherToken(e.target.value)}
            />
            <button
              type="button"
              className="jg-btn jg-btn-primary"
              disabled={presetBusy !== ""}
              onClick={async () => {
                setPresetBusy("aether_studio");
                setNotice("");
                try {
                  const r = await fetch(`${baseUrl}/v1/mcp/servers`, {
                    method: "POST",
                    headers: { "Content-Type": "application/json" },
                    body: JSON.stringify({
                      preset: "aether_studio",
                      url: mcpAetherUrl.trim() || "http://127.0.0.1:8780/mcp",
                      bearer_token: mcpAetherToken.trim() || undefined,
                      connect: true,
                    }),
                  });
                  const d = await r.json();
                  if (r.ok) {
                    onServersChange(d.servers ?? []);
                    setMcpAetherToken("");
                    setNotice("Saved Aether Studio MCP preset.");
                  } else {
                    setNotice(d.error || "Could not add Aether Studio preset.");
                  }
                } catch {
                  setNotice("Gateway unreachable.");
                } finally {
                  setPresetBusy("");
                }
              }}
            >
              {presetBusy === "aether_studio" ? "Connecting…" : "Connect Aether Studio"}
            </button>
          </div>

          <div className="jg-preset-card">
            <div className="jg-preset-card-head">
              <div className="jg-preset-card-title">
                <Shield size={16} aria-hidden="true" />
                <strong>REA (Reverse Engineer Anything)</strong>
              </div>
              <StatusBadge>stdio</StatusBadge>
            </div>
            <p className="jg-muted">
              Bridges Ghidra, Hopper, JADX, Electron &amp; APK binary analysis via <code>npx -y rea-agents mcp</code>.
            </p>
            <button
              type="button"
              className="jg-btn jg-preset-card-cta"
              disabled={presetBusy !== ""}
              onClick={async () => {
                setPresetBusy("rea");
                setNotice("");
                try {
                  const r = await fetch(`${baseUrl}/v1/mcp/servers`, {
                    method: "POST",
                    headers: { "Content-Type": "application/json" },
                    body: JSON.stringify({ preset: "rea", connect: true }),
                  });
                  const d = await r.json();
                  if (r.ok) {
                    onServersChange(d.servers ?? []);
                    setNotice("Saved REA MCP preset.");
                  } else {
                    setNotice(d.error || "Could not add REA preset.");
                  }
                } catch {
                  setNotice("Gateway unreachable.");
                } finally {
                  setPresetBusy("");
                }
              }}
            >
              {presetBusy === "rea" ? "Connecting…" : "Connect REA"}
            </button>
          </div>
        </div>
        {notice && (
          <div className="jg-status-banner" role="status">
            {notice}
          </div>
        )}
      </SectionCard>

      <SectionCard
        title="Live MCP Servers"
        subtitle="Connect any streamable HTTP MCP endpoint or manage servers stored in ~/.jaeger/mcp_servers.json."
      >
        <form
          className="jg-inline-form"
          onSubmit={async (e) => {
            e.preventDefault();
            if (!mcpNewName.trim() || !mcpNewUrl.trim()) return;
            const r = await fetch(`${baseUrl}/v1/mcp/servers`, {
              method: "POST",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify({
                name: mcpNewName.trim(),
                transport: "streamable_http",
                url: mcpNewUrl.trim(),
                connect: true,
              }),
            });
            if (r.ok) {
              setMcpNewName("");
              setMcpNewUrl("");
              onServersChange((await r.json()).servers ?? []);
            }
          }}
        >
          <input
            className="jg-input"
            placeholder="Name (e.g. aether_studio)"
            value={mcpNewName}
            onChange={(e) => setMcpNewName(e.target.value)}
          />
          <input
            className="jg-input"
            placeholder="HTTP MCP URL"
            value={mcpNewUrl}
            onChange={(e) => setMcpNewUrl(e.target.value)}
          />
          <button type="submit" className="jg-btn jg-btn-primary">+ Connect</button>
        </form>

        {servers.length === 0 ? (
          <EmptyState
            icon={<Plug size={22} />}
            title="No external MCP servers configured"
            description="Use one of the Jenkins Robotics presets above or connect a custom HTTP MCP URL."
          />
        ) : (
          <div className="jg-list-stack">
            {servers.map((m) => (
              <div key={m.name} className="jg-list-row">
                <div className="jg-list-row-copy">
                  <strong>{m.name}</strong>
                  <span className="jg-muted">Transport: {m.transport}{m.error ? ` · ${m.error}` : ""}</span>
                </div>
                <div className="jg-list-row-actions">
                  <StatusBadge tone={m.connected ? "ok" : "default"}>
                    {m.connected ? `Connected (${m.tools_count})` : "Offline"}
                  </StatusBadge>
                  <button
                    type="button"
                    className="jg-btn-ghost"
                    onClick={async () => {
                      const r = await fetch(`${baseUrl}/v1/mcp/servers/${encodeURIComponent(m.name)}`, { method: "DELETE" });
                      if (r.ok) onServersChange((await r.json()).servers ?? []);
                    }}
                  >
                    <Trash2 size={13} aria-hidden="true" />
                    <span>Remove</span>
                  </button>
                </div>
              </div>
            ))}
          </div>
        )}
      </SectionCard>
    </div>
  );
}
