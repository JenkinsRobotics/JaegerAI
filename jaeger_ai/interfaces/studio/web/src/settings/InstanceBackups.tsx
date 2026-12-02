import { useEffect, useState } from "react";
import { api } from "../api";
import { Toggle } from "../operator-pages/controls";

type Entry = { id: string; bytes: number; created: number };
type Inventory = { backups: Entry[]; pending: { id: string } | null };
type Manifest = {
  created: number;
  credentials: boolean;
  external: string;
  files: Record<string, { bytes: number }>;
};

export function InstanceBackups() {
  const [inventory, setInventory] = useState<Inventory>({
    backups: [],
    pending: null,
  });
  const [selected, setSelected] = useState(""),
    [manifest, setManifest] = useState<Manifest>();
  const [busy, setBusy] = useState(false),
    [message, setMessage] = useState(""),
    [error, setError] = useState("");
  const [credentials, setCredentials] = useState(false);
  const refresh = () => api<Inventory>("/api/backups").then(setInventory);
  useEffect(() => {
    void refresh().catch((e) => setError(String(e)));
  }, []);
  async function run(fn: () => Promise<void>) {
    setBusy(true);
    setError("");
    try {
      await fn();
      await refresh();
    } catch (e) {
      setError(String(e));
    } finally {
      setBusy(false);
    }
  }
  async function review(id: string) {
    setSelected(id);
    setManifest(undefined);
    const value = await api<Manifest>("/api/backups/inspect", { id });
    setManifest(value);
  }
  async function upload(file: File) {
    if (file.size > 1024 ** 3)
      throw new Error("Choose an archive smaller than 1 GB.");
    let id = "";
    for (let offset = 0; offset < file.size; offset += 65536) {
      const bytes = new Uint8Array(
        await file.slice(offset, offset + 65536).arrayBuffer(),
      );
      let binary = "";
      for (const byte of bytes) binary += String.fromCharCode(byte);
      const reply = await api<{ id: string }>("/api/backups/upload", {
        id,
        offset,
        data: btoa(binary),
        finish: offset + bytes.length === file.size,
      });
      id = reply.id;
      setMessage(
        `Uploading backup · ${Math.round(((offset + bytes.length) / file.size) * 100)}%`,
      );
    }
    await review(id);
    setMessage("Backup uploaded and validated. Review it before restoring.");
  }
  return (
    <section className="settings-section">
      <h2>Instance backups</h2>
      <p>
        Back up settings, conversations, memory, tasks, skills and workspace
        files together. Model installations, caches and external avatar
        libraries are not included. Archives contain private conversation data.
      </p>
      <Toggle label="Include credentials (archive is not encrypted)"
        checked={credentials} onChange={setCredentials} disabled={busy} />
      <div className="settings-buttons">
        <button
          disabled={busy}
          onClick={() =>
            void run(async () => {
              const r = await api<{ id: string }>("/api/backups/create", {
                credentials,
              });
              await review(r.id);
              setMessage("Instance backup created.");
            })
          }
        >
          Create instance backup
        </button>
        <label>
          Import backup{" "}
          <input
            type="file"
            accept=".zip,application/zip"
            disabled={busy}
            onChange={(e) => {
              const f = e.target.files?.[0];
              e.target.value = "";
              if (f) void run(() => upload(f));
            }}
          />
        </label>
      </div>
      {error && <p role="alert">{error}</p>}
      {message && <p role="status">{message}</p>}
      {inventory.pending && (
        <div className="setting-row">
          <p>
            Restore scheduled for the next app launch. Quit and reopen Jaeger
            Agent to apply it. The previous instance will be kept in a recovery
            folder; automatic work will be paused.
          </p>
          <button
            disabled={busy}
            onClick={() =>
              void run(async () => {
                await api("/api/backups/cancel-restore", {});
                setMessage("Scheduled restore cancelled.");
              })
            }
          >
            Cancel restore
          </button>
        </div>
      )}
      {inventory.backups.map((entry) => (
        <div className="setting-row" key={entry.id}>
          <div>
            <b>{new Date(entry.created * 1000).toLocaleString()}</b>
            <p>
              {(entry.bytes / 1048576).toFixed(2)} MB · {entry.id.slice(0, 8)}
            </p>
          </div>
          <div className="settings-buttons">
            <button
              disabled={busy}
              onClick={() => void run(() => review(entry.id))}
            >
              Review backup
            </button>
            <a
              href={`/api/backups/download?id=${entry.id}`}
              download={`jaeger-instance-${entry.id}.zip`}
            >
              Download
            </a>
          </div>
        </div>
      ))}
      {manifest && (
        <div className="setting-row">
          <div>
            <b>Selected backup · {Object.keys(manifest.files).length} files</b>
            <p>
              Created {new Date(manifest.created * 1000).toLocaleString()}.{" "}
              {manifest.credentials
                ? "Contains credentials."
                : "Existing credentials will be retained."}
            </p>
            <p>{manifest.external}</p>
          </div>
          <button
            disabled={busy || !!inventory.pending}
            onClick={() => {
              if (
                confirm(
                  "Restore this instance on the next launch? The current instance will be preserved in a recovery folder. Automatic work will be paused.",
                )
              )
                void run(async () => {
                  await api("/api/backups/restore", { id: selected });
                  setMessage(
                    "Restore scheduled. Quit and reopen the app to apply it.",
                  );
                });
            }}
          >
            Restore on next launch
          </button>
        </div>
      )}
    </section>
  );
}
