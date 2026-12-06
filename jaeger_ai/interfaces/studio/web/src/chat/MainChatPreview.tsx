import { useLayoutEffect, useRef } from "react";
import { ReplyMarkdown } from "../ReplyMarkdown";
import { MAIN_CHAT_KEY } from "../product/UnifiedChatSidebar";

export type MainChatMessage = { id: number; role: string; content: string };

export function MainChatPreview({ messages, draft, onDraft }: {
  messages: MainChatMessage[];
  draft: string;
  onDraft: (draft: string) => void;
}) {
  const log = useRef<HTMLDivElement>(null);
  const input = useRef<HTMLTextAreaElement>(null);
  useLayoutEffect(() => {
    if (log.current) log.current.scrollTop = log.current.scrollHeight;
  }, [messages]);
  useLayoutEffect(() => () => {
    // Transfer focus only when the user was typing here as Main Chat connected.
    if (input.current && document.activeElement === input.current) {
      requestAnimationFrame(() => {
        if (document.activeElement === document.body) {
          document.querySelector<HTMLTextAreaElement>(`[data-chat-session="${MAIN_CHAT_KEY}"] .composer textarea`)?.focus();
        }
      });
    }
  }, []);
  return <section className="card conversation" aria-label="Dispatcher Main Chat">
    <div className="messages" ref={log} role="log" aria-label="Recent dispatcher messages">
      {messages.filter(message => message.role === "user" || message.role === "assistant").map(message => (
        <div className="exchange" key={message.id}>
          <div className={`msg ${message.role}`}>
            {message.role === "assistant" ? <ReplyMarkdown text={message.content} streaming={false} /> : message.content}
          </div>
        </div>
      ))}
    </div>
    <div className="composer">
      <div role="status" className="dim">Opening Main Chat… You can draft a message while it connects.</div>
      <textarea ref={input} aria-label="Draft a message to the dispatcher" placeholder="Message Jaeger…" rows={2}
        maxLength={16000} value={draft} onChange={event => onDraft(event.target.value)} />
    </div>
  </section>;
}
