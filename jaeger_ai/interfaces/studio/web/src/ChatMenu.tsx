/** What a person can do with one saved chat: rename it, pin it, put it in a group, delete it. */
import { useEffect, useLayoutEffect, useRef, useState } from "react";
import type { ConversationSummary } from "./ConversationHistory";

export type ChatChange = { name?: string; pinned?: boolean; folder?: string };
export type ChatMenuAnchor = { x: number; y: number; trigger: HTMLButtonElement | null };

export function ChatMenu({ chat, folders, at, onChange, onRename, onDelete, onClose }: {
  chat: ConversationSummary;
  folders: string[];
  /** Where the menu opens, in the window. */
  at: ChatMenuAnchor;
  onChange: (change: ChatChange) => void;
  onRename: () => void;
  onDelete: () => void;
  onClose: () => void;
}) {
  const root = useRef<HTMLDivElement>(null);
  const close = useRef(onClose); close.current = onClose;
  const [position, setPosition] = useState({ x: at.x, y: at.y });
  const [sure, setSure] = useState(false);
  useLayoutEffect(() => {
    const rect = root.current?.getBoundingClientRect();
    setPosition({x: Math.max(8, Math.min(at.x, innerWidth - (rect?.width || 224) - 8)), y: Math.max(8, Math.min(at.y, innerHeight - (rect?.height || 300) - 8))});
  }, [at.x, at.y, folders.length, sure]);
  useEffect(() => { root.current?.querySelector<HTMLButtonElement>('button')?.focus(); }, []);
  const [group, setGroup] = useState("");

  useEffect(() => {
    const trigger = at.trigger;
    const away = (event: PointerEvent) => {
      const target = event.target;
      if (!(target instanceof Node) || root.current?.contains(target)) return;
      if (trigger?.getAttribute("aria-haspopup") === "menu" && trigger.contains(target)) return;
      close.current();
    };
    const key = (e: KeyboardEvent) => { if (e.key === "Escape") { e.stopPropagation(); trigger?.focus(); close.current(); } };
    document.addEventListener("pointerdown", away); document.addEventListener("keydown", key, true);
    return () => { document.removeEventListener("pointerdown", away); document.removeEventListener("keydown", key, true); };
  }, [at.trigger]);
  const act = (change: ChatChange) => { onChange(change); close.current(); };
  return <div ref={root} className="chat-menu nx-pop" role="menu" aria-label={`Options for ${chat.title}`}
    style={{ left: position.x, top: position.y, maxHeight: "calc(100vh - 16px)", overflowY: "auto" }}>
    <button type="button" role="menuitem" className="nx-row" onClick={() => { onRename(); onClose(); }}>Rename</button>
    <button type="button" role="menuitem" className="nx-row" onClick={() => act({ pinned: !chat.pinned })}>{chat.pinned ? "Unpin" : "Pin"}</button>
    <span className="nx-sep" />
    <div className="nx-pop-head">Group</div>
    {folders.map(name => <button key={name} type="button" role="menuitemradio" aria-checked={chat.folder === name} className="nx-row" aria-pressed={chat.folder === name}
      onClick={() => act({ folder: name })}>{name}</button>)}
    {chat.folder ? <button type="button" role="menuitem" className="nx-row" onClick={() => act({ folder: "" })}>No group</button> : null}
    <form onSubmit={e => { e.preventDefault(); if (group.trim()) act({ folder: group }); }}>
      <input aria-label="New group" placeholder="New group…" value={group} maxLength={60} onChange={e => setGroup(e.target.value)} />
    </form>
    <span className="nx-sep" />
    <button type="button" role="menuitem" className="nx-row chat-delete" onClick={() => { if (sure) { onDelete(); onClose(); } else setSure(true); }}>
      {sure ? "Delete for good? Press again" : "Delete permanently"}</button>
    {sure && <small className="nx-pop-head">Task results and workspace files are kept.</small>}
  </div>;
}
