import { useEffect, useState } from "react";
import type { CatalogTool, Connection } from "../types";
import { CommaList } from "./CommaList";
import { MessagingSettings } from "./MessagingSettings";
import { SetupGuide } from "./SetupGuide";
import { transportName } from "./catalog";
import { api } from "../api";
import { Badge, Card, Field, Toggle } from "../operator-pages/controls";
type Props = {
  connection: Connection;
  health?: Connection;
  tools: CatalogTool[];
  dirty: boolean;
  busy: boolean;
  change: (patch: Partial<Connection>) => void;
  remove: () => void;
  test: () => void;
  error: (text: string) => void;
};
export function ConnectionCard({
  connection: c,
  health,
  tools,
  dirty,
  busy,
  change,
  remove,
  test,
  error,
}: Props) {
  const [secret, setSecret] = useState(""),
    [notice, setNotice] = useState("");
  useEffect(() => {
    setSecret("");
    setNotice("");
  }, [c.name, c.token_env]);
  const transport = c.transport || "streamable_http",
    native = !["streamable_http", "stdio"].includes(transport);
  async function credential() {
    try {
      await api("/api/credentials", { name: c.token_env, value: secret });
      setSecret("");
      setNotice("Credential stored. Test the connection to verify it.");
    } catch (e) {
      error(String(e));
    }
  }
  return (
    <Card title={c.name}>
      <div className="connection-fields">
        <div className="list-row">
          <Badge tone={!dirty && health?.connected ? "ok" : ""}>
            {dirty
              ? "Unsaved changes"
              : health?.connected
                ? "Connection tested"
                : "Not tested / offline"}
          </Badge>
          <button disabled={busy || dirty} onClick={test}>
            {transport === "stdio" ? "Start & test command" : "Test & discover"}
          </button>
          <button disabled={busy} onClick={remove}>
            Remove
          </button>
        </div>
        <Field label="Connection name">
          <input
            value={c.name}
            onChange={(e) => change({ name: e.target.value })}
          />
        </Field>
        <Field label="Transport">
          <select
            value={transport}
            onChange={(e) =>
              change({
                transport: e.target.value as Connection["transport"],
                url: "",
                command: "",
                args: [],
                token_env: "",
                allowed_tools: [],
                allowed_channels: [],
                allowed_users: [],
                allowed_targets: [],
                allowed_services: [],
                receive_messages: false,
                remote_tools: false,
                remote_approvals: false,
                progress_notifications: false,
              })
            }
          >
            <option value="streamable_http">Streamable HTTP MCP</option>
            <option value="stdio">Local stdio MCP</option>
            {native && (
              <option value={transport}>{transportName(transport)}</option>
            )}
          </select>
        </Field>
        {["streamable_http", "homeassistant"].includes(transport) && (
          <Field
            label={
              transport === "homeassistant"
                ? "Home Assistant URL"
                : "MCP endpoint"
            }
          >
            <input
              placeholder="http://127.0.0.1:8780/mcp"
              value={c.url}
              onChange={(e) => change({ url: e.target.value })}
            />
          </Field>
        )}
        {transport === "stdio" && (
          <>
            <Field label="Executable">
              <input
                value={c.command || ""}
                onChange={(e) => change({ command: e.target.value })}
              />
            </Field>
            <Field label="Arguments (one per line)">
              <textarea
                value={(c.args || []).join("\n")}
                onChange={(e) =>
                  change({
                    args: e.target.value ? e.target.value.split("\n") : [],
                  })
                }
              />
            </Field>
            <p className="muted">
              Testing starts this command locally. Use a command you trust; no
              shell expansion is performed.
            </p>
          </>
        )}
        <SetupGuide transport={transport} />
        <Field label="Credential environment variable">
          <input
            placeholder="Optional for MCP"
            value={c.token_env}
            onChange={(e) => change({ token_env: e.target.value })}
          />
        </Field>
        {c.token_env && (
          <div className="connection-secret">
            {!dirty && health && (
              <p className="muted">
                {health.credential_configured
                  ? "Credential available"
                  : "Credential not configured"}
              </p>
            )}
            <Field label="Replace credential">
              <input
                type="password"
                autoComplete="new-password"
                value={secret}
                onChange={(e) => setSecret(e.target.value)}
                placeholder="Stored privately; never shown again"
              />
            </Field>
            <button
              disabled={!secret || busy}
              onClick={() => void credential()}
            >
              Store credential
            </button>
            {notice && <p role="status">{notice}</p>}
          </div>
        )}
        {["discord", "telegram", "slack"].includes(transport) && (
          <CommaList
            label={
              transport === "telegram"
                ? "Allowed chat IDs (comma-separated)"
                : "Allowed channel IDs (comma-separated)"
            }
            values={c.allowed_channels || []}
            change={(allowed_channels) => change({ allowed_channels })}
          />
        )}
        {["telegram", "discord"].includes(transport) && (
          <MessagingSettings
            connection={c}
            health={health}
            change={change}
            dirty={dirty}
          />
        )}
        {["homeassistant", "fal"].includes(transport) && (
          <CommaList
            label={
              transport === "fal"
                ? "Allowed model endpoints (comma-separated)"
                : "Allowed entity IDs (comma-separated)"
            }
            values={c.allowed_targets || []}
            change={(allowed_targets) => change({ allowed_targets })}
          />
        )}
        {transport === "homeassistant" && (
          <CommaList
            label="Allowed services (domain.service, comma-separated)"
            values={c.allowed_services || []}
            change={(allowed_services) => change({ allowed_services })}
          />
        )}
        {transport === "fal" && (
          <p className="muted">
            Submitting a generation uses your fal account balance. Connection
            tests only request pricing. Results include media URLs; generated
            media is not downloaded automatically.
          </p>
        )}
        <Toggle
          label="Enable this connection"
          checked={c.enabled}
          onChange={(enabled) => change({ enabled })}
        />
        <CommaList
          label="Granted tool names (comma-separated)"
          values={c.allowed_tools}
          change={(allowed_tools) => change({ allowed_tools })}
        />
        <Field label="Request timeout (seconds)">
          <input
            type="number"
            min={1}
            max={120}
            value={c.timeout_s}
            onChange={(e) => change({ timeout_s: Number(e.target.value) })}
          />
        </Field>
        {tools.map((t) => (
          <div key={t.name} className="list-row">
            <div>
              <strong>{t.name}</strong>
              <span>{t.description}</span>
            </div>
            <Toggle
              label={`Grant ${t.name}`}
              checked={c.allowed_tools.includes(t.name)}
              onChange={(yes) =>
                change({
                  allowed_tools: yes
                    ? [...new Set([...c.allowed_tools, t.name])]
                    : c.allowed_tools.filter((n) => n !== t.name),
                })
              }
            />
          </div>
        ))}
        {!dirty && health?.error && (
          <p role="alert" className="error">
            {health.error}
          </p>
        )}
      </div>
    </Card>
  );
}
