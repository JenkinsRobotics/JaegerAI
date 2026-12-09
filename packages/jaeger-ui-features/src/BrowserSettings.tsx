import { PasswordVault } from "./PasswordVault";
import { useState, type ReactNode } from "react";
import { MousePointer2, PanelTop } from "lucide-react";

export function Switch({ name, value, onChange, disabled }: { name: string; value: boolean; onChange: () => void; disabled?: boolean }) {
  return (
    <button
      type="button"
      className="jg-browser-switch"
      role="switch"
      aria-label={name}
      aria-checked={value}
      disabled={disabled}
      onClick={onChange}
    >
      <span />
    </button>
  );
}

export function Row({
  title,
  description,
  children,
}: {
  title: string;
  description: ReactNode;
  children: ReactNode;
}) {
  return (
    <div className="jg-browser-row">
      <div>
        <strong>{title}</strong>
        {description && <p>{description}</p>}
      </div>
      {children}
    </div>
  );
}

type SessionBrowserProps = { baseUrl: string; sessionId: string };

export function BrowserSettings({ baseUrl, sessionId }: SessionBrowserProps) {
  const [action, setAction] = useState<{ kind: "grant" | "stop"; session: string } | null>(null);
  const [url, setUrl] = useState("");
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");
  const sessionChanged = Boolean(action && action.session !== sessionId);

  function choose(kind: "grant" | "stop") {
    setUrl("");
    setNotice("");
    setAction({ kind, session: sessionId });
  }

  async function applyBrowserAction() {
    if (!action?.session || sessionChanged || busy) return;
    setBusy(true);
    try {
      const response = await fetch(
        baseUrl + "/v1/sessions/" + encodeURIComponent(action.session) + "/browser/" + action.kind,
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(action.kind === "grant" ? { url } : {}),
        },
      );
      const result = await response.json();
      if (!response.ok || !result.ok) throw new Error(result.error || "Browser request failed");
      setNotice(
        action.kind === "grant"
          ? "Gateway granted supervised browser access to " + url
          : "Supervised browser access stopped for this conversation.",
      );
      setAction(null);
      setUrl("");
    } catch (error) {
      setNotice(error instanceof Error ? error.message : "Browser request failed");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="jg-browser-settings">
      <header className="jg-browser-intro">
        <h1>Browser Access &amp; Vault</h1>
        <p>
          Grant or revoke live Gateway supervised browser access for the active conversation, and manage your local encrypted password vault.
        </p>
      </header>

      <section className="jg-browser-card jg-browser-master">
        <span className="jg-browser-symbol" aria-hidden="true">
          <PanelTop />
          <MousePointer2 />
        </span>
        <Row
          title="Supervised Browser Session"
          description={
            sessionId
              ? `Grant or stop supervised URL access for session ${sessionId}.`
              : "Start a chat conversation first to grant session-scoped browser access."
          }
        >
          <div className="jg-personal-actions">
            <button
              type="button"
              disabled={!sessionId || busy}
              onClick={() => choose("grant")}
            >
              Grant URL Access
            </button>
            <button
              type="button"
              disabled={!sessionId || busy}
              onClick={() => choose("stop")}
            >
              Stop Access
            </button>
          </div>
        </Row>
      </section>

      {action && (
        <form
          className="jg-browser-card"
          style={{ padding: 16, marginTop: 12 }}
          onSubmit={(e) => {
            e.preventDefault();
            void applyBrowserAction();
          }}
        >
          <p>
            {action.kind === "grant"
              ? "Enter the exact URL Jaeger may open in a supervised browser tab."
              : "Stop browser access for this conversation and close its supervised tabs."}
          </p>
          {sessionChanged && <p role="status">The conversation changed. Reopen the browser action for the current conversation.</p>}
          {action.kind === "grant" && (
            <input
              className="jg-input"
              type="url"
              aria-label="Approved URL"
              placeholder="https://..."
              required
              disabled={busy || sessionChanged}
              autoFocus
              value={url}
              onChange={(e) => setUrl(e.target.value)}
              style={{ width: "100%", marginBottom: 10 }}
            />
          )}
          <div className="jg-personal-actions">
            <button disabled={busy || sessionChanged} className="jg-btn jg-btn-primary">
              {action.kind === "grant" ? "Grant this URL" : "Stop for this conversation"}
            </button>
            <button disabled={busy} type="button" className="jg-btn" onClick={() => setAction(null)}>
              Cancel
            </button>
          </div>
        </form>
      )}

      {notice && <p role="status">{notice}</p>}

      <section style={{ marginTop: 28 }}>
        <h2>Local Encrypted Password Vault</h2>
        <PasswordVault />
      </section>
    </div>
  );
}
