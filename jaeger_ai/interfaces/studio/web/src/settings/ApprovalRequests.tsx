import { useEffect, useState } from "react";
import { api } from "../api";
type Request = {
  id: string;
  operation: string;
  skill: string;
  summary: string;
  tier: string;
  expires_at: number;
  allow_always?: boolean;
};
export function ApprovalRequests() {
  const [rows, setRows] = useState<Request[]>([]),
    [error, setError] = useState(""),
    [busy, setBusy] = useState(false);
  useEffect(() => {
    let live = true;
    let lastKey = "";
    const load = () => {
      if (typeof document !== "undefined" && document.hidden) return;
      void api<{ pending: Request[] }>("/api/permissions").then(
        (s) => {
          if (!live) return;
          const next = Array.isArray(s.pending) ? s.pending : [];
          const key = next.map((r) => r.id).join("|");
          if (key !== lastKey) {
            lastKey = key;
            setRows(next);
          }
        },
        () => {},
      );
    };
    load();
    const timer = setInterval(load, 5000);
    return () => {
      live = false;
      clearInterval(timer);
    };
  }, []);
  const row = rows[0];
  if (!row) return null;
  async function answer(approved: boolean, always = false) {
    setBusy(true);
    try {
      await api("/api/permissions/answer", { id: row.id, approved, always });
      setRows((s) => s.filter((r) => r.id !== row.id));
      setError("");
    } catch (e) {
      setError(String(e));
    } finally {
      setBusy(false);
    }
  }
  return (
    <section
      className="approval-request"
      role="dialog"
      aria-label="Action approval"
    >
      <h2>Allow this action?</h2>
      <p>
        <strong>
          {row.skill} · {row.operation}
        </strong>
      </p>
      <pre>{row.summary || "This tool requests an external action."}</pre>
      <p className="muted">
        {rows.length > 1 ? `${rows.length} requests · ` : ""}{row.allow_always
          ? "Approve once, or save a rule you can revoke in Permissions & safety."
          : "Approval applies to this action only."}
      </p>
      {error && <p role="alert">{error}</p>}
      <div>
        <button disabled={busy} onClick={() => void answer(false)}>
          Deny
        </button>
        <button disabled={busy} onClick={() => void answer(true)}>
          Approve once
        </button>
        {row.allow_always && <button disabled={busy} onClick={() => void answer(true, true)}>
          Always allow this rule
        </button>}
      </div>
    </section>
  );
}
