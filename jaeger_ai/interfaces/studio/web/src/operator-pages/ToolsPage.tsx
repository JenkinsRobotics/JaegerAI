/** Searchable tool inventory. Admission remains with the existing agent settings. */
import { useCallback, useEffect, useState } from "react";
import type { Tool } from "../types";
import { Toggle } from "./controls";
import {
  usePageControls,
  usePageQuery,
  type PageProps,
} from "./usePageControls";
import { ToolRow } from "../tools/ToolRow";
import {
  accessLabel,
  category,
  toolState,
  type AccessFilter,
} from "../tools/catalog";

export function ToolsPage(props: PageProps) {
  const { settings, setError } = props;
  const { agent, saveButton } = usePageControls(props);
  const [tools, setTools] = useState<Tool[] | null>(null);
  const [loadError, setLoadError] = useState("");
  const [query, setQuery] = useState("");
  const [access, setAccess] = useState<AccessFilter>("all");
  const [status, setStatus] = useState("all");
  const reportError = useCallback<typeof setError>(
    (error) => {
      setLoadError(error);
      setError(error);
    },
    [setError],
  );
  usePageQuery("/api/tools", setTools, reportError, 30000);
  useEffect(() => {
    if (tools) setLoadError("");
  }, [tools]);
  const term = query.trim().toLowerCase();
  const visible = (tools || []).filter(
    (t) =>
      `${t.name} ${t.description} ${t.category} ${category(t)} ${accessLabel(t)} ${t.permission}`
        .toLowerCase()
        .includes(term) &&
      (access === "all" ||
        (access === "unclassified"
          ? !["read", "write", "external", "hardware"].includes(t.side_effect)
          : t.side_effect === access)) &&
      (status === "all" || toolState(t, settings.agent) === status),
  );
  // The API orders the catalogue by its canonical tool bundles, then name.
  const groups = new Map<string, Tool[]>();
  for (const tool of visible) {
    const label = category(tool);
    groups.set(label, [...(groups.get(label) || []), tool]);
  }
  return (
    <div className="tools-page">
      <header className="tools-heading">
        <div aria-hidden="true">
          <p className="tools-title">Tools</p>
          <p>Browse the agent’s tools and choose which it can use.</p>
        </div>
        {saveButton}
      </header>
      <section className="tools-policy" aria-label="Tool access controls">
        <Toggle
          label="Agentic tools enabled"
          checked={settings.agent.tools_enabled}
          onChange={(tools_enabled) => agent({ tools_enabled })}
        />
        <Toggle
          label="Read-only tool admission"
          checked={Boolean(settings.agent.read_only_tools)}
          onChange={(read_only_tools) => agent({ read_only_tools })}
        />
      </section>
      <div className="tools-filters">
        <label>
          Search tools
          <input
            type="search"
            placeholder="Name, description or category"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
          />
        </label>
        <label>
          Access
          <select
            value={access}
            onChange={(e) => setAccess(e.target.value as AccessFilter)}
          >
            <option value="all">All access levels</option>
            <option value="read">Read only</option>
            <option value="write">Local changes</option>
            <option value="external">External actions</option>
            <option value="hardware">Hardware actions</option>
            <option value="unclassified">Unspecified access</option>
          </select>
        </label>
        <label>
          State
          <select value={status} onChange={(e) => setStatus(e.target.value)}>
            <option value="all">All states</option>
            <option value="Enabled">Enabled</option>
            <option value="Disabled">Disabled</option>
            <option value="Unavailable">Unavailable</option>
          </select>
        </label>
      </div>
      <section aria-labelledby="tools-registry-heading">
        <h2 id="tools-registry-heading">
          Registered tools{" "}
          <span className="tools-count" role="status">
            {visible.length} of {tools?.length || 0}
          </span>
        </h2>
        {!tools && !loadError && <p className="tools-empty">Loading tools…</p>}
        {loadError && (
          <p className="tools-empty">
            The tool registry could not refresh.{" "}
            {tools
              ? "Showing the last loaded tools."
              : "Please try again shortly."}
          </p>
        )}
        {tools && !visible.length && (
          <div className="tools-empty">
            <p>
              {tools.length
                ? "No tools match these filters."
                : "No tools are registered yet."}
            </p>
            {(term || access !== "all" || status !== "all") && (
              <button
                onClick={() => {
                  setQuery("");
                  setAccess("all");
                  setStatus("all");
                }}
              >
                Clear filters
              </button>
            )}
          </div>
        )}
        {[...groups].map(([label, entries]) => (
          <section className="tools-group" key={label} aria-label={label}>
            <h3>
              {label}
              <span className="tools-count">{entries.length}</span>
            </h3>
            <ul className="tools-list">
              {entries.map((t) => (
                <ToolRow
                  key={t.name}
                  tool={t}
                  settings={settings.agent}
                  change={(enabled) =>
                    agent({
                      disabled_tools: enabled
                        ? settings.agent.disabled_tools.filter(
                            (n) => n !== t.name,
                          )
                        : [
                            ...new Set([
                              ...settings.agent.disabled_tools,
                              t.name,
                            ]),
                          ],
                    })
                  }
                />
              ))}
            </ul>
          </section>
        ))}
      </section>
    </div>
  );
}
