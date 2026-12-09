/** The chats open as tabs across the top of the conversation. Closing a tab keeps the chat: it stays in the list. */
import { Icon } from "./app-shell/AppShell";
import type { ConversationSummary } from "./ConversationHistory";

export function ChatTabs({ open, conversations, selected, busy: _busy, streamingIds, onSelect, onClose, onNew }: {
  /** Ids of the chats shown as tabs, in order. */
  open: string[];
  conversations: ConversationSummary[];
  selected?: string;
  busy: boolean;
  streamingIds?: ReadonlySet<string>;
  onSelect: (id: string) => void;
  onClose: (id: string) => void;
  onNew: () => void;
}) {
  const tabs = open.map(id => conversations.find(c => c.id === id)).filter((c): c is ConversationSummary => !!c);
  const tabIds = tabs.map((_, i) => `studio-chat-tab-${i}`);
  const titleCounts = new Map<string, number>();
  for (const tab of tabs) titleCounts.set(tab.title, (titleCounts.get(tab.title) ?? 0) + 1);
  const titlePositions = new Map<string, number>();
  return <div className="chat-tabs">
    {tabs.length > 0 && <div className="sr-only" role="tablist" aria-label="Open chats" aria-owns={tabIds.join(" ")} />}
    {tabs.map((c, index) => {
      const position = (titlePositions.get(c.title) ?? 0) + 1;
      titlePositions.set(c.title, position);
      const count = titleCounts.get(c.title) ?? 1;
      const name = count > 1 ? `${c.title} (${position} of ${count})` : c.title;
      const isStreaming = Boolean(streamingIds?.has(c.id));
      return <div key={c.id} className="chat-tab" data-current={c.id === selected ? "" : undefined} data-streaming={isStreaming ? "" : undefined}
        onAuxClick={e => { if (e.button === 1) { e.preventDefault(); onClose(c.id); } }}>
        <button id={tabIds[index]} type="button" role="tab" aria-label={name} tabIndex={c.id === selected ? 0 : -1} aria-selected={c.id === selected} title={name} onClick={() => onSelect(c.id)}
          onKeyDown={e => {
            if (!["ArrowLeft", "ArrowRight", "Home", "End"].includes(e.key)) return;
            e.preventDefault();
            const next = e.key === "Home" ? 0 : e.key === "End" ? tabs.length - 1 : (index + (e.key === "ArrowRight" ? 1 : -1) + tabs.length) % tabs.length;
            const buttons = e.currentTarget.closest('.chat-tabs')?.querySelectorAll<HTMLButtonElement>('[role="tab"]');
            buttons?.[next].focus(); onSelect(tabs[next].id);
          }}>
          {isStreaming ? <span className="chat-tab-live-dot" aria-label="Streaming" /> : null}
          {c.title}
        </button>
        <button type="button" className="chat-tab-close" aria-label={`Close the tab ${name}`} onClick={() => onClose(c.id)}><Icon name="close" /></button>
      </div>;
    })}
    <button type="button" className="chat-tab-new" aria-label="New chat tab" title="New chat" onClick={onNew}><Icon name="plus" /></button>
  </div>;
}
