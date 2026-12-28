// Routine, system telemetry, and inter-agent dump isolation for Nexus main chat.
// Spec: JAEGER-UNIFIED-DESIGN-SPEC-AND-MOBILE-FIXES.md §1.5.
// Classifies by metadata first, then legacy text fallback, keeping main chat clean.

export const SYSTEM_SOURCES = new Set<string>([
  'autonomous_briefing',
  'agent_to_agent',
  'bot_dm',
  'delegate_task',
  'subagent_handoff',
  'check_back_result',
  'reactive_worker_settlement',
  'worker_settlement',
  'handoff',
  'handoff.sent',
  'handoff.result',
  'bot_handoff',
  'peer_message',
]);

export const HANDOFF_SOURCES = new Set<string>([
  'agent_to_agent',
  'delegate_task',
  'subagent_handoff',
  'handoff',
  'handoff.sent',
  'handoff.result',
  'bot_handoff',
  'peer_message',
]);

export const LEGACY_TELEMETRY_MARKERS: readonly string[] = [
  'Routing latency of',
  'NOT MEASURABLE',
  'model_risk_cards',
  'Carried-forward health',
  'self_health',
  'gateway_health',
  'droid_status',
  'a2a',
];

export type MessageClassification = 'chat' | 'handoff' | 'alert' | 'system';

export type ClassifiableMessage = {
  role: 'user' | 'assistant';
  content: string;
  metadata?: Record<string, unknown>;
  sessionId?: string | null;
};

function str(v: unknown): string {
  return typeof v === 'string' ? v.trim() : '';
}

export function isJobSessionId(sessionId?: string | null): boolean {
  return typeof sessionId === 'string' && sessionId.startsWith('sess_job_');
}

export function hasLegacyTelemetryDump(content: string): boolean {
  if (!content) return false;
  for (const marker of LEGACY_TELEMETRY_MARKERS) {
    if (content.includes(marker)) return true;
  }
  const lines = content
    .split(/\r?\n/)
    .map((line) => line.trim())
    .filter(Boolean);
  if (lines.length >= 4) {
    let structuredCount = 0;
    for (const line of lines) {
      if (
        /^[{}\[\],]+$/.test(line) ||
        /^"[a-zA-Z0-9_.-]+"\s*:/.test(line) ||
        /^[a-zA-Z0-9_.-]+\s*:\s*.+$/.test(line)
      ) {
        structuredCount++;
      }
    }
    if (structuredCount / lines.length >= 0.75) return true;
  }
  return false;
}

export function isRoutineAlert(metadata?: Record<string, unknown>): boolean {
  if (!metadata) return false;
  if (metadata.alert === true || metadata.needs_attention === true || metadata.needs_action === true) return true;
  const severity = str(metadata.severity).toLowerCase();
  if (severity === 'error' || severity === 'warning' || severity === 'critical') return true;
  const status = str(metadata.status).toLowerCase();
  if (status === 'failed' || status === 'approval_needed' || status === 'needs_action') return true;
  return false;
}

export function classifyMessage(msg: ClassifiableMessage): MessageClassification {
  const meta = msg.metadata;
  const source = str(meta?.source).toLowerCase();
  if (source === 'coordination_stream') return 'chat';
  const hasBgSession = Boolean(str(meta?.background_session_id));
  const msgSessionId = str(meta?.session_id) || msg.sessionId || '';
  const jobSession = isJobSessionId(msgSessionId);

  const isSystemSource =
    SYSTEM_SOURCES.has(source) ||
    hasBgSession ||
    jobSession ||
    meta?.system === true ||
    meta?.routine === true;

  if (isSystemSource) {
    if (isRoutineAlert(meta)) return 'alert';
    if (
      HANDOFF_SOURCES.has(source) &&
      (str(meta?.caller) || str(meta?.recipient) || str(meta?.from_agent) || str(meta?.to_agent) || str(meta?.from_bot) || str(meta?.to_bot) || str(meta?.handoff_id))
    ) {
      return 'handoff';
    }
    return 'system';
  }

  const trimmed = (msg.content || '').trim();
  if (msg.role === 'user' && trimmed.startsWith('[Reactive Worker Settlement')) {
    return 'system';
  }
  if (
    msg.role === 'assistant' &&
    (trimmed.startsWith('**Check-back update (') || /^\*\*@[a-z0-9_.-]+\s+handoff\s+\(/i.test(trimmed))
  ) {
    return 'system';
  }
  if (msg.role === 'assistant' && hasLegacyTelemetryDump(msg.content)) {
    return 'system';
  }

  return 'chat';
}

export function summarizeAlertPill(
  content: string,
  metadata?: Record<string, unknown>
): { status: string; title: string; preview: string } {
  const status = str(metadata?.status) || str(metadata?.severity) || 'Alert';
  const title = str(metadata?.title) || str(metadata?.routine_name) || 'Routine update';
  const lines = content
    .split(/\r?\n/)
    .map((l) => l.trim())
    .filter(Boolean);
  const preview = lines.slice(0, 3).join(' · ').slice(0, 220);
  return { status, title, preview };
}

export function summarizeHandoffPill(
  content: string,
  metadata?: Record<string, unknown>
): { caller: string; recipient: string; status: string; summary: string } {
  const caller = str(metadata?.caller) || str(metadata?.from_agent) || 'Agent';
  const recipient = str(metadata?.recipient) || str(metadata?.to_agent) || 'Jaeger';
  const status = str(metadata?.status) || 'handoff';
  const summary = str(metadata?.title) || content.split(/\r?\n/)[0]?.slice(0, 140) || '';
  return { caller, recipient, status, summary };
}

