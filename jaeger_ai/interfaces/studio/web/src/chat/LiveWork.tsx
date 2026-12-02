/** Live chat status and queue controls derived from the same recorded activity. */
import { useMemo, useState } from "react";
import {
  turns,
  command,
  path,
  type ActivityEvent,
  type ToolStep,
} from "../activity/model";
import type { State, QueuedMessage } from "../types";

export function workLabel(state: State, events: ActivityEvent[]) {
  if (state.status !== "working")
    return (
      (
        {
          ready: "Ready",
          starting: "Starting agent…",
          switching: "Opening conversation…",
          offline: "Offline",
          connecting: "Connecting…",
          stopped: "Stopped",
          error: "Agent needs attention",
        } as Record<string, string>
      )[state.status] || state.status
    );
  const turn = turns(events).find((t) => t.id === state.current_request);
  const active = turn?.steps
    .filter((s): s is ToolStep => s.kind === "tool" && s.status === "running")
    .at(-1);
  if (active) {
    const name = active.name;
    const action = command(active)
      ? "Running command"
      : /edit|patch|append/.test(name)
        ? "Editing file"
        : /write_file|file_write/.test(name)
          ? "Writing file"
          : /read_file|file_read/.test(name)
            ? "Reading file"
            : /search|fetch/.test(name)
              ? "Researching"
              : /delegate/.test(name)
                ? "Working with a helper"
                : `Using ${name}`;
    return `${action}${path(active) ? ` · ${path(active)}` : ""}`;
  }
  return state.phase === "speaking"
    ? "Speaking…"
    : state.phase === "listening"
      ? "Listening…"
      : "Thinking…";
}

export function LiveWork({
  state,
  events,
  onDetails,
  onQueue,
}: {
  state: State;
  events: ActivityEvent[];
  onDetails: () => void;
  onQueue: (id: string, action: string, text?: string) => Promise<void>;
}) {
  const current = useMemo(
    () =>
      turns(events).find((t) => t.id === state.current_request) ||
      turns(events)[0],
    [events, state.current_request],
  );
  const files =
    current?.steps.flatMap((s) => (s.kind === "tool" ? s.files.filter(f => f.kind !== "unavailable") : [])) || [];
  const count = new Set(files.map((f) => f.path)).size;
  const steers = events.filter(
    (e) => e.event === "steer" && e.request_id === current?.id,
  );
  return (
    <div className="chat-work">
      <div className="chat-work-status" role="status" aria-live="polite">
        <span
          className="chat-work-dot"
          data-active={state.status === "working"}
        />
        {workLabel(state, events)}
      </div>
      {count > 0 && (
        <div className="chat-change-summary">
          <span>
            {count} {count === 1 ? "file changed" : "files changed"}{" "}
            <b className="diff-added">
              +{files.reduce((n, f) => n + (f.added || 0), 0)}
            </b>{" "}
            <b className="diff-removed">
              −{files.reduce((n, f) => n + (f.removed || 0), 0)}
            </b>{files.some(f => f.truncated) ? " shown" : ""}
          </span>
          <button type="button" onClick={onDetails}>
            View changes
          </button>
        </div>
      )}
      {steers.length > 0 && (
        <details className="chat-steers">
          <summary>
            {steers.length} steering{" "}
            {steers.length === 1 ? "message applied" : "messages applied"}
          </summary>
          {steers.map((s, i) => (
            <p key={s.id ?? i}>{s.text}</p>
          ))}
        </details>
      )}
      {!!state.chat_queue?.length && (
        <section className="chat-queue" aria-label="Queued messages">
          <header>Up next · {state.chat_queue.length}</header>
          {state.chat_queue.map((message) => (
            <QueueRow
              key={message.id}
              message={message}
              onQueue={onQueue}
              working={state.status === "working"}
            />
          ))}
        </section>
      )}
    </div>
  );
}
function QueueRow({
  message,
  onQueue,
  working,
}: {
  message: QueuedMessage;
  onQueue: (id: string, action: string, text?: string) => Promise<void>;
  working: boolean;
}) {
  const [editing, setEditing] = useState(false),
    [text, setText] = useState(message.text),
    [busy, setBusy] = useState(false),
    [error, setError] = useState("");
  const run = async (action: string) => {
    setBusy(true);
    setError("");
    try {
      await onQueue(message.id, action, text);
      setEditing(false);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };
  const offered = message.delivery === "steering";
  return (
    <div className="chat-queue-row">
      {editing ? (
        <textarea
          aria-label="Edit queued message"
          value={text}
          maxLength={16000}
          onChange={(e) => setText(e.target.value)}
        />
      ) : (
        <span title={message.text}>{message.text}</span>
      )}
      <div className="chat-queue-actions">
        {offered ? (
          <small>Steering at the next model step; otherwise runs next.</small>
        ) : editing ? (
          <>
            <button
              type="button"
              disabled={busy || !text.trim()}
              onClick={() => void run("edit")}
            >
              Save
            </button>
            <button type="button" onClick={() => setEditing(false)}>
              Cancel edit
            </button>
          </>
        ) : (
          <>
            <button
              type="button"
              disabled={busy || !working}
              onClick={() => void run("steer")}
            >
              ↳ Steer
            </button>
            <button
              type="button"
              disabled={busy}
              onClick={() => {
                setText(message.text);
                setEditing(true);
              }}
            >
              Edit
            </button>
            <button
              type="button"
              disabled={busy}
              onClick={() => void run("remove")}
            >
              Remove
            </button>
          </>
        )}
      </div>
      {error && <p role="alert">{error}</p>}
    </div>
  );
}
