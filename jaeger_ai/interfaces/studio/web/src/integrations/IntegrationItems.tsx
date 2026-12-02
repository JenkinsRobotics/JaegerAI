import { Icon } from "../app-shell/AppShell";
import { transportName, type IntegrationRow } from "./catalog";
export function IntegrationItems({
  rows,
  view,
  selected,
  choose,
  add,
  busy,
  canAdd,
}: {
  rows: IntegrationRow[];
  view: "list" | "grid";
  selected: string;
  choose: (id: string) => void;
  add: (row: IntegrationRow) => void;
  busy: boolean;
  canAdd: boolean;
}) {
  const action = (r: IntegrationRow) => (
    <button
      className="ghost"
      disabled={busy || (!!r.preset && !canAdd)}
      aria-label={r.preset ? `Add ${r.title}` : `Configure ${r.title}`}
      onClick={(e) => {
        e.stopPropagation();
        r.preset ? add(r) : choose(r.id);
      }}
    >
      {r.preset ? "Add" : "Configure"}
    </button>
  );
  if (view === "grid")
    return (
      <div className="pack-gallery integration-grid">
        {rows.map((r) => (
          <article
            className="pack-card"
            key={r.id}
            data-selected={selected === r.id}
          >
            <button
              className="integration-card-select"
              aria-pressed={selected === r.id}
              onClick={() => choose(r.id)}
            >
              <Icon name="plug" />
              <strong>{r.title}</strong>
              <small>{transportName(r.transport)}</small>
            </button>
            <p>
              {r.status}
              {r.enabled !== undefined
                ? ` · ${r.enabled ? "Enabled" : "Disabled"}`
                : ""}
            </p>
            <p>{r.preset ? r.subtitle : `${r.grants} granted tools`}</p>
            {action(r)}
          </article>
        ))}
      </div>
    );
  return (
    <table className="pack-list integration-list" aria-label="Integrations">
      <thead>
        <tr>
          <th>Name</th>
          <th>Type</th>
          <th>Status</th>
          <th>Tools</th>
          <th>Actions</th>
        </tr>
      </thead>
      <tbody>
        {rows.map((r) => (
          <tr
            key={r.id}
            aria-selected={selected === r.id}
            onClick={() => choose(r.id)}
          >
            <td>
              <button className="pack-name" onClick={() => choose(r.id)}>
                <Icon name="plug" />
                <span>
                  <b>{r.title}</b>
                  <small title={r.subtitle}>
                    {r.preset ? "Available integration" : r.subtitle}
                  </small>
                </span>
              </button>
            </td>
            <td>{transportName(r.transport)}</td>
            <td>
              <span>{r.status}</span>
              {r.enabled !== undefined && (
                <small className="integration-enabled">
                  {r.enabled ? "Enabled" : "Disabled"}
                </small>
              )}
            </td>
            <td>{r.preset ? "—" : r.grants}</td>
            <td>{action(r)}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}
