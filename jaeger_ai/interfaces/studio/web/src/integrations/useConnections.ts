import { useEffect, useState } from "react";
import { api } from "../api";
import type { CatalogTool, Connection, Settings } from "../types";
import type { Preset } from "./catalog";
import {
  usePageQuery,
  type PageProps,
} from "../operator-pages/usePageControls";
export function useConnections({
  settings,
  setSettings,
  act,
  setError,
}: PageProps) {
  const [presets, setPresets] = useState<Preset[]>([]),
    [health, setHealth] = useState<Connection[]>([]),
    [original, setOriginal] = useState(settings.integrations),
    [draft, setDraft] = useState(settings.integrations),
    [catalogs, setCatalogs] = useState<Record<string, CatalogTool[]>>({}),
    [busy, setBusy] = useState(false);
  usePageQuery("/api/integrations/presets", setPresets, setError);
  usePageQuery("/api/integrations", setHealth, setError);
  useEffect(() => {
    if (JSON.stringify(draft) === JSON.stringify(original)) {
      setDraft(settings.integrations);
      setOriginal(settings.integrations);
    }
  }, [settings.integrations]); // preserve an unsaved edit across polling
  useEffect(() => {
    let active = true;
    const timer = window.setInterval(() => {
      void api<Connection[]>("/api/integrations")
        .then((rows) => {
          if (active) setHealth(rows);
        })
        .catch(() => {
          if (active)
            setHealth((rows) =>
              rows.map((c) => ({
                ...c,
                connected: false,
                error: "Connection status unavailable",
                listener: c.listener
                  ? {
                      ...c.listener,
                      state: "Connection lost",
                      error: "Could not refresh listener status",
                    }
                  : undefined,
              })),
            );
        });
    }, 4000);
    return () => {
      active = false;
      window.clearInterval(timer);
    };
  }, []);
  const dirty = JSON.stringify(draft) !== JSON.stringify(original);
  const run = (fn: () => Promise<void>, message: string) =>
    act(async () => {
      setBusy(true);
      try {
        await fn();
      } finally {
        setBusy(false);
      }
    }, message);
  const save = () =>
    run(async () => {
      const r = await api<{ settings: Settings }>("/api/integrations/save", {
        connections: draft,
        expected: original,
      });
      setSettings(r.settings);
      setDraft(r.settings.integrations);
      setOriginal(r.settings.integrations);
      setHealth(await api("/api/integrations"));
    }, "Connections saved. The current model and conversation are unchanged.");
  const add = (p: Preset) => {
    let name = p.id,
      n = 2;
    while (draft.some((c) => c.name === name)) name = p.id + "_" + n++;
    setDraft([
      ...draft,
      {
        name,
        preset: p.id,
        transport: p.transport,
        url: p.url || "",
        command: p.command || "",
        args: p.args || [],
        token_env: p.token_env || "",
        enabled: false,
        allowed_tools: [],
        allowed_channels: [],
        allowed_users: [],
        receive_messages: false,
        remote_tools: false,
        allowed_targets: p.allowed_targets || [],
        allowed_services: [],
        timeout_s: 20,
      },
    ]);
    return draft.length;
  };
  const reload = () =>
    run(async () => {
      const s = await api<Settings>("/api/settings");
      setSettings(s);
      setOriginal(s.integrations);
      setDraft(s.integrations);
    }, "Connections reloaded.");
  const test = (c: Connection) =>
    run(async () => {
      const result = await api<{
        ok: boolean;
        tools: CatalogTool[];
        error?: string;
      }>("/api/integrations/test", { name: c.name });
      setHealth(await api("/api/integrations"));
      if (!result.ok) throw new Error(result.error || "Connection failed");
      setCatalogs((cs) => ({ ...cs, [c.name]: result.tools }));
    }, "Connection tested. Select tool grants and save to enable them.");
  return {
    presets,
    health,
    original,
    draft,
    setDraft,
    catalogs,
    busy,
    dirty,
    save,
    add,
    reload,
    test,
  };
}
