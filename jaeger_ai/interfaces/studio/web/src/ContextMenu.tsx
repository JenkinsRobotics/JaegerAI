/** The context menu at the foot of the rail: how full the model's context window is, its protection, and the helpers at work. */
import { useEffect, useState } from "react";
import { type Settings, type State } from "./App";
import { api } from "./api";
import { Row } from "./app-shell/AppShell";

type Task = { kind?: string; parent: string; id: string; task: string; status: string };

/** Part of the window the last prompt filled, 0 to 1. The server reports the last turn's tokens, not a running total. */
export const contextUsed = (state: State, settings: Settings | null) =>
  settings?.agent.ctx ? Math.min(1, (state.usage?.prompt_tokens ?? 0) / settings.agent.ctx) : 0;

/** The rail's icon: a ring that fills as the window does. */
export function ContextRing({ used }: { used: number }) {
  const r = 7, round = 2 * Math.PI * r;
  return <svg viewBox="0 0 20 20" width="20" height="20" fill="none" strokeWidth="2.5" aria-hidden="true">
    <circle cx="10" cy="10" r={r} stroke="currentColor" opacity=".25" />
    <circle cx="10" cy="10" r={r} stroke={used > .85 ? "var(--aether-color-warn)" : "currentColor"} strokeLinecap="round"
      strokeDasharray={`${used * round} ${round}`} transform="rotate(-90 10 10)" />
  </svg>;
}

export function ContextMenu({ state, settings, busy, onSaved, onNewChat, onTasks }: {
  state: State;
  settings: Settings;
  busy: boolean;
  onSaved: (settings: Settings, state: State) => void;
  onNewChat: () => void;
  onTasks: () => void;
}) {
  const [tasks, setTasks] = useState<Task[]>([]);
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);
  useEffect(() => { api<Task[]>("/api/tasks").then(setTasks).catch(e => setError((e as Error).message)); }, [state.status]);
  const used = contextUsed(state, settings), prompt = state.usage?.prompt_tokens ?? 0;
  const protect = async (on: boolean) => {
    setSaving(true); setError("");
    try {
      const result = await api<{ settings: Settings; state: State }>("/api/chat/settings", { agent: { context_protection: on } });
      onSaved(result.settings, result.state);
    } catch (e) { setError((e as Error).message); } finally { setSaving(false); }
  };
  const working = tasks.filter(t => (t.kind === "helper" || (!t.kind && t.parent !== "operator")) && ["queued", "running", "working"].includes(t.status));
  return <>
    <div className="nx-pop-head">{state.product === "jaeger-ai" ? "Gateway context" : `Context window: ${Math.round((1 - used) * 100)}% left`}</div>
    <div className="nx-pop-line"><span>Last prompt</span><span>{prompt.toLocaleString()}{state.product === "jaeger-ai" ? " tokens" : ` of ${settings.agent.ctx.toLocaleString()} tokens`}</span></div>
    <div className="nx-pop-line"><span>Last reply</span><span>{(state.usage?.completion_tokens ?? 0).toLocaleString()} tokens · {state.usage?.model_rounds ?? 0} rounds</span></div>
    <div className="nx-pop-line"><span>Waiting messages</span><span>{state.queued}</span></div>
    <span className="nx-sep" />
    {state.product === "jaeger-ai" ? <div className="nx-pop-line">Compaction follows Gateway model settings.</div> : <div className="nx-pop-line"><span title="Older turns are trimmed and summarised when the window fills">Compact automatically</span>
      <button type="button" role="switch" className="nx-switch" aria-checked={settings.agent.context_protection} aria-label="Compact automatically"
        disabled={saving || busy} onClick={() => protect(!settings.agent.context_protection)} /></div>}
    <Row item={{ id: "new-chat", label: "New chat (empty context)", icon: "edit", disabled: busy, onSelect: onNewChat }} />
    <span className="nx-sep" />
    <div className="nx-pop-head">{state.product === "jaeger-ai" ? "Live delegation is shown in Office" : `Helpers: ${working.length ? `${working.length} at work` : "none at work"}`}</div>
    {working.slice(0, 4).map(t => <div key={t.id} className="nx-pop-line"><span title={t.task}>{t.task.slice(0, 28)}</span><span>{t.status}</span></div>)}
    <Row item={{ id: "tasks", label: "Tasks & helpers", icon: "workflow", onSelect: onTasks }} />
    {error ? <div className="nx-pop-head" role="alert">{error}</div> : null}
  </>;
}
