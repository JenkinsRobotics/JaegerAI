import type { MailStewardNativeProxy } from './mail-steward-auth.ts';
import type {
  RequestApprovalChoice,
} from './conversation-types.ts';

/** Options for `createGateway`. Only `url` is part of the fixed contract; the rest tune tests. */
export type GatewayOptions = {
  /** Origin of the gateway, e.g. `http://127.0.0.1:33418`. Default: the page origin, or `http://127.0.0.1:33418` outside a browser. */
  url?: string;
  /** Reconnect with growing delays after a drop. Default: true. */
  reconnect?: boolean;
  /** Delays between reconnect attempts; the last value repeats. Default: 250ms doubling to 8s. */
  reconnectDelaysMs?: number[];
  /** Time a JSON-RPC call may wait for its reply. Default: 15000ms. */
  requestTimeoutMs?: number;
  /** Optional owner bearer token for owner-local bearer-gated routes (e.g. Mail Steward). */
  authToken?: string;
  /** Optional native WKWebView AF_UNIX proxy for Mail Steward routes (no bearer token in JS). */
  mailStewardNativeProxy?: MailStewardNativeProxy;
};

/** A JSON-RPC error object returned by the gateway, carried on `Error`. */
export class GatewayRpcError extends Error {
  readonly code: number | string | undefined;
  readonly fieldPath: string | undefined;
  constructor(message: string, code?: number | string, fieldPath?: string) {
    super(message);
    this.name = 'GatewayRpcError';
    this.code = code;
    this.fieldPath = fieldPath;
  }
}

// ---------------------------------------------------------------------------
// Wire shapes (gateway names). Kept loose: the gateway validates its own contract.
// ---------------------------------------------------------------------------

/** A frame pushed by the gateway with `method: "event"` (`canonical_ws_events.session_event`). */
export type WireEvent = {
  event: string;
  seq: number;
  session_id?: string;
  authority_epoch?: number;
  execution_generation?: number;
  timestamp_ms?: number;
  payload: Record<string, unknown>;
};

/** `StoredMessageRecord` from `session.resume` (`contracts/canonical.py`). */
export type StoredMessage = {
  id: number;
  role: string;
  content: string;
  created_at: number;
  request_id?: string | null;
  metadata?: Record<string, unknown>;
};

/** `PendingPromptEntry` (`contracts/server_requests.py`): an approval or a clarification. */
export type PendingPrompt = {
  kind: 'approval' | 'clarify';
  prompt_id: string;
  session_id: string;
  execution_generation: number;
  created_at?: number;
  approval?: { tool_name?: string; summary?: string; command?: string | null; arguments?: Record<string, unknown>; choices?: RequestApprovalChoice[] } | null;
  clarify?: { question?: string; options?: unknown[]; multi_select?: boolean; allow_freeform?: boolean } | null;
};

/** `SessionSnapshotResult` from `session.create` / `session.resume`. */
export type SessionSnapshot = {
  handle: {
    session_id: string;
    revision?: number;
    execution_generation?: number;
    execution_state?: string;
    title?: string;
    model?: string | null;
  };
  latest_seq: number;
  messages: StoredMessage[];
  queued?: unknown[];
  open_requests?: PendingPrompt[];
};

/** `PromptAdmissionResult` from `prompt.submit`. */
export type PromptAdmission = {
  admitted: boolean;
  session_id: string;
  input_id: string;
  request_id: string;
  execution_generation: number;
  queued?: boolean;
  queue_position?: number;
  replayed?: boolean;
  refusal_reason?: string | null;
};

/** `PromptControlResult` from `prompt.stop`. */
export type PromptControl = { ok: boolean; session_id: string; execution_generation: number; detail?: string };

/** `RequestRespondResult` from `request.respond`. */
export type RequestRespondResult = { ok: boolean; prompt_id: string; status: string };

type JsonRecord = Record<string, unknown>;

function record(value: unknown): JsonRecord {
  return value && typeof value === 'object' && !Array.isArray(value) ? (value as JsonRecord) : {};
}

function str(value: unknown, fallback = ''): string {
  return typeof value === 'string' ? value : typeof value === 'number' && Number.isFinite(value) ? String(value) : fallback;
}

function num(value: unknown, fallback = 0): number {
  return typeof value === 'number' && Number.isFinite(value) ? value : typeof value === 'string' && value.trim() && Number.isFinite(Number(value)) ? Number(value) : fallback;
}

/** Narrow an unknown JSON-RPC result into a `WireEvent`; returns null for anything else. */
export function asWireEvent(params: unknown): WireEvent | null {
  const p = record(params);
  if (typeof p.event !== 'string' || typeof p.seq !== 'number') return null;
  return {
    event: p.event,
    seq: p.seq,
    session_id: typeof p.session_id === 'string' ? p.session_id : undefined,
    authority_epoch: num(p.authority_epoch, 0) || undefined,
    execution_generation: num(p.execution_generation, 0) || undefined,
    timestamp_ms: num(p.timestamp_ms, 0) || undefined,
    payload: record(p.payload),
  };
}

export function asStoredMessage(value: unknown): StoredMessage {
  const m = record(value);
  const metadata = record(m.metadata);
  return {
    id: num(m.id, 0),
    role: str(m.role, 'assistant'),
    content: str(m.content),
    created_at: num(m.created_at, 0),
    request_id: typeof m.request_id === 'string' ? m.request_id : null,
    metadata,
  };
}

export function asPendingPrompt(value: unknown): PendingPrompt | null {
  const p = record(value);
  if (typeof p.prompt_id !== 'string' || !p.prompt_id) return null;
  return {
    kind: p.kind === 'clarify' ? 'clarify' : 'approval',
    prompt_id: p.prompt_id,
    session_id: str(p.session_id),
    execution_generation: num(p.execution_generation, 1),
    created_at: num(p.created_at, 0),
    approval: p.approval ? (record(p.approval) as PendingPrompt['approval']) : null,
    clarify: p.clarify ? (record(p.clarify) as PendingPrompt['clarify']) : null,
  };
}

export function asSessionSnapshot(value: unknown): SessionSnapshot {
  const s = record(value);
  const handle = record(s.handle);
  return {
    handle: {
      session_id: str(handle.session_id),
      revision: num(handle.revision, 0) || undefined,
      execution_generation: num(handle.execution_generation, 0) || undefined,
      execution_state: typeof handle.execution_state === 'string' ? handle.execution_state : undefined,
      title: str(handle.title),
      model: typeof handle.model === 'string' ? handle.model : null,
    },
    latest_seq: num(s.latest_seq, 0),
    messages: Array.isArray(s.messages) ? s.messages.map(asStoredMessage) : [],
    queued: Array.isArray(s.queued) ? s.queued : undefined,
    open_requests: Array.isArray(s.open_requests) ? s.open_requests.map(asPendingPrompt).filter((p): p is PendingPrompt => p !== null) : undefined,
  };
}

export function asPromptAdmission(value: unknown): PromptAdmission {
  const a = record(value);
  return {
    admitted: a.admitted === true,
    session_id: str(a.session_id),
    input_id: str(a.input_id),
    request_id: str(a.request_id),
    execution_generation: num(a.execution_generation, 0),
    queued: a.queued === true,
    queue_position: num(a.queue_position, 0),
    replayed: a.replayed === true,
    refusal_reason: typeof a.refusal_reason === 'string' ? a.refusal_reason : null,
  };
}

export function asPromptControl(value: unknown): PromptControl {
  const p = record(value);
  return {
    ok: p.ok === true,
    session_id: str(p.session_id),
    execution_generation: num(p.execution_generation, 0),
    detail: str(p.detail) || undefined,
  };
}

export function asRequestRespondResult(value: unknown): RequestRespondResult {
  const r = record(value);
  return { ok: r.ok === true, prompt_id: str(r.prompt_id), status: str(r.status) };
}
