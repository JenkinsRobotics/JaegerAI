import { useEffect, useState } from "react";
import { api } from "../api";
type Request = {
  id: string;
  operation: string;
  skill: string;
  summary: string;
  tier: string;
  expires_at: number;
};
export function ApprovalRequests() {
  const [rows, setRows] = useState<Request[]>([]),
    [error, setError] = useState(""),
    [busy, setBusy] = useState(false);
  useEffect(() => {
    let live = true;
    const load = () =>
      api<{ pending: Request[] }>("/api/permissions").then(
        (s) => {
          if (live) setRows(s.pending);
        },
        () => {},
      );
    void load();
    const timer = setInterval(load, 1000);
    return () => {
      live = false;
      clearInterval(timer);
    };
  }, []);
  const row = rows[0];
  if (!row) return null;
  async function answer(approved: boolean) {
    setBusy(true);
    try {
      await api("/api/permissions/answer", { id: row.id, approved });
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
        {rows.length > 1 ? `${rows.length} requests · ` : ""}One action only.
        Unanswered requests expire automatically.
      </p>
      {error && <p role="alert">{error}</p>}
      <div>
        <button disabled={busy} onClick={() => void answer(false)}>
          Deny
        </button>
        <button disabled={busy} onClick={() => void answer(true)}>
          Approve once
        </button>
      </div>
    </section>
  );
}
