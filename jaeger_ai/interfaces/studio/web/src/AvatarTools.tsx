/** The avatar view's framing and action buttons: how she is seen (turn, whole body, closer), and what this look can be told to do. */
import { useEffect, useRef, useState } from "react";
import { api } from "./api";
import { Icon } from "./app-shell/AppShell";

type View = { turn: number; full: boolean; zoom: number; can?: { turn?: boolean; full?: boolean } };
type Tools = { view: View | null; offers: Partial<Record<"emotions" | "reactions" | "actions", string[]>> };

const TURNS: [number, string][] = [[0, "Front"], [0.65, "Three-quarter"], [1.5708, "Side"], [3.14159, "Back"]];
const KINDS = [["emotions", "emotion", "Feelings"], ["reactions", "reaction", "Reactions"], ["actions", "action", "Actions"]] as const;

/** `look` changes when the avatar does, so the buttons are the new look's. */
export function AvatarTools({ look }: { look: string }) {
  const [tools, setTools] = useState<Tools>({ view: null, offers: {} });
  const [open, setOpen] = useState<"" | "framing" | "actions">("");
  const opener = useRef<HTMLButtonElement | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    let current = true;
    const load = () => api<Partial<Tools> | null>("/api/avatar/tools").then(next => {
      if (current) setTools({ view: next?.view ?? null, offers: next?.offers ?? {} });
    }, () => undefined);
    void load();
    const again = setTimeout(load, 4000);        // a live look says what it offers once its page has loaded
    return () => { current = false; clearTimeout(again); };
  }, [look]);
  useEffect(() => {
    if (!open) return;
    const away = (e: PointerEvent) => { if (!(e.target as Element).closest?.(".avatar-float")) setOpen(""); };
    const escape = (e: KeyboardEvent) => { if (e.key === "Escape") { setOpen(""); opener.current?.focus(); } };
    document.addEventListener("keydown", escape); document.addEventListener("pointerdown", away);
    return () => { document.removeEventListener("keydown", escape); document.removeEventListener("pointerdown", away); };
  }, [open]);
  const view = tools.view;
  const frame = (change: Partial<View>) => api<View>("/api/avatar/view", change)
    .then(next => { setError(""); setTools(t => ({ ...t, view: t.view ? { ...t.view, ...next } : t.view })); }, e => setError((e as Error).message));
  const act = (op: string, value: string) => api<{ ok: boolean; error?: string }>("/api/avatar/act", { op, value })
    .then(result => setError(result.ok ? "" : result.error || "She could not do that"), e => setError((e as Error).message));
  const offered = KINDS.filter(([key]) => tools.offers[key]?.length);
  return <>
    {view ? <button type="button" aria-label="Framing" title="Framing" aria-expanded={open === "framing"} onClick={e => { opener.current = e.currentTarget; setOpen(open === "framing" ? "" : "framing"); }}><Icon name="frame" /></button> : null}
    {offered.length ? <button type="button" aria-label="Avatar actions" title="Feelings and actions" aria-expanded={open === "actions"} onClick={e => { opener.current = e.currentTarget; setOpen(open === "actions" ? "" : "actions"); }}><Icon name="sparkles" /></button> : null}
    {open === "framing" && view ? <div className="avatar-pop" role="group" aria-label="Framing">
      {view.can?.turn ? <div className="avatar-chips">{TURNS.map(([turn, name]) =>
        <button key={name} type="button" aria-pressed={Math.abs(view.turn - turn) < 0.01} onClick={() => frame({ turn })}>{name}</button>)}</div> : null}
      <div className="avatar-chips">
        {view.can?.full ? <button type="button" aria-pressed={view.full} onClick={() => frame({ full: !view.full })}>Whole body</button> : null}
        <button type="button" aria-label="Further away" disabled={view.zoom <= 1} onClick={() => frame({ zoom: Math.max(1, +(view.zoom - 0.25).toFixed(2)) })}>−</button>
        <span>{Math.round(view.zoom * 100)}%</span>
        <button type="button" aria-label="Closer" disabled={view.zoom >= 4} onClick={() => frame({ zoom: Math.min(4, +(view.zoom + 0.25).toFixed(2)) })}>+</button>
        <button type="button" onClick={() => frame({ turn: 0, zoom: 1, ...(view.can?.full ? { full: false } : {}) })}>Reset</button>
      </div>
      {error ? <p role="alert">{error}</p> : null}
    </div> : null}
    {open === "actions" ? <div className="avatar-pop" role="group" aria-label="Feelings and actions">
      {offered.map(([key, op, title]) => <div key={key}><small>{title}</small>
        <div className="avatar-chips">{tools.offers[key]!.map(name => <button key={name} type="button" onClick={() => act(op, name)}>{name.replace(/_/g, " ")}</button>)}</div></div>)}
      {error ? <p role="alert">{error}</p> : null}
    </div> : null}
  </>;
}
