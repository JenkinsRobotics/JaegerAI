import type { ApprovalPart, ChatMessage, MessagePart, QueuedPromptItem } from "@jaeger/ui-protocol";
import type { PrependAnchor, ScrollSnapshot, useStickToBottom } from "@jaeger/ui-kit";
import { ApprovalCard, ErrorBoundary, StreamingMarkdown, ThinkingDisclosure, ToolCallCard } from "@jaeger/ui-kit";
import { useEffect, useLayoutEffect, type Dispatch, type MutableRefObject, type RefObject, type SetStateAction } from "react";
import { ChatComposer, type ChatComposerProps } from "./ChatComposer";
import { ConversationTimeline, type ConversationTopic } from "./ConversationTimeline";
import { DroidPanelView, type DroidPanelViewProps } from "./DroidPanelView";
import { DroidVoice } from "./DroidVoice";
import { ReturnBriefingBanner } from "./ReturnBriefingBanner";

type ActivityPart = Extract<MessagePart, { type: "thinking" | "tool" }>;
function groupChatParts(parts: MessagePart[]) {
  const groups: { start: number; activity?: ActivityPart[] }[] = [];
  parts.forEach((part, start) => {
    if (part.type === "thinking" || part.type === "tool") {
      const previous = groups.at(-1)?.activity;
      if (previous) previous.push(part);
      else groups.push({ start, activity: [part] });
    } else groups.push({ start });
  });
  return groups;
}

export interface ChatTabViewProps {
  baseUrl: string;
  dest: string;
  isChatMounted: boolean;
  activeSessionId: string;
  messages: ChatMessage[];
  runStatus: string;
  sending: boolean;
  historyState: "loading" | "ready" | "reconnecting";
  historyError: string;
  approvalError: string;
  decidingApproval?: string;
  scheduleApprovals?: { sessionId: string; items: ApprovalPart[] };
  handleApproval: (approvalId: string, decision: "approve" | "deny") => Promise<void>;
  olderCursor?: number;
  loadingOlder: boolean;
  loadOlder: (targetId?: number) => Promise<void>;
  loadedTopics: ConversationTopic[];
  visibleTopicId?: number;
  setVisibleTopicId: Dispatch<SetStateAction<number | undefined>>;
  highlightedTopicId?: number;
  jumpToTopic: (id: number) => void;
  resumeTopic: (topic: ConversationTopic) => void;
  jumpToLatest: () => void;
  stick: ReturnType<typeof useStickToBottom>;
  scrollSnapshotsRef: MutableRefObject<Map<string, ScrollSnapshot>>;
  prevTabKeyRef: MutableRefObject<string | null>;
  prependAnchorRef: MutableRefObject<PrependAnchor | null>;
  timelineTarget: MutableRefObject<number | undefined>;
  liveReasoning: boolean;
  liveTools: boolean;
  topicNotice: string;
  queuedPrompts: QueuedPromptItem[];
  promoteQueuedToSteer: (requestId: string) => Promise<void>;
  cancelQueuedPrompt: (requestId: string) => Promise<void>;
  voiceEnabled: string;
  aiName: string;
  onOpenOffice: () => void;
  onOpenApprovals: () => void;
  droidProps: DroidPanelViewProps;
  composerProps: ChatComposerProps;
  composerRef: RefObject<HTMLTextAreaElement | null>;
}

export function ChatTabView({
  baseUrl,
  dest,
  isChatMounted,
  activeSessionId,
  messages,
  runStatus,
  sending,
  historyState,
  historyError,
  approvalError,
  decidingApproval,
  scheduleApprovals,
  handleApproval,
  olderCursor,
  loadingOlder,
  loadOlder,
  loadedTopics,
  visibleTopicId,
  setVisibleTopicId,
  highlightedTopicId,
  jumpToTopic,
  resumeTopic,
  jumpToLatest,
  stick,
  scrollSnapshotsRef,
  prevTabKeyRef,
  prependAnchorRef,
  timelineTarget,
  liveReasoning,
  liveTools,
  topicNotice,
  queuedPrompts,
  promoteQueuedToSteer,
  cancelQueuedPrompt,
  voiceEnabled,
  aiName,
  onOpenOffice,
  onOpenApprovals,
  droidProps,
  composerProps,
}: ChatTabViewProps) {
  const viewportRef = stick.viewportRef;
  const currentTabKey = isChatMounted ? `${activeSessionId || "default"}:${dest}` : null;

  useLayoutEffect(() => {
    if (!currentTabKey) {
      prevTabKeyRef.current = null;
      return;
    }
    const prevKey = prevTabKeyRef.current;
    prevTabKeyRef.current = currentTabKey;
    if (prevKey !== null && prevKey !== currentTabKey) {
      const saved = scrollSnapshotsRef.current.get(currentTabKey);
      if (saved) { stick.restoreScrollSnapshot(saved); return; }
    }
    if (prevKey === null) {
      const saved = scrollSnapshotsRef.current.get(currentTabKey);
      if (saved) stick.restoreScrollSnapshot(saved);
    }
  }, [currentTabKey, stick, prevTabKeyRef, scrollSnapshotsRef]);

  useLayoutEffect(() => {
    if (!isChatMounted || !viewportRef.current) return;
    const viewport = viewportRef.current;
    if (timelineTarget.current !== undefined) {
      const target = viewport.querySelector<HTMLElement>(`[data-history-id="${timelineTarget.current}"]`);
      if (target) {
        const top = target.getBoundingClientRect().top - viewport.getBoundingClientRect().top + viewport.scrollTop;
        stick.restoreScrollSnapshot({ scrollTop: Math.max(0, top - 16), isPinnedToBottom: false });
        target.focus({ preventScroll: true });
        timelineTarget.current = undefined;
        prependAnchorRef.current = null;
        return;
      }
    }
    if (prependAnchorRef.current) {
      stick.restorePrependAnchor(prependAnchorRef.current);
      prependAnchorRef.current = null;
    } else {
      stick.notifyContentAppended();
    }
  }, [messages, isChatMounted, highlightedTopicId, liveReasoning, liveTools, runStatus, stick, viewportRef, prependAnchorRef, timelineTarget]);

  useEffect(() => {
    if (!isChatMounted) return;
    const viewport = viewportRef.current;
    if (!viewport || typeof IntersectionObserver === "undefined") return;
    const intersecting = new Set<number>();
    const observer = new IntersectionObserver(
      (entries) => {
        for (const entry of entries) {
          const id = Number((entry.target as HTMLElement).dataset.historyId);
          if (!Number.isFinite(id)) continue;
          if (entry.isIntersecting) intersecting.add(id);
          else intersecting.delete(id);
        }
        if (intersecting.size > 0) {
          let latest: number | undefined;
          for (const id of intersecting) if (latest === undefined || id > latest) latest = id;
          setVisibleTopicId(latest);
        }
      },
      { root: viewport, rootMargin: "0px 0px -67% 0px", threshold: 0 },
    );
    for (const node of viewport.querySelectorAll<HTMLElement>('article[data-role="user"][data-history-id]')) {
      observer.observe(node);
    }
    return () => observer.disconnect();
  }, [messages, isChatMounted, viewportRef, setVisibleTopicId]);

  const trackVisibleTopic = (viewport: HTMLDivElement) => {
    let current: number | undefined;
    const cutoff = viewport.getBoundingClientRect().top + Math.min(130, viewport.clientHeight / 3);
    for (const message of viewport.querySelectorAll<HTMLElement>('article[data-role="user"][data-history-id]')) {
      const id = Number(message.dataset.historyId);
      if (current === undefined || message.getBoundingClientRect().top <= cutoff) current = id;
      else break;
    }
    setVisibleTopicId(current);
  };

  return (
    <div hidden={!isChatMounted} className={`jg-workspace-split ${dest === "droid" ? "jg-droid-workspace" : "is-drawer-closed"}`}>
      {dest === "droid" && <DroidPanelView {...droidProps} />}
      <div className="jg-chat-with-timeline">
        <ConversationTimeline
          mode="rail"
          baseUrl={baseUrl}
          open={false}
          loadedTopics={loadedTopics}
          visibleTopicId={visibleTopicId}
          busy={loadingOlder}
          onJump={jumpToTopic}
          onResume={resumeTopic}
          onLatest={jumpToLatest}
        />
        <div className="jg-chat-column">
          {dest === "chat" && (
            <ReturnBriefingBanner baseUrl={baseUrl} onOpenOffice={onOpenOffice} onOpenApprovals={onOpenApprovals} />
          )}
          <div
            className="jg-content"
            ref={stick.scrollRef}
            aria-label="Conversation history"
            onScroll={(e) => {
              const el = e.currentTarget;
              if (currentTabKey) scrollSnapshotsRef.current.set(currentTabKey, stick.saveScrollSnapshot());
              if (typeof IntersectionObserver === "undefined") trackVisibleTopic(el);
              if (el.scrollTop <= 72 && !stick.isPinnedToBottom) void loadOlder();
            }}
          >
            <div ref={stick.contentRef}>
              {olderCursor !== undefined && (
                <button type="button" className="jg-btn" disabled={loadingOlder} onClick={() => void loadOlder()}>
                  {loadingOlder ? "Loading earlier messages…" : "Load earlier messages"}
                </button>
              )}
              {historyState !== "ready" && (
                <p role="status">{historyState === "loading" ? "Loading conversation…" : "Reconnecting to Jaeger…"}</p>
              )}
              {historyError && <p role="alert">{historyError}</p>}
              {approvalError && <p role="alert">{approvalError}</p>}
              {scheduleApprovals?.sessionId === activeSessionId && scheduleApprovals.items.map((approval) => (
                <ApprovalCard key={approval.approvalId} approval={approval} onDecision={handleApproval} disabled={decidingApproval !== undefined} />
              ))}
              {messages.length === 0 && historyState === "ready" ? (
                <h2 className="jg-chat-welcome">What’s on your mind?</h2>
              ) : (
                messages.map((m) => {
                  const live = sending && m === messages.at(-1) && m.role === "assistant";
                  let toolBatchStart = m.parts.length;
                  if (live && liveTools) {
                    while (toolBatchStart > 0 && m.parts[toolBatchStart - 1].type === "tool") toolBatchStart--;
                  }
                  const rowKey = m.clientKey ?? m.id;
                  return (
                    <ErrorBoundary key={rowKey} label="Message">
                      <article
                        className="jg-msg"
                        data-role={m.role}
                        data-history-id={m.record_id}
                        data-client-key={rowKey}
                        data-timeline-target={(highlightedTopicId !== undefined && highlightedTopicId === m.record_id) || undefined}
                        tabIndex={m.role === "user" && m.record_id !== undefined ? -1 : undefined}
                      >
                        <div style={{ fontSize: 11, fontWeight: 600, color: "var(--jg-text-muted)", marginBottom: 6 }}>
                          {m.role === "user" ? "You" : "Jaeger"}
                        </div>
                        {groupChatParts(m.parts).map(({ start, activity }, index) => {
                          const part = m.parts[start];
                          if (activity) {
                            const failed = activity.filter((p) => p.type === "tool" && p.status === "failed").length;
                            const following = live && start + activity.length === m.parts.length;
                            return (
                              <details key={index} className="jg-turn-activity" open={(following && (liveReasoning || liveTools)) || undefined}>
                                <summary>{following ? "Working" : "Activity"} · {activity.length} {activity.length === 1 ? "step" : "steps"}{failed ? ` · ${failed} failed` : ""}</summary>
                                {activity.map((item, offset) => item.type === "thinking"
                                  ? <ThinkingDisclosure key={offset} part={item} autoOpen={following && liveReasoning && start + offset === m.parts.length - 1} />
                                  : <ToolCallCard key={offset} part={item} autoOpen={liveTools && live && (start + offset >= toolBatchStart || item.status === "running")} />)}
                              </details>
                            );
                          }
                          if (part.type === "tool" || part.type === "thinking") return null;
                          if (part.type === "approval") return <ApprovalCard key={index} approval={part} onDecision={handleApproval} />;
                          const streaming = m === messages.at(-1) && m.role === "assistant" && runStatus === "running";
                          return <StreamingMarkdown key={index} messageKey={`${rowKey}:${index}`} text={part.text} streaming={streaming} />;
                        })}
                      </article>
                    </ErrorBoundary>
                  );
                })
              )}
            </div>
            {stick.showJumpButton && (
              <button
                type="button"
                className="jg-btn jg-btn-primary"
                style={{ position: "sticky", bottom: 12, float: "right" }}
                onClick={jumpToLatest}
              >
                Jump to Latest
              </button>
            )}
          </div>

          {dest === "droid" && voiceEnabled === "on" && !droidProps.estopActive && (
            <ErrorBoundary label="Droid voice">
              <DroidVoice
                baseUrl={baseUrl}
                aiName={aiName}
                sleeping={droidProps.droidSleeping}
                busy={sending}
                reply={messages.at(-1)?.role === "assistant" ? messages.at(-1)?.content ?? "" : ""}
                replyId={messages.at(-1)?.role === "assistant" ? messages.at(-1)?.id : undefined}
                onCamera={droidProps.setDroidPreview}
                onTranscript={(text) => composerProps.onSend(text)}
                onSleep={droidProps.sleepDroid}
                onWake={droidProps.wakeDroid}
              />
            </ErrorBoundary>
          )}
          {topicNotice && <span role="status" className="jg-muted">{topicNotice}</span>}
          {queuedPrompts.length > 0 && (
            <div className="jg-queue-tray" role="region" aria-label="Queued messages">
              <div className="jg-queue-head">
                <span>Queued ({queuedPrompts.length}) — sends automatically when current turn finishes</span>
              </div>
              <ul className="jg-queue-list">
                {queuedPrompts.map((item) => (
                  <li key={item.request_id} className="jg-queue-item">
                    <span className="jg-queue-text">{item.prompt}</span>
                    <div className="jg-queue-actions">
                      {sending && (
                        <button type="button" className="jg-btn jg-queue-btn" onClick={() => void promoteQueuedToSteer(item.request_id)}>
                          Steer now
                        </button>
                      )}
                      <button
                        type="button"
                        className="jg-btn jg-queue-btn"
                        aria-label={`Remove queued message ${item.prompt.slice(0, 32)}`}
                        onClick={() => void cancelQueuedPrompt(item.request_id)}
                      >
                        ×
                      </button>
                    </div>
                  </li>
                ))}
              </ul>
            </div>
          )}
          <ChatComposer {...composerProps} />
        </div>
      </div>
    </div>
  );
}
