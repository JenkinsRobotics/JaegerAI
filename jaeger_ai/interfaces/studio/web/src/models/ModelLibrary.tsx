import { useState } from "react";
import { api } from "../api";
import { Card } from "../operator-pages/controls";
import {
  usePageQuery,
  type PageProps,
} from "../operator-pages/usePageControls";

type Catalog = {
  models: { id: string; path: string; health: string; size_bytes: number }[];
  registered: {
    name: string;
    label: string;
    repo: string;
    size_gb: number;
    downloaded: boolean;
  }[];
  extra_gguf_dirs: string[];
  cache_dir: string;
  scan_truncated: boolean;
  download: {
    name: string;
    status: string;
    received: number;
    total: number;
    error?: string;
  } | null;
};

export function ModelLibrary({
  act,
  setError,
}: Pick<PageProps, "act" | "setError">) {
  const [catalog, setCatalog] = useState<Catalog | null>(null);
  const [folder, setFolder] = useState("");
  usePageQuery("/api/models/catalog", setCatalog, setError, 2000);
  const refresh = async () =>
    setCatalog(await api<Catalog>("/api/models/catalog"));
  const busy = catalog?.download?.status === "downloading";
  return (
    <>
      <Card title="Download local models">
        <p>
          Downloads use disk space and your internet connection. Your active
          model changes only when you select and save it.
        </p>
        {catalog?.registered.map((model) => (
          <div className="list-row" key={model.name}>
            <div>
              <strong>{model.label}</strong>
              <small>
                {model.repo} · about {model.size_gb} GB
              </small>
            </div>
            <button
              disabled={busy || model.downloaded}
              onClick={() =>
                act(async () => {
                  await api("/api/models/download", { name: model.name });
                  await refresh();
                })
              }
            >
              {model.downloaded ? "Installed" : "Download"}
            </button>
          </div>
        ))}
        {catalog?.download && (
          <div role="status" className="list-row">
            <div>
              {catalog.download.name} · {catalog.download.status}
              <small>
                {catalog.download.error ||
                  `${(catalog.download.received / 1024 ** 2).toFixed(0)} MB received`}
              </small>
              {busy && (
                <progress
                  aria-label="Model download"
                  value={
                    catalog.download.total
                      ? catalog.download.received
                      : undefined
                  }
                  max={catalog.download.total || 1}
                />
              )}
            </div>
            {busy && (
              <button
                onClick={() =>
                  act(async () => {
                    await api("/api/models/download/cancel", {});
                    await refresh();
                  })
                }
              >
                Cancel download
              </button>
            )}
          </div>
        )}
        <small>Cache: {catalog?.cache_dir || "Loading…"}</small>
      </Card>
      <Card title="Model folders">
        <p>
          Add a folder containing GGUF models. It is shared with the chat model
          tools.
        </p>
        <form
          className="inline"
          onSubmit={(e) => {
            e.preventDefault();
            act(async () => {
              await api("/api/models/location", {
                action: "add",
                path: folder,
              });
              setFolder("");
              await refresh();
            });
          }}
        >
          <input
            aria-label="Model folder"
            placeholder="/path/to/models"
            value={folder}
            onChange={(e) => setFolder(e.target.value)}
          />
          <button disabled={!folder.trim()}>Add folder</button>
        </form>
        {catalog?.extra_gguf_dirs.map((path) => (
          <div className="list-row" key={path}>
            <code>{path}</code>
            <button
              onClick={() =>
                act(async () => {
                  await api("/api/models/location", { action: "remove", path });
                  await refresh();
                })
              }
            >
              Remove folder
            </button>
          </div>
        ))}
        {catalog?.scan_truncated && (
          <p role="status">
            Discovery reached its limit. Register a more specific model folder.
          </p>
        )}
        {catalog?.models.some((m) => m.health !== "header_ok") && (
          <>
            <h3>Files needing attention</h3>
            {catalog.models
              .filter((m) => m.health !== "header_ok")
              .map((m) => (
                <p key={m.path}>
                  {m.path} · {m.health.replaceAll("_", " ")}
                </p>
              ))}
          </>
        )}
        <small>
          Header checks detect invalid formats or truncated headers; they do not
          verify all model tensors.
        </small>
      </Card>
    </>
  );
}
