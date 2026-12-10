import { useCallback, useLayoutEffect, useMemo, useRef, type MutableRefObject } from "react";
import { flushSync } from "react-dom";
import type { PromptAttachment } from "@jaeger/ui-protocol";
import type { ActivityEvent } from "./Activity";
import { api } from "./api";
import { studioWsBridge } from "./canonical/studioWsBridge";
import { isStudioCanonicalWsEnabled } from "./canonical/wsTransportFlag";
import { ChatWelcome } from "./chat/ChatWelcome";
import { Composer, type DraftImage } from "./chat/Composer";
import { LiveWork } from "./chat/LiveWork";
import { MainChatPreview, type MainChatMessage } from "./chat/MainChatPreview";
import { ChatTabs } from "./ChatTabs";
import { CommandResult } from "./commands/CommandResult";
import type { ConversationSummary } from "./ConversationHistory";
import { GatewayBrowser } from "./product/GatewayBrowser";
import { StudioLiveWorkCard } from "./product/StudioLiveWorkCard";
import { StudioTopicRail, type StudioCheckpoint } from "./product/StudioTopicRail";
import { BOT_DM_PREFIX, MAIN_CHAT_KEY, type BotContact } from "./product/UnifiedChatSidebar";
import {
  getOrCreateSlice,
  saveScrollForSession,
  setDraftForSession,
  setEarlierShownForSession,
  type ActiveStreamTurn,
  type StudioTurn,
} from "./studioStreamStore";
import type { Settings, State } from "./types";
import { UnifiedExchangeRow } from "./UnifiedExchangeRow";
import type { UseStickToBottomResult } from "./useStickToBottom";

const EMPTY_FEED: ActivityEvent[] = [];

export function StudioChatPane({
  compact,
  currentSession,
  showingMainPreview,
  mainPreview,
  setMainPreview,
  allClosed,
  tabs,
  conversations,
  chatBusy,
  streamingSessions,
  openMainChat,
  changeChat,
  closeTab,
  selectedBot,
  state,
  settings,
  act,
  history,
  activeTurn,
  feed,
  feedByRequest,
  foldTurnId,
  earlierShown,
  checkpoints,
  pinnedIds,
  handleEditTurn,
  handleTogglePin,
  handleReadTurn,
  handleShowActivityDetails,
  stick,
  commands,
  updateQueue,
  draft,
  setDraft,
  editing,
  setEditing,
  images,
  changeImages,
  attachments,
  changeAttachments,
  suggestion,
  predictions,
  setPredictions,
  chatMenu,
  setChatMenu,
  sending,
  send,
  setSettings,
  setState,
  openMain,
  setPage,
  setError,
}: {
  compact: boolean;
  currentSession: string;
  showingMainPreview: boolean;
  mainPreview?: { messages: MainChatMessage[]; draft: string };
  setMainPreview: React.Dispatch<React.SetStateAction<{ messages: MainChatMessage[]; draft: string } | undefined>>;
  allClosed: boolean;
  tabs: string[];
  conversations: ConversationSummary[];
  chatBusy: boolean;
  streamingSessions: ReadonlySet<string>;
  openMainChat: (stayInView?: boolean) => Promise<void>;
  changeChat: (session?: string) => Promise<void>;
  closeTab: (id: string) => void;
  selectedBot?: BotContact;
  state: State;
  settings: Settings | null;
  act: (fn: () => Promise<unknown>, message?: string) => Promise<void>;
  history: StudioTurn[];
  activeTurn: ActiveStreamTurn | null;
  feed: ActivityEvent[];
  feedByRequest: Map<string, ActivityEvent[]>;
  foldTurnId: number;
  earlierShown: number;
  checkpoints: { current: StudioCheckpoint[]; busy: boolean; change: (action: "pin" | "refresh", mid?: number) => Promise<void> };
  pinnedIds: Set<number>;
  handleEditTurn: (text: string) => void;
  handleTogglePin: (mid: number) => void;
  handleReadTurn: (text: string) => Promise<unknown>;
  handleShowActivityDetails: () => void;
  stick: UseStickToBottomResult;
  commands: {
    hiddenBefore: number;
    result: React.ComponentProps<typeof CommandResult>["result"];
    busy: boolean;
    busyMode: "queue" | "steer";
    recall: (dir: -1 | 1, draft: string) => string;
    action: React.ComponentProps<typeof CommandResult>["onAction"];
    dismiss: () => void;
  };
  updateQueue: (id: string, action: string, text?: string) => Promise<void>;
  draft: string;
  setDraft: (text: string) => void;
  editing: boolean;
  setEditing: (editing: boolean) => void;
  images: DraftImage[];
  changeImages: (session: string, update: (current: DraftImage[]) => DraftImage[]) => void;
  attachments: PromptAttachment[];
  changeAttachments: (session: string, update: (current: PromptAttachment[]) => PromptAttachment[]) => void;
  suggestion: string;
  predictions: boolean;
  setPredictions: (next: boolean) => void;
  chatMenu: React.ComponentProps<typeof Composer>["menu"];
  setChatMenu: React.ComponentProps<typeof Composer>["setMenu"];
  sending: boolean;
  send: (steer?: boolean) => void;
  setSettings: (next: Settings) => void;
  setState: (next: State) => void;
  openMain: (page: string) => void;
  setPage: (page: string) => void;
  setError: (err: string) => void;
}) {
  const liveStartRef = useRef<HTMLDivElement>(null);
  const scrolledFoldRef = useRef<string>("");
  const setLiveContentRef = useCallback((node: HTMLDivElement | null) => {
    (liveStartRef as MutableRefObject<HTMLDivElement | null>).current = node;
    stick.contentRef(node);
  }, [stick.contentRef]);

  useLayoutEffect(() => {
    if (!currentSession) return;
    const slice = getOrCreateSlice(currentSession);
    const hasLiveTurns = slice.turns.some(t => t.id > slice.foldTurnId);
    if (!hasLiveTurns && !slice.activeTurn && slice.foldTurnId > 0 && scrolledFoldRef.current !== currentSession) {
      scrolledFoldRef.current = currentSession;
      stick.restoreScrollSnapshot({ scrollTop: 0, isPinnedToBottom: false });
    } else {
      stick.restoreScrollSnapshot(slice.scroll);
    }
    return () => {
      saveScrollForSession(currentSession, stick.saveScrollSnapshot());
    };
  }, [currentSession, stick.restoreScrollSnapshot, stick.saveScrollSnapshot]);

  const visibleTurns = useMemo(
    () => history.filter(t => t.id <= 0 || t.id > commands.hiddenBefore),
    [history, commands.hiddenBefore],
  );
  const earlierTurns = useMemo(
    () => (foldTurnId > 0 ? visibleTurns.filter(t => t.id > 0 && t.id <= foldTurnId) : []),
    [visibleTurns, foldTurnId],
  );
  const currentTurns = useMemo(
    () => (foldTurnId > 0 ? visibleTurns.filter(t => t.id <= 0 || t.id > foldTurnId) : visibleTurns),
    [visibleTurns, foldTurnId],
  );
  const shownEarlier = useMemo(
    () => (earlierShown > 0 ? earlierTurns.slice(-earlierShown) : []),
    [earlierTurns, earlierShown],
  );
  const hiddenEarlierCount = Math.max(0, earlierTurns.length - shownEarlier.length);

  type RenderItem =
    | { kind: "turn"; turn: StudioTurn; clientKey: string }
    | { kind: "live"; active: ActiveStreamTurn; clientKey: string };

  const currentItems = useMemo<RenderItem[]>(() => {
    const items: RenderItem[] = currentTurns.map(turn => ({
      kind: "turn",
      turn,
      clientKey: turn.clientKey,
    }));
    if (activeTurn && !currentTurns.some(t => t.request_id && t.request_id === activeTurn.requestId)) {
      items.push({ kind: "live", active: activeTurn, clientKey: activeTurn.clientKey });
    }
    return items;
  }, [currentTurns, activeTurn]);

  const handleRevealTurn = useCallback((turnId: number) => {
    const idx = earlierTurns.findIndex(turn => turn.id === turnId);
    if (idx >= 0) {
      flushSync(() => setEarlierShownForSession(currentSession, count => Math.max(count, earlierTurns.length - idx)));
    }
  }, [earlierTurns, currentSession]);

  const handleBeforeRailJump = useCallback(() => {
    stick.unpin();
  }, [stick.unpin]);

  if (showingMainPreview && mainPreview) {
    return (
      <>
        {!compact && (
          <ChatTabs
            open={tabs.includes(MAIN_CHAT_KEY) ? tabs : [...tabs, MAIN_CHAT_KEY]}
            conversations={conversations}
            selected={MAIN_CHAT_KEY}
            busy={chatBusy}
            streamingIds={streamingSessions}
            onSelect={() => {}}
            onClose={closeTab}
            onNew={() => {}}
          />
        )}
        <MainChatPreview
          messages={mainPreview.messages}
          draft={mainPreview.draft}
          onDraft={nextDraft => {
            setDraftForSession(MAIN_CHAT_KEY, nextDraft);
            setMainPreview(current => current && { ...current, draft: nextDraft });
          }}
        />
      </>
    );
  }

  if (!compact && allClosed) {
    return (
      <div className="empty">
        <h2>No chats open</h2>
        <p>Open a saved conversation from the left sidebar.</p>
        <button type="button" onClick={() => void openMainChat(true)}>Open Main Chat</button>
      </div>
    );
  }

  const voiceOn = Boolean(state.voice);

  return (
    <>
      <GatewayBrowser key={currentSession} session={currentSession} />
      {compact ? null : (
        <ChatTabs
          open={tabs}
          conversations={conversations}
          selected={currentSession}
          busy={chatBusy}
          streamingIds={streamingSessions}
          onSelect={id => { if (id !== currentSession) void (id === MAIN_CHAT_KEY ? openMainChat(true) : changeChat(id)); }}
          onClose={closeTab}
          onNew={() => void changeChat()}
        />
      )}
      <section className="card conversation" data-chat-session={currentSession || undefined}>
        <div className="conversation-actions">
          {selectedBot && (
            <div className="dim" role="status" aria-label={`${selectedBot.name} work status`}>
              {selectedBot.name} · {selectedBot.presence === "working" ? "Working" : selectedBot.presence === "waiting" ? "Waiting on you" : "Idle"}
              {selectedBot.presence !== "idle" && selectedBot.status_line ? ` · ${selectedBot.status_line}` : ""}
            </div>
          )}
          {state.status === "stopped" && <button onClick={() => void act(() => api("/api/start", {}))}>Start agent</button>}
        </div>
        <div className="studio-log-viewport">
          {!compact && (
            <StudioTopicRail
              history={history}
              hiddenBefore={commands.hiddenBefore}
              checkpoints={checkpoints.current}
              syncing={checkpoints.busy}
              list={stick.viewportRef}
              onRevealTurn={handleRevealTurn}
              onBeforeJump={handleBeforeRailJump}
              onTogglePin={handleTogglePin}
              onRefresh={() => void checkpoints.change("refresh")}
            />
          )}
          <div className="messages" ref={stick.scrollRef} role="log" aria-label="Conversation">
            {hiddenEarlierCount > 0 ? (
              <div style={{ textAlign: "center", padding: "8px 0 6px" }}>
                <button
                  type="button"
                  onClick={() => {
                    const anchor = stick.capturePrependAnchor();
                    flushSync(() => setEarlierShownForSession(currentSession, n => Math.min(earlierTurns.length, n + 20)));
                    stick.restorePrependAnchor(anchor);
                  }}
                  style={{
                    fontSize: 11.5,
                    padding: "5px 12px",
                    borderRadius: 999,
                    border: "1px solid var(--aether-color-border-subtle, rgba(255,255,255,0.14))",
                    background: "transparent",
                    color: "var(--aether-color-text-dim)",
                    cursor: "pointer",
                  }}
                >
                  ↑ Show earlier history ({hiddenEarlierCount} {hiddenEarlierCount === 1 ? "turn" : "turns"})
                </button>
              </div>
            ) : null}
            {shownEarlier.map(t => {
              const pinId = t.user_message_ids?.[0];
              return (
                <UnifiedExchangeRow
                  key={t.clientKey}
                  sessionId={currentSession}
                  turn={t}
                  compact={compact}
                  voiceOn={voiceOn}
                  isPinned={Boolean(pinId && pinnedIds.has(pinId))}
                  checkpointBusy={checkpoints.busy}
                  feed={(t.request_id && feedByRequest.get(t.request_id)) || EMPTY_FEED}
                  onEdit={handleEditTurn}
                  onTogglePin={handleTogglePin}
                  onRead={handleReadTurn}
                />
              );
            })}
            <div
              ref={setLiveContentRef}
              className="live-session-fold"
              style={{
                minHeight: shownEarlier.length ? "100%" : undefined,
                display: "flex",
                flexDirection: "column",
                justifyContent: currentTurns.length === 0 && !activeTurn ? "space-between" : "flex-start",
              }}
            >
              {currentTurns.length === 0 && !activeTurn ? <ChatWelcome key="__welcome__" /> : null}
              {currentItems.map(item =>
                item.kind === "turn" ? (
                  <UnifiedExchangeRow
                    key={item.clientKey}
                    sessionId={currentSession}
                    turn={item.turn}
                    compact={compact}
                    voiceOn={voiceOn}
                    isPinned={Boolean(item.turn.user_message_ids?.[0] && pinnedIds.has(item.turn.user_message_ids[0]))}
                    checkpointBusy={checkpoints.busy}
                    feed={(item.turn.request_id && feedByRequest.get(item.turn.request_id)) || EMPTY_FEED}
                    onEdit={handleEditTurn}
                    onTogglePin={handleTogglePin}
                    onRead={handleReadTurn}
                  />
                ) : (
                  <UnifiedExchangeRow
                    key={item.clientKey}
                    sessionId={currentSession}
                    active={item.active}
                    compact={compact}
                    voiceOn={voiceOn}
                    isPinned={false}
                    checkpointBusy={checkpoints.busy}
                    feed={feed}
                    liveState={state}
                    onEdit={handleEditTurn}
                    onTogglePin={handleTogglePin}
                    onDetails={handleShowActivityDetails}
                  />
                ),
              )}
              {!activeTurn &&
                currentSession === state.session &&
                state.status === "working" &&
                state.current_request &&
                !history.some(t => t.request_id === state.current_request) && (
                <div className="exchange">
                  <div className="msg assistant">
                    <StudioLiveWorkCard
                      state={state}
                      events={feed}
                      requestId={state.current_request}
                      hasAnswer={false}
                      onDetails={handleShowActivityDetails}
                    />
                  </div>
                </div>
              )}
            </div>
          </div>
          {stick.showJumpButton && (shownEarlier.length > 0 || currentItems.length > 0) && (
            <button
              type="button"
              className="jump-to-latest"
              onClick={() => stick.scrollToBottom()}
            >
              ↓ Jump to latest
            </button>
          )}
        </div>
        <CommandResult result={commands.result} busy={commands.busy} onAction={commands.action} onClose={commands.dismiss} />
        <LiveWork state={state} events={feed} onQueue={updateQueue} onDetails={handleShowActivityDetails} />
        <Composer
          draft={draft}
          setDraft={setDraft}
          editing={editing}
          cancelEdit={() => { setEditing(false); setDraft(""); }}
          key={currentSession || "__boot__"}
          targetLabel={selectedBot?.name}
          images={images}
          onImages={update => changeImages(currentSession || "__boot__", update)}
          attachments={isStudioCanonicalWsEnabled() ? attachments : undefined}
          onAttachments={isStudioCanonicalWsEnabled() ? (update => changeAttachments(currentSession || "__boot__", update)) : undefined}
          suggestion={suggestion}
          predictions={predictions}
          togglePredictions={() => { localStorage.setItem("jaeger.webui.predictions", predictions ? "off" : "on"); setPredictions(!predictions); }}
          state={state}
          settings={settings}
          menu={chatMenu}
          setMenu={setChatMenu}
          busy={chatBusy}
          sending={sending}
          send={send}
          commandBusy={commands.busy}
          busyMode={commands.busyMode}
          recall={commands.recall}
          stop={() => void act(async () => {
            if (isStudioCanonicalWsEnabled()) {
              if (currentSession.startsWith("gateway-") && !currentSession.startsWith(BOT_DM_PREFIX)) {
                await studioWsBridge.stopTurn(currentSession);
              }
              return;
            }
            await api("/api/stop", {});
          })}
          onSaved={(next, current) => { setSettings(next); setState(current); }}
          onPage={id => { if (compact) openMain(id); else { location.hash = id; setPage(id); } }}
          onError={setError}
        />
      </section>
    </>
  );
}
