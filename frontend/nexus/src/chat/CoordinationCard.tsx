// Focused Lego component for inline dispatcher coordination stream cards.
// Renders peer_message, peer_reply, and routine_wake rows with a clickable @Bot chip.

import { ArrowUpRight, CornerDownLeft, Webhook, Zap } from 'lucide-react';
import type { CoordinationCardModel } from './coordination-model.ts';
import './coordination-card.css';

export interface CoordinationCardProps {
  messageId: string;
  model: CoordinationCardModel;
  createdAt?: number;
  onOpenBotSession?: (botId: string, targetSessionId?: string) => void;
}

function formatCardTime(ms?: number): string {
  if (!ms) return '';
  try {
    return new Date(ms).toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' });
  } catch {
    return '';
  }
}

export function CoordinationCard({ messageId, model, createdAt, onOpenBotSession }: CoordinationCardProps) {
  const Icon =
    model.kind === 'peer_reply'
      ? CornerDownLeft
      : model.kind === 'routine_wake'
        ? (model.triggerType === 'webhook' ? Webhook : Zap)
        : ArrowUpRight;

  const time = formatCardTime(createdAt);

  return (
    <div
      className="nx-chat-row nx-coord-row"
      data-message-id={messageId}
      data-coordination-kind={model.kind}
      data-coordination-status={model.status}
    >
      <div className={`nx-coord-card nx-coord-status-${model.status}`}>
        <div className="nx-coord-head">
          <span className="nx-coord-icon" aria-hidden="true">
            <Icon size={13} />
          </span>
          <span className="nx-coord-label">{model.label}</span>
          {model.botId && onOpenBotSession ? (
            <button
              type="button"
              className="nx-coord-bot-chip"
              onClick={() => onOpenBotSession(model.botId!, model.targetSessionId ?? undefined)}
              title={`Open @${model.botId} conversation`}
            >
              @{model.botId}
            </button>
          ) : null}
          <span className={`nx-coord-badge nx-coord-badge-${model.status}`}>{model.status}</span>
          {model.hop !== null ? <span className="nx-coord-hop">hop {model.hop}</span> : null}
          {time ? <span className="nx-coord-time">{time}</span> : null}
        </div>
        {model.preview ? <div className="nx-coord-preview">{model.preview}</div> : null}
        {model.hopChain.length > 1 ? (
          <div className="nx-coord-chain">{model.hopChain.join(' → ')}</div>
        ) : null}
      </div>
    </div>
  );
}
