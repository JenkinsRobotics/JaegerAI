import { memo } from "react";
import type { ActivityEvent } from "./Activity";
import { InlineActivity } from "./chat/InlineActivity";
import { ErrorBoundary } from "./ErrorBoundary";
import { MessageActions } from "./MessageActions";
import { GatewayMedia } from "./product/GatewayMedia";
import { StudioLiveWorkCard } from "./product/StudioLiveWorkCard";
import { ReplyMarkdown } from "./ReplyMarkdown";
import { useStreamingLeafText, type ActiveStreamTurn, type StudioTurn } from "./studioStreamStore";
import type { State } from "./types";

const ReplyMarkdownLeaf = memo(function ReplyMarkdownLeaf({
  sessionId,
  requestId,
  staticText,
  isLive,
  messageKey,
}: {
  sessionId: string;
  requestId: string;
  staticText: string;
  isLive: boolean;
  messageKey: string;
}) {
  const streamed = useStreamingLeafText(sessionId, requestId, staticText, isLive);
  const text = isLive ? streamed : staticText;
  if (!text) return null;
  return (
    <ErrorBoundary label="Reply markdown" resetKeys={[messageKey]}>
      <ReplyMarkdown text={text} streaming={isLive} messageKey={messageKey} />
    </ErrorBoundary>
  );
});

export const UnifiedExchangeRow = memo(function UnifiedExchangeRow({
  sessionId,
  turn,
  active,
  compact,
  voiceOn,
  isPinned,
  checkpointBusy,
  feed,
  liveState,
  onEdit,
  onTogglePin,
  onRead,
  onDetails,
}: {
  sessionId: string;
  turn?: StudioTurn;
  active?: ActiveStreamTurn;
  compact: boolean;
  voiceOn: boolean;
  isPinned: boolean;
  checkpointBusy: boolean;
  feed: ActivityEvent[];
  liveState?: State;
  onEdit: (text: string) => void;
  onTogglePin: (mid: number) => void;
  onRead?: (text: string) => Promise<unknown>;
  onDetails?: () => void;
}) {
  const isLive = Boolean(active);
  const clientKey = active?.clientKey ?? turn?.clientKey ?? "";
  const requestId = active?.requestId ?? turn?.request_id ?? "";
  const userText = active ? active.user : (turn?.user ?? "");
  const pinId = turn?.user_message_ids?.[0];
  const staticAnswer = turn ? (turn.answer || turn.error || "Turn ended without a spoken reply.") : "";
  const hasAnswer = Boolean(active ? active.answer : staticAnswer);

  return (
    <ErrorBoundary label="Message" resetKeys={[clientKey]}>
      <div
        id={turn && turn.id > 0 ? `studio-turn-${turn.id}` : undefined}
        data-client-key={clientKey}
        className="exchange"
      >
        {userText ? <div className="msg user">{userText}</div> : null}
        {!isLive && turn ? (
          <div className="user-actions">
            <MessageActions text={turn.user} onEdit={() => onEdit(turn.user)} />
            {!compact && pinId ? (
              <button
                className="checkpoint-pin-inline"
                type="button"
                disabled={checkpointBusy}
                aria-label="Pin checkpoint"
                aria-pressed={isPinned}
                title={isPinned ? "Unpin checkpoint" : "Keep this turn as a checkpoint"}
                onClick={() => onTogglePin(pinId)}
              >
                {isPinned ? "★ Kept" : "☆ Keep"}
              </button>
            ) : null}
          </div>
        ) : null}
        {isLive && liveState ? (
          <StudioLiveWorkCard
            state={liveState}
            events={feed}
            requestId={requestId || liveState.current_request}
            hasAnswer={hasAnswer}
            onDetails={onDetails}
          />
        ) : (
          <InlineActivity events={feed} requestId={requestId || undefined} />
        )}
        <div className="msg assistant">
          <ReplyMarkdownLeaf
            key="reply-md"
            sessionId={sessionId}
            requestId={requestId}
            staticText={staticAnswer}
            isLive={isLive}
            messageKey={clientKey}
          />
          {!isLive && turn ? (
            <>
              <GatewayMedia items={turn.media || []} />
              {turn.outcome !== "completed" && <small>{turn.outcome}</small>}
              <MessageActions
                text={turn.answer || turn.error || ""}
                onRead={voiceOn && turn.answer && onRead ? () => onRead(turn.answer) : undefined}
              />
            </>
          ) : null}
        </div>
      </div>
    </ErrorBoundary>
  );
});
