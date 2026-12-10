import { useEffect, useState } from "react";
import type { ApprovalDecision, PendingPromptEntry } from "@jaeger/ui-protocol";
import { api } from "../api";
import { studioWsBridge } from "../canonical/studioWsBridge";
import { isStudioCanonicalWsEnabled } from "../canonical/wsTransportFlag";

type Request = {
  id: string;
  operation: string;
  skill: string;
  summary: string;
  tier: string;
  expires_at: number;
  allow_always?: boolean;
};

function canonicalToRequest(entry: PendingPromptEntry): Request {
  const approval = entry.approval;
  const toolName = approval?.tool_name || "tool";
  const summaryParts = [approval?.summary || ""];
  if (approval?.command) summaryParts.push(`Command: ${approval.command}`);
  return {
    id: entry.prompt_id,
    operation: toolName,
    skill: entry.session_id,
    summary: summaryParts.filter(Boolean).join("\n") || "This tool requests approval to continue.",
    tier: "gateway",
    expires_at: 0,
    allow_always: (approval?.choices ?? []).includes("allow_always"),
  };
}

export function ApprovalRequests({ sessionId }: { sessionId?: string } = {}) {
  const wsMode = isStudioCanonicalWsEnabled();
  const [rows, setRows] = useState<Request[]>(() =>
    wsMode ? studioWsBridge.getPendingApprovals(sessionId).map(canonicalToRequest) : [],
  );
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (wsMode) {
      const sync = () => {
        setRows(studioWsBridge.getPendingApprovals(sessionId).map(canonicalToRequest));
      };
      sync();
      return studioWsBridge.subscribeApprovals(sync);
    }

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
  }, [sessionId, wsMode]);

  const row = rows[0];
  if (!row) return null;

  async function answer(approved: boolean, always = false) {
    setBusy(true);
    try {
      if (wsMode) {
        const decision: ApprovalDecision = approved ? (always ? "allow_always" : "approve") : "deny";
        await studioWsBridge.respondApproval(row.id, decision);
      } else {
        await api("/api/permissions/answer", { id: row.id, approved, always });
      }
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
      data-testid="studio-approval-dialog"
      data-prompt-id={row.id}
    >
      <h2>Allow this action?</h2>
      <p>
        <strong>
          {row.skill} · {row.operation}
        </strong>
      </p>
      <pre>{row.summary || "This tool requests an external action."}</pre>
      <p className="muted">
        {rows.length > 1 ? `${rows.length} requests · ` : ""}
        {row.allow_always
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
        {row.allow_always && (
          <button disabled={busy} onClick={() => void answer(true, true)}>
            Always allow this rule
          </button>
        )}
      </div>
    </section>
  );
}
