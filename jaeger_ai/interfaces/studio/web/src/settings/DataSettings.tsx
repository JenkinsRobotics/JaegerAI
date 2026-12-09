import { InstanceBackups } from "./InstanceBackups";
import { useEffect, useState } from "react";
import { api } from "../api";
import { SettingsPage } from "../SettingsPage";
type Storage = {
  root: string;
  folders: { name: string; path: string; bytes: number; files: number }[];
};
export function DataSettings() {
  const [data, setData] = useState<Storage>(),
    [error, setError] = useState(""),
    [notice, setNotice] = useState(""),
    [text, setText] = useState(""),
    [busy, setBusy] = useState(false);
  useEffect(() => {
    api<Storage>("/api/settings/storage").then(setData, (e) =>
      setError(String(e)),
    );
  }, []);
  async function download(kind: "settings" | "export") {
    setError("");
    setNotice("");
    try {
      const value = await api(
        kind === "settings" ? "/api/settings" : "/api/settings/export",
      );
      const url = URL.createObjectURL(
        new Blob([JSON.stringify(value, null, 2)], {
          type: "application/json",
        }),
      );
      const a = document.createElement("a");
      a.href = url;
      a.download = `jaeger-agent-${kind}.json`;
      a.click();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
    } catch (e) {
      setError(String(e));
    }
  }
  async function restore() {
    setBusy(true);
    setError("");
    setNotice("");
    try {
      const data = JSON.parse(text);
      if (!data || typeof data !== "object" || !data.agent)
        throw new Error("Choose an exported Jaeger AI settings object.");
      await api("/api/settings", data);
      setText("");
      setNotice("Settings imported. The agent is restarting.");
    } catch (e) {
      setError(String(e));
    } finally {
      setBusy(false);
    }
  }
  return (
    <SettingsPage
      title="Data & storage"
      hint="Instance files, conversation history and portable settings."
    >
      {error && <p role="alert">{error}</p>}
      {notice && <p role="status">{notice}</p>}
      <section className="settings-section">
        <h2>History and memory</h2>
        <p>
          Chats, goals, facts and workspace files stay on this device. Model
          requests and enabled integrations may send task data to the selected
          providers.
        </p>
        <div className="settings-buttons">
          <a href="#runtime-settings">History recording & context</a>
          <a href="#memory">Manage saved facts</a>
          <a href="#config-chat">Manage conversations</a>
        </div>
        <p>
          Deleting a chat removes its turns and activity. Task receipts and
          workspace files remain. There is no automatic retention deletion.
        </p>
      </section>
      <InstanceBackups />
      <section className="settings-section">
        <h2>Export</h2>
        <p>
          Settings exports omit credential values. Data exports include
          conversations, goals and saved facts; copy workspace files separately.
        </p>
        <div className="settings-buttons">
          <button onClick={() => void download("settings")}>
            Export settings
          </button>
          <button onClick={() => void download("export")}>
            Export conversation data
          </button>
        </div>
      </section>
      <section className="settings-section">
        <h2>Import settings</h2>
        <p>
          Paste a settings export to review and apply it. This replaces
          configuration and restarts the runtime; conversation files remain.
        </p>
        <textarea
          className="settings-json"
          aria-label="Settings JSON"
          value={text}
          onChange={(e) => setText(e.target.value)}
          spellCheck={false}
        />
        <div className="settings-buttons">
          <button
            disabled={!text.trim() || busy}
            onClick={() => {
              if (
                confirm("Apply this settings export and restart the runtime?")
              )
                void restore();
            }}
          >
            Import & apply
          </button>
        </div>
      </section>
      <section className="settings-section">
        <h2>Device storage</h2>
        <p style={{ overflowWrap: "anywhere" }}>{data?.root || "Loading…"}</p>
        {data?.folders.map((f) => (
          <div className="setting-row" key={f.name}>
            <div>
              <b>{f.name}</b>
              <p>{f.files} files</p>
            </div>
            <span>{(f.bytes / 1048576).toFixed(2)} MB</span>
          </div>
        ))}
      </section>
    </SettingsPage>
  );
}
