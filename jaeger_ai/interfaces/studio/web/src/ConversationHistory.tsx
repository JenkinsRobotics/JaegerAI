import { useEffect, useRef, useState } from "react";
import { api } from "./api";
import { Icon } from "./app-shell/AppShell";
import { ChatMenu, type ChatChange, type ChatMenuAnchor } from "./ChatMenu";

export type ConversationSummary = {id: string; title: string; created: number; updated: number; turns: number; pinned?: boolean; folder?: string};

const PINNED = "Pinned", RECENT = "Recent";

/** The chats: in the shell's Chat panel, under Pinned, a person's own groups, and Recent. A chat's "…" (or a
 *  right-click) renames, pins, groups or deletes it; dragging it onto a caption moves it there. Floating, the list
 *  takes the keyboard (search is focused, Escape shuts it and the focus goes back to the button that opened it). */
export function ConversationHistory({conversations, selected, busy, onSelect, onNew, onClose, onChanged, floating = true}: {
  conversations: ConversationSummary[]; selected?: string; busy: boolean;
  onSelect: (id: string) => void; onNew: () => void; onClose: () => void;
  onChanged?: (conversations: ConversationSummary[]) => void; floating?: boolean;
}) {
  const [query, setQuery] = useState("");
  const [menu, setMenu] = useState<({id: string} & ChatMenuAnchor) | null>(null);
  const [renaming, setRenaming] = useState<{id: string; name: string} | null>(null);
  const [error, setError] = useState("");
  const close = useRef(onClose);
  close.current = onClose;
  const busyMenu = useRef(false);
  busyMenu.current = !!menu || !!renaming;
  useEffect(() => {
    if (!floating) return;
    const previous = document.querySelector<HTMLButtonElement>('button[aria-controls="conversation-history"]');
    const escape = (event: KeyboardEvent) => {
      if (event.key === "Escape" && !busyMenu.current) {event.preventDefault(); close.current();}
    };
    document.addEventListener("keydown", escape);
    return () => {document.removeEventListener("keydown", escape); previous?.focus();};
  }, [floating]);
  const send = (path: string, body: object) => api<{conversations: ConversationSummary[]}>(path, body)
    .then(result => { setError(""); onChanged?.(result.conversations); }, e => setError((e as Error).message));
  const change = (id: string, values: ChatChange) => send("/api/conversation/update", {id, ...values});
  const found = conversations.filter(c => c.title.toLowerCase().includes(query.trim().toLowerCase()));
  const folders = [...new Set(conversations.map(c => c.folder || "").filter(Boolean))].sort();
  const groups = [
    {id: "pinned", caption: PINNED, rows: found.filter(c => c.pinned), change: {pinned: true}},
    ...folders.map(name => ({id: `folder:${name}`, caption: name, rows: found.filter(c => !c.pinned && c.folder === name), change: {pinned: false, folder: name}})),
    {id: "recent", caption: RECENT, rows: found.filter(c => !c.pinned && !c.folder), change: {pinned: false, folder: ""}},
  ];
  // Dropping a chat on a caption moves it there: Pinned pins it, Recent takes it out of its group.
  const open = menu && conversations.find(c => c.id === menu.id);
  return <aside className="conversation-history" id="conversation-history" aria-label="Conversation history">
    <button className="history-new" disabled={busy} onClick={onNew}><Icon name="edit" />New chat</button>
    <input type="search" autoFocus={floating} aria-label="Search conversations" placeholder="Search chats" value={query} onChange={e => setQuery(e.target.value)} />
    {error ? <p className="dim" role="alert">{error}</p> : null}
    <nav aria-label="Saved conversations">
      {groups.map(({id: groupId, caption, rows, change: values}) => <div key={groupId} className="history-group" data-group={groupId}
        onDragOver={e => e.preventDefault()} onDrop={e => { e.preventDefault(); const id = e.dataTransfer.getData("text/chat"); if (conversations.some(c => c.id === id)) void change(id, values); }}>
        <span className="history-caption">{caption}</span>
        {rows.map(c => <div key={c.id} className="history-row" draggable={!renaming} onDragStart={e => e.dataTransfer.setData("text/chat", c.id)}
          onContextMenu={e => {
            e.preventDefault();
            const trigger = e.currentTarget.querySelector<HTMLButtonElement>(".history-open");
            setMenu({id: c.id, x: e.clientX, y: e.clientY, trigger});
          }}>
          {renaming?.id === c.id
            ? <form onSubmit={e => { e.preventDefault(); void change(c.id, {name: renaming.name}); setRenaming(null); }}>
                <input autoFocus aria-label="Chat name" value={renaming.name} maxLength={100} onChange={e => setRenaming({id: c.id, name: e.target.value})}
                  onBlur={() => setRenaming(null)} onKeyDown={e => { if (e.key === "Escape") { e.stopPropagation(); setRenaming(null); } }} /></form>
            : <button className="history-open" aria-current={selected === c.id ? "page" : undefined} disabled={busy} title={c.title} onClick={() => onSelect(c.id)}>
                <span>{c.title}</span><small>{new Date(c.updated * 1000).toLocaleDateString(undefined, {month:"short", day:"numeric"})}</small></button>}
          <button className="history-more" aria-label={`Options for ${c.title}`} aria-haspopup="menu" aria-expanded={menu?.id === c.id}
            onClick={e => {
              const trigger = e.currentTarget;
              const r = trigger.getBoundingClientRect();
              if (menu?.id === c.id) trigger.focus();
              setMenu(menu?.id === c.id ? null : {id: c.id, x: r.left, y: r.bottom + 4, trigger});
            }}>⋯</button>
        </div>)}
      </div>)}
      {!found.length && <p className="dim">{query ? "No matching chats" : "Your conversations will appear here."}</p>}
    </nav>
    {open && menu ? <ChatMenu chat={open} folders={folders} at={menu} onClose={() => setMenu(null)}
      onChange={values => void change(open.id, values)} onRename={() => setRenaming({id: open.id, name: open.title})}
      onDelete={() => void send("/api/conversation/delete", {id: open.id})} /> : null}
  </aside>;
}
