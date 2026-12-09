import { useCallback, useEffect, useState } from "react";

type Preferences = { recipient: string; responses: boolean; tasks: boolean };
type Outgoing = { message_id: string; channel: string; status: string; recipient: string; body: string };

const emptyPreferences: Preferences = { recipient: "", responses: false, tasks: false };

export function EmailDelivery({ baseUrl, onAdaptersChange, onManageTasks }: {
  baseUrl: string;
  onAdaptersChange: (adapters: string[] | null) => void;
  onManageTasks?: () => void;
}) {
  const [ready, setReady] = useState(false);
  const [preferences, setPreferences] = useState<Preferences | null>(null);
  const [draft, setDraft] = useState<Preferences | null>(null);
  const [items, setItems] = useState<Outgoing[]>([]);
  const [transport, setTransport] = useState("Checking mail transport…");
  const [status, setStatus] = useState("");
  const [busy, setBusy] = useState(true);
  const value = draft ?? preferences ?? emptyPreferences;
  const embedded = new URLSearchParams(location.search).has("foundation");

  const read = useCallback(async (signal?: AbortSignal) => {
    const response = await fetch(baseUrl + "/v1/channels/status", { cache: "no-store", signal });
    if (!response.ok) throw new Error(`Mail settings unavailable (${response.status}).`);
    const data = await response.json();
    if (signal?.aborted) return;
    const adapters: string[] = data.channels?.configured_adapters ?? [];
    setPreferences(data.email_preferences ?? emptyPreferences);
    setReady(adapters.includes("email"));
    onAdaptersChange(adapters.filter(name => name !== "local_log"));
    setItems((data.outbox ?? []).filter((message: Outgoing) => message.channel === "email"));
    setTransport(adapters.includes("email") ? "SMTP transport configured"
      : "Set JAEGER_SMTP_HOST and JAEGER_SMTP_FROM on the Gateway. Optional authentication uses JAEGER_SMTP_USER and JAEGER_SMTP_PASSWORD. The default is TLS on port 465.");
  }, [baseUrl, onAdaptersChange]);

  const refresh = useCallback(async (signal?: AbortSignal) => {
    setBusy(true);
    setStatus("");
    try {
      await read(signal);
    } catch (error) {
      if (!signal?.aborted) {
        setReady(false);
        onAdaptersChange(null);
        setTransport("Mail status unavailable.");
        setStatus(error instanceof Error ? error.message : "Could not refresh the outbox.");
      }
    } finally {
      if (!signal?.aborted) setBusy(false);
    }
  }, [read, onAdaptersChange]);

  useEffect(() => {
    const controller = new AbortController();
    setPreferences(null);
    setDraft(null);
    void refresh(controller.signal);
    return () => controller.abort();
  }, [refresh]);

  async function perform(path: string, body: object, method = "POST") {
    if (busy) return;
    setBusy(true);
    setStatus("");
    try {
      const response = await fetch(baseUrl + path, {
        method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
      });
      const data = await response.json().catch(() => null);
      if (!response.ok || data?.ok !== true) {
        throw new Error(data?.error || `Mail request failed (${response.status}).`);
      }
      if (method === "PUT") {
        setPreferences(value);
        setDraft(null);
        setStatus("Email preferences saved.");
      } else if (data.message?.channel === "email") {
        const message: Outgoing = data.message;
        setItems(previous => [message, ...previous.filter(item => item.message_id !== message.message_id)]);
      }
    } catch (error) {
      setStatus(error instanceof Error ? error.message : "Mail request failed.");
    } finally {
      setBusy(false);
    }
  }

  return <section>
    <h2>Email delivery</h2>
    <div className="jg-browser-card">
      <p role="status">{transport}</p>
      {status && <p role="status">{status}</p>}
      <form onSubmit={event => {
        event.preventDefault();
        if (preferences) void perform("/v1/channels/email/preferences", value, "PUT");
      }}>
        <label>Notification recipient <input disabled={busy || !preferences} required={value.responses || value.tasks} type="email"
          value={value.recipient} onChange={event => setDraft({ ...value, recipient: event.target.value })} /></label>
        <label><input disabled={busy || !preferences} type="checkbox" checked={value.responses}
          onChange={event => setDraft({ ...value, responses: event.target.checked })} />Responses · email when a response finishes</label>
        <label><input disabled={busy || !preferences} type="checkbox" checked={value.tasks}
          onChange={event => setDraft({ ...value, tasks: event.target.checked })} />Tasks · email when a scheduled task finishes</label>
        <button disabled={busy || !preferences}>Save email preferences</button>
        <button type="button" disabled={!ready || busy || !value.recipient} onClick={event => {
          if (!event.currentTarget.form?.reportValidity()) return;
          void perform("/v1/channels/send", { channel: "email", recipient: value.recipient, body: "Test notification from Jaeger." });
        }}>Queue test email</button>
      </form>
      <p>Emails wait in the Gateway outbox for approval. <a href={onManageTasks || embedded ? "/#tasks" : "/tasks"} target={embedded && !onManageTasks ? "_top" : undefined}
        onClick={event => {
          if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
          if (onManageTasks) {
            event.preventDefault();
            onManageTasks();
            return;
          }
          if (!embedded) return;
          event.preventDefault();
          window.parent.postMessage({ type: "jaeger-ai-navigate", page: "tasks" }, location.origin);
        }}>Manage tasks</a></p>
      <button disabled={busy} onClick={() => void refresh()}>Refresh outbox</button>
      {items.map(message => <div key={message.message_id} className="jg-browser-row">
        <span>{message.recipient} · {message.status}<br />{message.body}</span>
        {message.status === "queued_for_approval" && <button disabled={!ready || busy}
          onClick={() => void perform("/v1/channels/messages/" + encodeURIComponent(message.message_id) + "/approve", {})}>Approve and send</button>}
      </div>)}
    </div>
  </section>;
}
