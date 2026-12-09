import { useState } from "react";
import { api } from "../api";
import { Field, Toggle } from "../operator-pages/controls";

type Plan = {
  source: string;
  fingerprint: string;
  name: string;
  avatar: string;
  provider: string;
  credential_count: number;
  connections: string[];
  notes: string[];
  suggested_destination: string;
};
export function LegacyUpgrade() {
  const [source, setSource] = useState(""),
    [destination, setDestination] = useState("");
  const [plan, setPlan] = useState<Plan>(),
    [credentials, setCredentials] = useState(false);
  const [busy, setBusy] = useState(false),
    [error, setError] = useState("");
  const [result, setResult] = useState<{
    destination: string;
    conversations: number;
    launch_command: string;
  }>();
  async function review() {
    setBusy(true);
    setError("");
    setResult(undefined);
    setPlan(undefined);
    setCredentials(false);
    try {
      const next = await api<Plan>("/api/updates/legacy/preview", { source });
      setPlan(next);
      setDestination(next.suggested_destination);
    } catch (e) {
      setError(String(e));
    } finally {
      setBusy(false);
    }
  }
  async function prepare() {
    if (!plan) return;
    setBusy(true);
    setError("");
    try {
      setResult(
        await api("/api/updates/legacy/prepare", {
          source: plan.source,
          fingerprint: plan.fingerprint,
          destination,
          credentials,
        }),
      );
    } catch (e) {
      setError(String(e));
    } finally {
      setBusy(false);
    }
  }
  return (
    <section
      className="settings-section"
      aria-label="Upgrade a personal installation"
    >
      <h2>Upgrade a personal installation</h2>
      <p>
        Move an older Lilith / JROS instance into the new Agent app. This
        creates a separate copy of its data; the old installation stays
        available.
      </p>
      <Field label="Old installation or instance folder">
        <input
          value={source}
          disabled={busy}
          onChange={(e) => {
            setSource(e.target.value);
            setPlan(undefined);
            setResult(undefined);
          }}
          placeholder="/path/to/Lilith-AI"
        />
      </Field>
      <button disabled={busy || !source.trim()} onClick={() => void review()}>
        Review migration
      </button>
      {error && <p role="alert">{error}</p>}
      {plan && (
        <>
          <p>
            {plan.name} · {plan.avatar} · {plan.provider}
          </p>
          <p>
            {plan.credential_count} saved credentials ·{" "}
            {plan.connections.length} connection presets
          </p>
          <ul>
            {plan.notes.map((note) => (
              <li key={note}>{note}</li>
            ))}
          </ul>
          <Field label="New instance folder">
            <input
              value={destination}
              disabled={busy || !!result}
              onChange={(e) => setDestination(e.target.value)}
            />
          </Field>
          <Toggle
            label="Copy saved credentials into the new private instance"
            checked={credentials}
            disabled={busy || !!result}
            onChange={setCredentials}
          />
          <button
            disabled={busy || !!result || !destination.trim()}
            onClick={() => void prepare()}
          >
            {busy ? "Preparing…" : "Create migrated instance"}
          </button>
        </>
      )}
      {result && (
        <div role="status">
          <p>
            Prepared {result.destination} with {result.conversations} imported
            conversations.
          </p>
          <p>
            Launch the new Jaeger Agent app with this state folder. Review
            Models, Avatar and Plugins &amp; integrations, then stop the old bot
            listeners before enabling messaging here.
          </p>
          <p>
            The running app has not switched instances. This prepares your data;
            it does not install a release or replace the old application.
          </p>
          <Field label="Launch command (uses port 8796)">
            <textarea readOnly value={result.launch_command} />
          </Field>
        </div>
      )}
    </section>
  );
}
