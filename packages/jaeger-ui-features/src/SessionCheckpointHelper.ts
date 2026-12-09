import type { ChatMessage, MessagePart, SessionSummary } from "@jaeger/ui-protocol";

export interface HistoryPage {
  messages: Array<{
    id: number;
    session_id?: string;
    role: "user" | "assistant" | "system";
    content: string;
    created_at: number;
    metadata?: { request_id?: string; presentation?: MessagePart[]; job_id?: string; background_session_id?: string };
  }>;
  has_older: boolean;
  after_seq: number;
}

export function transcriptMessages(sessionId: string, page: HistoryPage): ChatMessage[] {
  return page.messages.map((row) => {
    const requestId = row.metadata?.request_id;
    const prefix = row.role === "user" ? "opt" : "asst";
    const clientPrefix = row.role === "user" ? "cli" : "asst";
    return {
      id: requestId ? `${prefix}_${requestId}` : `hist_${row.id}`,
      clientKey: requestId ? `${clientPrefix}_${requestId}` : `hist_${row.id}`,
      session_id: row.session_id ?? sessionId,
      role: row.role,
      content: row.content,
      parts:
        row.role === "assistant" && row.metadata?.presentation?.length
          ? row.metadata.presentation
          : row.content
            ? [{ type: "text", text: row.content }]
            : [],
      created_at: row.created_at,
      request_id: requestId,
      record_id: row.id,
      background: Boolean(row.metadata?.job_id && row.metadata?.background_session_id),
    };
  });
}

export function createSessionCheckpointHelper(baseUrl: string) {
  return {
    async listSessions(signal?: AbortSignal): Promise<SessionSummary[]> {
      const r = await fetch(`${baseUrl}/v1/sessions`, signal ? { signal } : undefined);
      if (!r.ok) return [];
      const data = (await r.json().catch(() => ({}))) as { sessions?: SessionSummary[] };
      return Array.isArray(data.sessions) ? data.sessions : [];
    },
    async createSession(): Promise<SessionSummary | null> {
      const r = await fetch(`${baseUrl}/v1/chat/session`, { method: "POST" });
      if (!r.ok) return null;
      const data = (await r.json().catch(() => ({}))) as { session?: SessionSummary };
      return data.session ?? null;
    },
    async renameSession(sessionId: string, title: string): Promise<boolean> {
      const r = await fetch(`${baseUrl}/v1/sessions/${encodeURIComponent(sessionId)}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ title }),
      });
      return r.ok;
    },
    async deleteSession(sessionId: string): Promise<boolean> {
      const r = await fetch(`${baseUrl}/v1/sessions/${encodeURIComponent(sessionId)}`, { method: "DELETE" });
      return r.ok;
    },
  };
}
