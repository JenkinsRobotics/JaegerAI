import { useCallback, useEffect, useState } from "react";
import { Boxes, Download, Home, Plug, RefreshCw, Shield, Trash2 } from "lucide-react";
import { EmptyState, PageHeader, SectionCard, StatGrid, StatusBadge } from "./WorkspaceChrome";

export interface McpServerItem {
  name: string;
  transport: string;
  connected: boolean;
  tools_count: number;
  error?: string;
}

interface AppleHomeStatus {
  ok?: boolean;
  macos?: boolean;
  homeclaw_installed?: boolean;
  homeclaw_running?: boolean;
  homeclaw_http_mcp_ready?: boolean;
  homeclaw_app_store_url?: string;
  mas_available?: boolean;
  recommended_transport?: string;
  shortcuts_available?: boolean;
  shortcuts_count?: number;
  mcp_configured?: boolean;
  mcp_connected?: boolean;
  mcp_transport?: string;
  mcp_error?: string;
  homekit_tools_count?: number;
}

interface McpConfirmation {
  name: string;
  present: boolean;
  after?: () => void;
  busy?: string;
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
  const [appleHome, setAppleHome] = useState<AppleHomeStatus | null>(null);

  const loadAppleHome = useCallback(async () => {
    try {
      const r = await fetch(`${baseUrl}/v1/integrations/apple-home/status`);
      if (r.ok) setAppleHome(await r.json());
    } catch {
      /* optional macOS addon */
    }
  }, [baseUrl]);

  useEffect(() => {
    void loadAppleHome();
  }, [loadAppleHome]);

  const runAppleHomeSetup = async (action: "install" | "launch" | "connect" | "disable") => {
    setPresetBusy(`apple_home_${action}`);
    setNotice("");
    try {
      const r = await fetch(`${baseUrl}/v1/integrations/apple-home/setup`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ action }),
      });
      const d = await r.json();
      if (d.status) setAppleHome(d.status);
      if (Array.isArray(d.servers)) onServersChange(d.servers);
      setNotice(d.message || d.error || (r.ok ? "Updated Apple Home addon." : "Apple Home setup failed."));
    } catch {
      setNotice("Gateway unreachable.");
    } finally {
      setPresetBusy("");
    }
  };

  const updateMcp = async (path: string, request: RequestInit, success: string, confirmation?: McpConfirmation) => {
    setPresetBusy(confirmation?.busy ?? "mcp");
    setNotice("");
    try {
      const response = await fetch(`${baseUrl}/v1/mcp/${path}`, request);
      const result = await response.json().catch(() => ({}));
      if (!response.ok || result.ok === false) {
        setNotice(result.error || `MCP request failed (HTTP ${response.status}).`);
        return;
      }
      const confirmed = result.servers;
      if (!Array.isArray(confirmed) || !confirmed.every(server => typeof server?.name === "string") ||
          (confirmation && confirmed.some(server => server.name === confirmation.name) !== confirmation.present)) {
        setNotice("Gateway did not confirm the MCP server change.");
        return;
      }
      onServersChange(confirmed);
      confirmation?.after?.();
      setNotice(success);
    } catch {
      setNotice("Gateway unreachable.");
    } finally {
      setPresetBusy("");
    }
  };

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
            disabled={presetBusy !== ""}
            onClick={async () => {
              await updateMcp("reload", { method: "POST" }, "Hot-reloaded MCP servers.");
              void loadAppleHome();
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
              disabled={presetBusy !== ""}
              value={mcpAetherUrl}
              onChange={(e) => setMcpAetherUrl(e.target.value)}
            />
            <input
              className="jg-input"
              type="password"
              aria-label="Aether Studio Bearer Token"
              placeholder="Agent Connection Bearer Token (optional)"
              disabled={presetBusy !== ""}
              value={mcpAetherToken}
              onChange={(e) => setMcpAetherToken(e.target.value)}
            />
            <button
              type="button"
              className="jg-btn jg-btn-primary"
              disabled={presetBusy !== ""}
              onClick={() => void updateMcp("servers", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({
                  preset: "aether_studio",
                  url: mcpAetherUrl.trim() || "http://127.0.0.1:8780/mcp",
                  bearer_token: mcpAetherToken.trim() || undefined,
                  connect: true,
                }),
              }, "Saved Aether Studio MCP preset.", {
                name: "aether_studio", present: true, busy: "aether_studio", after: () => setMcpAetherToken(""),
              })}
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
              onClick={() => void updateMcp("servers", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ preset: "rea", connect: true }),
              }, "Saved REA MCP preset.", { name: "rea", present: true, busy: "rea" })}
            >
              {presetBusy === "rea" ? "Connecting…" : "Connect REA"}
            </button>
          </div>

          <div className="jg-preset-card">
            <div className="jg-preset-card-head">
              <div className="jg-preset-card-title">
                <Home size={16} aria-hidden="true" />
                <strong>Apple Home (HomeClaw + Shortcuts)</strong>
              </div>
              <StatusBadge
                tone={
                  appleHome?.mcp_connected
                    ? "ok"
                    : appleHome?.homeclaw_installed
                      ? "accent"
                      : "default"
                }
              >
                {appleHome?.mcp_connected
                  ? `Connected · ${appleHome.homekit_tools_count ?? 0} tools`
                  : appleHome?.homeclaw_installed
                    ? appleHome.homeclaw_running
                      ? "HomeClaw Running"
                      : "HomeClaw Installed"
                    : appleHome?.shortcuts_available
                      ? `Shortcuts (${appleHome.shortcuts_count ?? 0})`
                      : "macOS Addon"}
              </StatusBadge>
            </div>
            <p className="jg-muted">
              Deep Apple HomeKit control &amp; management — lights, thermostats, blinds, rooms, zones, groups,
              renaming devices &amp; rooms, scenes, and automations locally via{" "}
              <code>HomeClaw.app</code>, plus native Apple Shortcuts out of the box.
            </p>
            {appleHome ? (
              <div className="jg-muted">
                <span>
                  Shortcuts:{" "}
                  <strong>
                    {appleHome.shortcuts_available
                      ? `${appleHome.shortcuts_count ?? 0} ready`
                      : "unavailable"}
                  </strong>
                </span>
                {" · "}
                <span>
                  HomeClaw:{" "}
                  <strong>
                    {appleHome.homeclaw_installed
                      ? appleHome.homeclaw_running
                        ? "running"
                        : "installed"
                      : "not installed"}
                  </strong>
                </span>
              </div>
            ) : null}
            <div className="jg-row-actions">
              {!appleHome?.homeclaw_installed && !appleHome?.homeclaw_http_mcp_ready ? (
                <>
                  <button
                    type="button"
                    className="jg-btn jg-btn-primary"
                    disabled={presetBusy !== ""}
                    onClick={() => void runAppleHomeSetup("install")}
                  >
                    <Download size={14} aria-hidden="true" />
                    <span>
                      {presetBusy === "apple_home_install"
                        ? "Opening App Store…"
                        : appleHome?.mas_available
                          ? "Install HomeClaw"
                          : "Install HomeClaw (App Store)"}
                    </span>
                  </button>
                  <button
                    type="button"
                    className="jg-btn"
                    disabled={presetBusy !== ""}
                    onClick={() => void runAppleHomeSetup("connect")}
                  >
                    {presetBusy === "apple_home_connect" ? "Checking…" : "Check & Connect"}
                  </button>
                </>
              ) : !appleHome?.mcp_connected ? (
                <button
                  type="button"
                  className="jg-btn jg-btn-primary jg-preset-card-cta"
                  disabled={presetBusy !== ""}
                  onClick={() => void runAppleHomeSetup("connect")}
                >
                  {presetBusy === "apple_home_connect"
                    ? "Connecting Apple Home…"
                    : "Enable & Connect Apple Home"}
                </button>
              ) : (
                <>
                  <button
                    type="button"
                    className="jg-btn"
                    disabled={presetBusy !== ""}
                    onClick={() => void runAppleHomeSetup("connect")}
                  >
                    {presetBusy === "apple_home_connect" ? "Reconnecting…" : "Reconnect"}
                  </button>
                  <button
                    type="button"
                    className="jg-btn"
                    disabled={presetBusy !== ""}
                    onClick={() => void runAppleHomeSetup("disable")}
                  >
                    {presetBusy === "apple_home_disable" ? "Disabling…" : "Disable Addon"}
                  </button>
                </>
              )}
            </div>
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
          onSubmit={(e) => {
            e.preventDefault();
            const name = mcpNewName.trim();
            if (presetBusy || !name || !mcpNewUrl.trim()) return;
            void updateMcp("servers", {
              method: "POST",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify({
                name,
                transport: "streamable_http",
                url: mcpNewUrl.trim(),
                connect: true,
              }),
            }, "Saved MCP server.", { name, present: true, after: () => {
                setMcpNewName("");
                setMcpNewUrl("");
              },
            });
          }}
        >
          <input
            className="jg-input"
            placeholder="Name (e.g. aether_studio)"
            value={mcpNewName}
            disabled={presetBusy !== ""}
            onChange={(e) => setMcpNewName(e.target.value)}
          />
          <input
            className="jg-input"
            placeholder="HTTP MCP URL"
            value={mcpNewUrl}
            disabled={presetBusy !== ""}
            onChange={(e) => setMcpNewUrl(e.target.value)}
          />
          <button type="submit" className="jg-btn jg-btn-primary" disabled={presetBusy !== ""}>+ Connect</button>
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
                    aria-label={`Remove ${m.name}`}
                    disabled={presetBusy !== ""}
                    onClick={() => void updateMcp(`servers/${encodeURIComponent(m.name)}`, { method: "DELETE" },
                      `Removed MCP server "${m.name}".`, { name: m.name, present: false })}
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
