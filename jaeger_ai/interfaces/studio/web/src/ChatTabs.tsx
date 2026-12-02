/** The chats open as tabs across the top of the conversation. Closing a tab keeps the chat: it stays in the list. */
import { Icon } from "./app-shell/AppShell";
import type { ConversationSummary } from "./ConversationHistory";

export function ChatTabs({ open, conversations, selected, busy, onSelect, onClose, onNew }: {
  /** Ids of the chats shown as tabs, in order. */
  open: string[];
  conversations: ConversationSummary[];
  selected?: string;
  busy: boolean;
  onSelect: (id: string) => void;
  onClose: (id: string) => void;
  onNew: () => void;
}) {
  const tabs = open.map(id => conversations.find(c => c.id === id)).filter((c): c is ConversationSummary => !!c);
  return <div className="chat-tabs" role="tablist" aria-label="Open chats">
    {tabs.map(c => <div key={c.id} className="chat-tab" data-current={c.id === selected ? "" : undefined}
      onAuxClick={e => { if (e.button === 1 && tabs.length > 1 && !(busy && c.id === selected)) { e.preventDefault(); onClose(c.id); } }}>
      <button type="button" role="tab" tabIndex={c.id === selected ? 0 : -1} aria-selected={c.id === selected} disabled={busy && c.id !== selected} title={c.title} onClick={() => onSelect(c.id)}
        onKeyDown={e => {
          if (busy || !["ArrowLeft", "ArrowRight", "Home", "End"].includes(e.key)) return;
          e.preventDefault();
          const index = tabs.indexOf(c), next = e.key === "Home" ? 0 : e.key === "End" ? tabs.length - 1 : (index + (e.key === "ArrowRight" ? 1 : -1) + tabs.length) % tabs.length;
          const buttons = e.currentTarget.closest('[role="tablist"]')?.querySelectorAll<HTMLButtonElement>('[role="tab"]');
          buttons?.[next].focus(); onSelect(tabs[next].id);
        }}>{c.title}</button>
      {tabs.length > 1 ? <button type="button" className="chat-tab-close" aria-label={`Close the tab ${c.title}`} disabled={busy && c.id === selected} onClick={() => onClose(c.id)}><Icon name="close" /></button> : null}
    </div>)}
    <button type="button" className="chat-tab-new" aria-label="New chat tab" title={busy ? "New chat: wait until the agent is ready" : "New chat"} disabled={busy} onClick={onNew}><Icon name="plus" /></button>
  </div>;
}
