import { useMemo, useRef, useState, type ChangeEvent, type FormEvent } from "react";
import type { PromptAttachment, SubmissionJournal, WebSocketLike } from "@jaeger/ui-protocol";
import { useCanonicalChat, type SessionIdStore } from "./useCanonicalChat";
import "./CanonicalChatSurface.css";

export interface CanonicalChatSurfaceProps {
  wsUrl?: string;
  token?: string;
  initialSessionId?: string | null;
  initialModel?: string;
  storageKey?: string;
  journal?: SubmissionJournal;
  sessionStore?: SessionIdStore;
  webSocketFactory?: (url: string) => WebSocketLike;
  maxReconnectDelayMs?: number;
}

function readFileAsBase64(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => {
      const raw = typeof reader.result === "string" ? reader.result : "";
      const comma = raw.indexOf(",");
      resolve(comma >= 0 ? raw.slice(comma + 1) : raw);
    };
    reader.onerror = () => reject(reader.error ?? new Error(`Failed to read ${file.name}`));
    reader.readAsDataURL(file);
  });
}

export function CanonicalChatSurface(props: CanonicalChatSurfaceProps) {
  const urlParams = useMemo(
    () => (typeof window !== "undefined" ? new URLSearchParams(window.location.search) : new URLSearchParams()),
    [],
  );

  const wsUrl =
    props.wsUrl ||
    urlParams.get("ws") ||
    (typeof window !== "undefined" ? window.location.origin : "http://127.0.0.1:33418");
  const token = props.token ?? (urlParams.get("token") || undefined);
  const initialSessionId = props.initialSessionId !== undefined ? props.initialSessionId : urlParams.get("session");
  const storageKey = props.storageKey || urlParams.get("storageKey") || "jaeger.ws.pending_submissions.v1";

  const chat = useCanonicalChat({
    wsUrl,
    token,
    initialSessionId,
    storageKey,
    journal: props.journal,
    sessionStore: props.sessionStore,
    webSocketFactory: props.webSocketFactory,
    maxReconnectDelayMs: props.maxReconnectDelayMs,
  });

  const [draft, setDraft] = useState("");
  const [model, setModel] = useState(props.initialModel ?? urlParams.get("model") ?? "");
  const [attachments, setAttachments] = useState<PromptAttachment[]>([]);
  const [attachError, setAttachError] = useState<string | null>(null);
  const fileInputRef = useRef<HTMLInputElement | null>(null);

  const handleFileChange = async (ev: ChangeEvent<HTMLInputElement>) => {
    const files = Array.from(ev.target.files ?? []);
    ev.target.value = "";
    if (files.length === 0) return;
    setAttachError(null);
    try {
      const encoded: PromptAttachment[] = [];
      for (const file of files) {
        const data_base64 = await readFileAsBase64(file);
        encoded.push({
          name: file.name,
          mime_type: file.type || "application/octet-stream",
          data_base64,
        });
      }
      setAttachments((prev) => [...prev, ...encoded]);
    } catch (err) {
      setAttachError(err instanceof Error ? err.message : String(err));
    }
  };

  const handleSubmit = async (ev: FormEvent) => {
    ev.preventDefault();
    const text = draft.trim();
    if (!text && attachments.length === 0) return;
    const filesToSend = attachments;
    const modelToSend = model.trim() || null;
    setDraft("");
    setAttachments([]);
    setAttachError(null);
    await chat.sendPrompt(text, filesToSend, modelToSend);
  };

  const displayError = attachError || chat.error;

  return (
    <main className="canonical-chat" data-testid="canonical-chat-surface">
      <header className="canonical-chat__header">
        <div className="canonical-chat__title">
          <strong>Jaeger Canonical Chat (Isolated /v1/rpc/ws)</strong>
          <span className="canonical-chat__session" data-testid="canonical-session-id">
            {chat.sessionId ?? "initializing…"}
          </span>
        </div>
        <div className="canonical-chat__status-row">
          <span
            className={`canonical-chat__pill canonical-chat__pill--${chat.connectionState}`}
            data-testid="canonical-connection-state"
          >
            {chat.connectionState}
          </span>
          <span className="canonical-chat__pill" data-testid="canonical-pending-count">
            pending: {chat.pendingCount}
          </span>
          <span className="canonical-chat__pill" data-testid="canonical-replayed-count">
            replayed: {chat.replayedAckCount}
          </span>
          <span className="canonical-chat__pill" data-testid="canonical-reconnect-count">
            reconnects: {chat.reconnectCount}
          </span>
          <button
            type="button"
            className="canonical-chat__btn"
            data-testid="canonical-new-session-btn"
            onClick={() => void chat.startNewSession()}
            disabled={chat.connectionState !== "connected"}
          >
            New chat
          </button>
        </div>
      </header>

      {displayError ? (
        <div className="canonical-chat__error" role="alert" data-testid="canonical-error">
          {displayError}
        </div>
      ) : null}

      <section
        className="canonical-chat__messages"
        role="log"
        aria-live="polite"
        data-testid="canonical-messages"
      >
        {chat.messages.map((msg) => (
          <article
            key={msg.key}
            className={`canonical-chat__msg canonical-chat__msg--${msg.role}`}
            data-testid="canonical-message"
            data-role={msg.role}
            data-status={msg.status}
            data-request-id={msg.requestId ?? ""}
          >
            <div>{msg.content}</div>
            <div className="canonical-chat__msg-meta">
              <span>{msg.role}</span>
              <span>·</span>
              <span>{msg.status}</span>
              {msg.attachments?.length ? <span>· files: {msg.attachments.join(", ")}</span> : null}
            </div>
          </article>
        ))}
      </section>

      <form className="canonical-chat__composer" onSubmit={handleSubmit}>
        {attachments.length > 0 ? (
          <div className="canonical-chat__attachments">
            {attachments.map((att, idx) => (
              <span key={`${att.name}_${idx}`} className="canonical-chat__chip" data-testid="canonical-attached-file">
                {att.name}
                <button
                  type="button"
                  aria-label={`Remove ${att.name}`}
                  onClick={() => setAttachments((prev) => prev.filter((_, i) => i !== idx))}
                >
                  ×
                </button>
              </span>
            ))}
          </div>
        ) : null}

        <textarea
          className="canonical-chat__textarea"
          data-testid="canonical-prompt-input"
          placeholder="Message Jaeger over /v1/rpc/ws…"
          value={draft}
          onChange={(e) => setDraft(e.target.value)}
        />

        <div className="canonical-chat__controls">
          <div className="canonical-chat__left-controls">
            <input
              ref={fileInputRef}
              type="file"
              data-testid="canonical-file-input"
              style={{ display: "none" }}
              onChange={handleFileChange}
            />
            <button
              type="button"
              className="canonical-chat__btn"
              data-testid="canonical-attach-btn"
              onClick={() => fileInputRef.current?.click()}
            >
              Attach file
            </button>
            <input
              type="text"
              className="canonical-chat__model-input"
              data-testid="canonical-model-input"
              placeholder="Model override (optional)"
              aria-label="Model override"
              value={model}
              onChange={(e) => setModel(e.target.value)}
            />
          </div>

          <div className="canonical-chat__right-controls">
            {chat.running ? (
              <button
                type="button"
                className="canonical-chat__btn"
                data-testid="canonical-stop-btn"
                onClick={() => void chat.stopTurn()}
              >
                Stop
              </button>
            ) : null}
            <button
              type="submit"
              className="canonical-chat__btn canonical-chat__btn--primary"
              data-testid="canonical-send-btn"
              disabled={!chat.sessionId || (!draft.trim() && attachments.length === 0)}
            >
              Send
            </button>
          </div>
        </div>
      </form>
    </main>
  );
}
