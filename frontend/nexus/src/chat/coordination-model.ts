// Pure parser for inline dispatcher coordination_stream cards.
// Spec: ~/Documents/Jaeger-Handoffs/dispatcher-stream-2026-12-28/SPEC.md.

export type CoordinationKind = 'peer_message' | 'peer_reply' | 'routine_wake';
export type CoordinationStatus = 'queued' | 'completed' | 'failed';

export type CoordinationCardModel = {
  kind: CoordinationKind;
  label: string;
  status: CoordinationStatus;
  botId: string | null;
  targetSessionId: string | null;
  preview: string;
  hop: number | null;
  hopChain: string[];
  chainId: string | null;
  routineId: string | null;
  triggerType: string | null;
};

function str(v: unknown): string {
  return typeof v === 'string' ? v.trim() : '';
}

function normalizeStatus(v: unknown): CoordinationStatus {
  const s = str(v).toLowerCase();
  if (s === 'failed' || s === 'error') return 'failed';
  if (s === 'queued' || s === 'pending' || s === 'running') return 'queued';
  return 'completed';
}

export function isCoordinationStreamMetadata(metadata?: Record<string, unknown>): boolean {
  return str(metadata?.source).toLowerCase() === 'coordination_stream';
}

export function parseCoordinationMetadata(
  metadata?: Record<string, unknown>,
  fallbackContent = '',
): CoordinationCardModel | null {
  if (!isCoordinationStreamMetadata(metadata) || !metadata) return null;

  const rawKind = str(metadata.kind).toLowerCase();
  const kind: CoordinationKind =
    rawKind === 'peer_reply'
      ? 'peer_reply'
      : rawKind === 'routine_wake'
        ? 'routine_wake'
        : 'peer_message';

  const fromBot = str(metadata.from_bot);
  const toBot = str(metadata.to_bot);
  const routineName = str(metadata.routine_name);
  const triggerType = str(metadata.trigger_type).toLowerCase() || null;

  let label = '';
  let botId: string | null = null;
  if (kind === 'peer_message') {
    botId = toBot || fromBot || null;
    label = botId ? `Messaged @${botId}` : 'Messaged peer';
  } else if (kind === 'peer_reply') {
    botId = fromBot || toBot || null;
    label = botId ? `Reply from @${botId}` : 'Reply from peer';
  } else {
    botId = toBot || fromBot || null;
    const prefix = triggerType === 'webhook' ? 'Webhook' : 'Event';
    const contentTitle = str(fallbackContent);
    const formatted = /^(Webhook|Event)\s*·\s*.+/i.test(contentTitle);
    if (routineName) {
      label = `${prefix} · ${routineName}`;
    } else if (formatted) {
      label = contentTitle;
    } else if (contentTitle && contentTitle !== str(metadata.preview)) {
      label = `${prefix} · ${contentTitle}`;
    } else {
      label = `${prefix} · ${str(metadata.routine_id) || 'Routine'}`;
    }
  }

  const explicitTarget = str(metadata.target_session_id);
  const targetSessionId = explicitTarget || null;
  const preview = str(metadata.preview) || str(fallbackContent);
  const hop = typeof metadata.hop === 'number' && Number.isFinite(metadata.hop) ? metadata.hop : null;
  const hopChain = Array.isArray(metadata.hop_chain)
    ? metadata.hop_chain.map((x) => str(x)).filter(Boolean)
    : [];

  return {
    kind,
    label,
    status: normalizeStatus(metadata.status),
    botId,
    targetSessionId,
    preview,
    hop,
    hopChain,
    chainId: str(metadata.chain_id) || null,
    routineId: str(metadata.routine_id) || null,
    triggerType,
  };
}
