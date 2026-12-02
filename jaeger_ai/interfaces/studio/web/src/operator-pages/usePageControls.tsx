import { useEffect, useState, type Dispatch, type SetStateAction } from 'react';
import { api } from '../api';
import type { AgentSettings, Settings, State } from '../types';
export type PageProps = { settings: Settings; setSettings: Dispatch<SetStateAction<Settings | null>>; state: State; act: (fn: () => Promise<unknown>, message?: string) => Promise<void>; refresh: () => Promise<void>; setError: Dispatch<SetStateAction<string>> };
export function usePageControls({ settings, setSettings, state, act, refresh }: PageProps) {
  const [saving, setSaving] = useState(false);
  const [filter, setFilter] = useState("");
  const agent = (patch: Partial<AgentSettings>) =>
    setSettings((s) => (s ? { ...s, agent: { ...s.agent, ...patch } } : s));
  const voice = (patch: Partial<Settings["voice"]>) =>
    setSettings((s) => (s ? { ...s, voice: { ...s.voice, ...patch } } : s));
  const save = () =>
    act(async () => {
      setSaving(true);
      try {
        await api("/api/settings", settings);
        await refresh();
      } finally {
        setSaving(false);
      }
    }, "Settings saved. The agent is starting with this configuration.");
  const saveButton = (
    <button
      className="primary"
      disabled={
        !settings || saving || state.queued > 0 || state.status === "starting"
      }
      onClick={save}
    >
      {saving ? "Applying…" : "Save & apply"}
    </button>
  );
  const search = (
    <input
      className="search"
      aria-label="Filter items"
      type="search"
      placeholder="Search…"
      value={filter}
      onChange={(e) => setFilter(e.target.value)}
    />
  );
  const matches = (value: string) =>
    value.toLowerCase().includes(filter.toLowerCase());
  return { agent, voice, saveButton, search, matches };
}
/** Discard late reads when a page changes or a newer poll finishes first. */
export function usePageQuery<T>(url: string, set: Dispatch<SetStateAction<T>>, setError: Dispatch<SetStateAction<string>>, period = 30000) {
  useEffect(() => {
    let live = true;
    let sequence = 0;
    const load = async () => {
      const request = ++sequence;
      try {
        const result = await api<T>(url);
        if (live && request === sequence) set(result);
      } catch (error) {
        if (live && request === sequence) setError(String(error));
      }
    };
    void load();
    const timer = setInterval(load, period);
    return () => { live = false; clearInterval(timer); };
  }, [url, period, set, setError]);
}

/** Keep non-secret form drafts when navigating away and back in this window. */
export function useDraft(key: string) {
  const [value, setValue] = useState(() => {
    try { return sessionStorage.getItem(key) || ''; }
    catch { return ''; }
  });
  useEffect(() => {
    try { sessionStorage.setItem(key, value); }
    catch { /* Storage can be unavailable in an embedded browser. */ }
  }, [key, value]);
  return [value, setValue] as const;
}
