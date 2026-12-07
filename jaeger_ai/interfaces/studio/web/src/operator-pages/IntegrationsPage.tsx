/** Integration browser: shared library views and a single configuration inspector. */
import { useEffect, useState } from "react";
import { Icon } from "../app-shell/AppShell";
import { ConnectionCard } from "../integrations/ConnectionCard";
import { GatewayMcpAddons } from "../integrations/GatewayMcpAddons";
import { IntegrationItems } from "../integrations/IntegrationItems";
import {
  rows,
  transportName,
  type IntegrationRow,
} from "../integrations/catalog";
import { useConnections } from "../integrations/useConnections";
import { BarMenu } from "../robot/pages/library/BarMenu";
import type { PageProps } from "./usePageControls";
import "../robot/pages/library/library.css";
import "../integrations/connections.css";

export function IntegrationsPage(props: PageProps) {
  const data = useConnections(props);
  const [query, setQuery] = useState(""),
    [filter, setFilter] = useState("all");
  const [view, setView] = useState<"list" | "grid">(() =>
    localStorage.getItem("integrations-view") === "grid" ? "grid" : "list",
  );
  const [selected, setSelected] = useState(
      () => localStorage.getItem("integrations-selected") || "",
    ),
    [details, setDetails] = useState(
      () => localStorage.getItem("integrations-details") === "1",
    );
  const all = rows(data.presets, data.draft, data.original, data.health);
  const visible = all.filter(
    (r) =>
      (filter === "all" ||
        (filter === "configured" ? !r.preset : !!r.preset)) &&
      `${r.title} ${r.subtitle} ${r.transport} ${r.status}`
        .toLowerCase()
        .includes(query.trim().toLowerCase()),
  );
  const picked = all.find((r) => r.id === selected),
    c = picked?.index != null ? data.draft[picked.index] : undefined;
  useEffect(() => {
    if (details && selected && !picked && all.some(row => row.index != null)) {
      const next = all.find(row => row.index != null)!.id;
      setSelected(next);
      localStorage.setItem("integrations-selected", next);
    }
  }, [details, selected, picked, data.draft]);
  const showDetails = (on: boolean) => {
    setDetails(on);
    localStorage.setItem("integrations-details", on ? "1" : "0");
  };
  const choose = (id: string) => {
    setSelected(id);
    localStorage.setItem("integrations-selected", id);
    showDetails(true);
  };
  const add = (row: IntegrationRow) => {
    if (row.preset) {
      const index = data.add(row.preset);
      choose(`connection:${index}`);
      setFilter("all");
      setQuery("");
    }
  };
  return (
    <div className="robot-ui connections-browser">
      <div className="library">
        <header className="connections-heading">
          <div>
            <h2>Integrations & MCP</h2>
            <p>Tools, channels and creative connections.</p>
          </div>
          <div className="page-actions">
            <button
              disabled={!data.dirty || data.busy}
              onClick={() => void data.save()}
            >
              Save connections
            </button>
            {data.dirty && (
              <button disabled={data.busy} onClick={() => void data.reload()}>
                Discard & reload
              </button>
            )}
          </div>
        </header>
        <GatewayMcpAddons />
        <div className="library-bar">
          <div className="chips" role="group" aria-label="Integration scope">
            {[
              ["all", "All"],
              ["configured", "Configured"],
              ["available", "Available"],
            ].map(([key, label]) => (
              <button
                key={key}
                aria-pressed={filter === key}
                onClick={() => setFilter(key)}
              >
                {label}
              </button>
            ))}
          </div>
          <input
            type="search"
            aria-label="Search integrations"
            placeholder="Search integrations"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
          />
          <div className="library-tools">
            <span className="library-count">
              {visible.length} of {all.length}
            </span>
            <BarMenu
              label="Integration view"
              icon={view === "list" ? "list" : "dashboard"}
              value={view}
              options={[
                { id: "list", label: "List view", icon: "list" },
                { id: "grid", label: "Card view", icon: "dashboard" },
              ]}
              onChoose={(v) => {
                setView(v);
                localStorage.setItem("integrations-view", v);
              }}
            />
            <button
              className="bar-button"
              aria-pressed={details}
              onClick={() => showDetails(!details)}
            >
              <Icon name="sidebar-right" />
              Details
            </button>
          </div>
        </div>
        <p className="integration-summary">
          {data.draft.length} configured ·{" "}
          {data.health.filter((h) => h.connected).length} tested successfully.
          Status reflects the last test or tool call. Save edits before testing.
        </p>
        <div className="library-body">
          <div className="library-main">
            <IntegrationItems
              rows={visible}
              view={view}
              selected={selected}
              choose={choose}
              add={add}
              busy={data.busy}
              canAdd={data.draft.length < 32}
            />
            {!visible.length && (
              <p className="library-none">No integrations match.</p>
            )}
          </div>
          {details && (
            <aside
              className="pack-details integration-details"
              aria-label="Integration details"
            >
              <button
                className="details-close bar-button"
                aria-label="Close integration details"
                onClick={() => showDetails(false)}
              >
                ×
              </button>
              {c && picked?.index != null ? (
                <fieldset className="connection-editor" disabled={data.busy}>
                  <ConnectionCard
                    key={picked.id}
                    connection={c}
                    health={data.health.find((h) => h.name === c.name)}
                    tools={data.catalogs[c.name] || []}
                    dirty={!!picked.dirty}
                    busy={data.busy}
                    error={props.setError}
                    change={(patch) =>
                      data.setDraft((ds) =>
                        ds.map((v, i) =>
                          i === picked.index ? { ...v, ...patch } : v,
                        ),
                      )
                    }
                    remove={() => {
                      data.setDraft((ds) =>
                        ds.filter((_, i) => i !== picked.index),
                      );
                      setSelected("");
                      localStorage.removeItem("integrations-selected");
                    }}
                    test={() => void data.test(c)}
                  />
                </fieldset>
              ) : picked?.preset ? (
                <>
                  <Icon name="plug" />
                  <h3>{picked.title}</h3>
                  <p>{picked.preset.description}</p>
                  <dl>
                    <dt>Transport</dt>
                    <dd>{transportName(picked.transport)}</dd>
                    <dt>Status</dt>
                    <dd>Available to configure</dd>
                  </dl>
                  <button
                    disabled={data.busy || data.draft.length >= 32}
                    onClick={() => add(picked)}
                  >
                    Add connection
                  </button>
                  <p>
                    New connections start disabled. Testing discovers tools;
                    grants are selected separately.
                  </p>
                </>
              ) : (
                <p className="pack-nothing">
                  <Icon name="plug" />
                  Select an integration to inspect or configure it.
                </p>
              )}
            </aside>
          )}
        </div>
      </div>
    </div>
  );
}
