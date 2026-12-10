import { useEffect, useState, useSyncExternalStore } from "react";
import { Eye, EyeOff, PanelLeftOpen, Pin, PinOff, Plus, Sparkles, X } from "lucide-react";
import { isLocalProviderOrModel } from "../chatModelGroups";
import {
  HERMES_MAIN_SID,
  hermesChatStore,
  type HermesSessionSlice,
} from "./hermesChatStore";
import { HermesComposer } from "./HermesComposer";
import { HermesSidebar } from "./HermesSidebar";
import { HermesThread } from "./HermesThread";
import "./hermesChat.css";

const EMPTY_SLICE: HermesSessionSlice = {
  sessionId: "",
  title: "New chat",
  loaded: false,
  loading: false,
  messages: [],
  busy: false,
  turnStartedAt: null,
  activeRequestId: "",
  streamingText: "",
  streamingReasoning: "",
  streamingTools: [],
  lastSeq: 0,
  draft: "",
  attachments: [],
  images: [],
  error: "",
  unread: false,
};

const STARTER_GOALS = [
  "Summarize my active tasks & open goals",
  "Check live Gateway & local model status",
  "Plan a modular feature step by step",
];

export function HermesChatView() {
  const snap = useSyncExternalStore(hermesChatStore.subscribe, hermesChatStore.getSnapshot);
  const [sidebarOpen, setSidebarOpen] = useState(() =>
    typeof window !== "undefined" ? window.innerWidth > 820 : true,
  );

  useEffect(() => {
    hermesChatStore.mount();
    return () => {
      hermesChatStore.unmount();
    };
  }, []);

  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.altKey && !e.metaKey && !e.ctrlKey && e.key.toLowerCase() === "n") {
        e.preventDefault();
        void hermesChatStore.createNewChat();
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, []);

  const activeSid = snap.activeSessionId;
  const slice = (activeSid && snap.slices[activeSid]) || EMPTY_SLICE;
  const isPinned = Boolean(activeSid && snap.pinnedIds.includes(activeSid));
  const isLocal = isLocalProviderOrModel(snap.activeProvider, snap.activeModel);

  const visibleMsgCount = snap.hideRoutines
    ? slice.messages.filter((m) => m.source !== "routine" && !m.routineId).length
    : slice.messages.length;

  const isLanding = slice.loaded && visibleMsgCount === 0 && !slice.busy && slice.messages.length === 0;

  const tabTitle = (sid: string): string => {
    if (sid === HERMES_MAIN_SID) return "Jaeger (Main)";
    const fromSession = snap.sessions.find((s) => s.sessionId === sid)?.title;
    const fromSlice = snap.slices[sid]?.title;
    return fromSession || fromSlice || "New chat";
  };

  const handleSelectSession = (sid: string) => {
    void hermesChatStore.selectSession(sid);
    if (typeof window !== "undefined" && window.innerWidth <= 820) {
      setSidebarOpen(false);
    }
  };

  const handleOpenBot = (botId: string) => {
    void hermesChatStore.openBotChat(botId);
    if (typeof window !== "undefined" && window.innerWidth <= 820) {
      setSidebarOpen(false);
    }
  };

  const handleNewChat = () => {
    void hermesChatStore.createNewChat();
    if (typeof window !== "undefined" && window.innerWidth <= 820) {
      setSidebarOpen(false);
    }
  };

  const placeholder =
    activeSid === HERMES_MAIN_SID
      ? "Message Jaeger (Main)…"
      : activeSid.startsWith("sess_bot_")
        ? `Message ${tabTitle(activeSid)}…`
        : "Ask anything, paste code, or drop files…";

  return (
    <div className="hc-root" data-sidebar-open={sidebarOpen ? "true" : "false"} data-testid="hermes-chat-v2">
      {sidebarOpen && (
        <HermesSidebar
          connection={snap.connection}
          sessions={snap.sessions}
          bots={snap.bots}
          slices={snap.slices}
          activeSessionId={activeSid}
          pinnedIds={snap.pinnedIds}
          onNewChat={handleNewChat}
          onSelectSession={handleSelectSession}
          onOpenBot={handleOpenBot}
          onTogglePin={(sid) => hermesChatStore.togglePin(sid)}
          onDeleteSession={(sid) => void hermesChatStore.deleteSession(sid)}
          onCloseSidebar={() => setSidebarOpen(false)}
        />
      )}

      <div className="hc-stage">
        <header className="hc-topbar">
          {!sidebarOpen && (
            <button
              type="button"
              className="hc-icon-btn"
              title="Show sidebar"
              aria-label="Show Chat v2 sidebar"
              onClick={() => setSidebarOpen(true)}
            >
              <PanelLeftOpen size={15} />
            </button>
          )}

          <div className="hc-tabs" role="tablist" aria-label="Open chat tabs">
            {snap.openTabs.map((sid) => {
              const sSlice = snap.slices[sid];
              const isActive = sid === activeSid;
              const isBusy = Boolean(sSlice?.busy);
              const isUnread = Boolean(sSlice?.unread && !isActive);
              return (
                <div
                  key={sid}
                  role="tab"
                  tabIndex={0}
                  aria-selected={isActive}
                  className="hc-tab"
                  data-active={isActive ? "true" : "false"}
                  onClick={() => handleSelectSession(sid)}
                  onKeyDown={(e) => {
                    if (e.key === "Enter" || e.key === " ") {
                      e.preventDefault();
                      handleSelectSession(sid);
                    }
                  }}
                >
                  <span
                    className="hc-row-dot"
                    data-running={isBusy ? "true" : undefined}
                    data-unread={!isBusy && isUnread ? "true" : undefined}
                  />
                  <span className="hc-tab-label">{tabTitle(sid)}</span>
                  {snap.openTabs.length > 1 && (
                    <button
                      type="button"
                      className="hc-tab-close"
                      aria-label={`Close ${tabTitle(sid)}`}
                      onClick={(e) => {
                        e.stopPropagation();
                        hermesChatStore.closeTab(sid);
                      }}
                    >
                      <X size={12} />
                    </button>
                  )}
                </div>
              );
            })}
            <button
              type="button"
              className="hc-icon-btn"
              title="Open new chat tab (Alt+N)"
              aria-label="New chat tab"
              onClick={handleNewChat}
            >
              <Plus size={14} />
            </button>
          </div>

          <div className="hc-topbar-actions">
            <button
              type="button"
              className="hc-pill-toggle"
              aria-pressed={snap.hideRoutines}
              title="Hide or collapse background routine reports in this chat"
              onClick={() => hermesChatStore.toggleHideRoutines()}
            >
              <span style={{ display: "inline-flex", alignItems: "center", gap: 4 }}>
                {snap.hideRoutines ? <EyeOff size={12} /> : <Eye size={12} />}
                {snap.hideRoutines ? "Routines hidden" : "Routines collapsed"}
              </span>
            </button>

            {activeSid && activeSid !== HERMES_MAIN_SID && (
              <button
                type="button"
                className="hc-icon-btn"
                title={isPinned ? "Unpin session" : "Pin session"}
                aria-label={isPinned ? "Unpin session" : "Pin session"}
                onClick={() => hermesChatStore.togglePin(activeSid)}
              >
                {isPinned ? <PinOff size={14} /> : <Pin size={14} />}
              </button>
            )}
          </div>
        </header>

        {isLanding ? (
          <div className="hc-landing">
            <Sparkles size={22} style={{ color: "var(--hc-accent)", opacity: 0.85 }} />
            <h2 className="hc-landing-title">Start with a goal</h2>
            <p className="hc-landing-sub">
              Isolated per-tab sessions · Local & Cloud models · Zero cross-talk
            </p>
            <HermesComposer
              mode="landing"
              placeholder={placeholder}
              draft={slice.draft}
              busy={slice.busy}
              offline={snap.connection === "offline"}
              attachments={slice.attachments}
              images={slice.images}
              models={snap.models}
              activeModel={snap.activeModel}
              activeProvider={snap.activeProvider}
              reasoningEffort={snap.reasoningEffort}
              onDraftChange={(val) => activeSid && hermesChatStore.setDraft(activeSid, val)}
              onAddAttachments={(files) => activeSid && hermesChatStore.addAttachments(activeSid, files)}
              onRemoveAttachment={(i) => activeSid && hermesChatStore.removeAttachment(activeSid, i)}
              onAddImages={(imgs) => activeSid && hermesChatStore.addImages(activeSid, imgs)}
              onRemoveImage={(i) => activeSid && hermesChatStore.removeImage(activeSid, i)}
              onSelectModel={(id) => hermesChatStore.selectModel(id)}
              onRefreshModels={() => hermesChatStore.refreshModels()}
              onSetReasoningEffort={(eff) => void hermesChatStore.setReasoningEffort(eff)}
              onSend={(steer) => activeSid && void hermesChatStore.sendMessage(activeSid, steer)}
              onStop={() => activeSid && void hermesChatStore.stopTurn(activeSid)}
            />
            <div className="hc-composer-chips">
              {STARTER_GOALS.map((goal) => (
                <button
                  key={goal}
                  type="button"
                  className="hc-pill-toggle"
                  onClick={() => activeSid && hermesChatStore.setDraft(activeSid, goal)}
                >
                  {goal}
                </button>
              ))}
            </div>
          </div>
        ) : (
          <>
            <HermesThread
              slice={slice}
              hideRoutines={snap.hideRoutines}
              approvals={snap.approvals}
              onToggleHideRoutines={() => hermesChatStore.toggleHideRoutines()}
              onReusePrompt={(text) => activeSid && hermesChatStore.setDraft(activeSid, text)}
              onRespondApproval={(entry, decision) => void hermesChatStore.respondApproval(entry, decision)}
            />

            {slice.error && (
              <div className="hc-error-bar" role="alert" style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 8 }}>
                <span>{slice.error}</span>
                <button
                  type="button"
                  className="hc-mini-act"
                  aria-label="Dismiss error"
                  onClick={() => activeSid && hermesChatStore.dismissError(activeSid)}
                >
                  <X size={13} />
                </button>
              </div>
            )}

            <HermesComposer
              mode="docked"
              placeholder={placeholder}
              draft={slice.draft}
              busy={slice.busy}
              offline={snap.connection === "offline"}
              attachments={slice.attachments}
              images={slice.images}
              models={snap.models}
              activeModel={snap.activeModel}
              activeProvider={snap.activeProvider}
              reasoningEffort={snap.reasoningEffort}
              onDraftChange={(val) => activeSid && hermesChatStore.setDraft(activeSid, val)}
              onAddAttachments={(files) => activeSid && hermesChatStore.addAttachments(activeSid, files)}
              onRemoveAttachment={(i) => activeSid && hermesChatStore.removeAttachment(activeSid, i)}
              onAddImages={(imgs) => activeSid && hermesChatStore.addImages(activeSid, imgs)}
              onRemoveImage={(i) => activeSid && hermesChatStore.removeImage(activeSid, i)}
              onSelectModel={(id) => hermesChatStore.selectModel(id)}
              onRefreshModels={() => hermesChatStore.refreshModels()}
              onSetReasoningEffort={(eff) => void hermesChatStore.setReasoningEffort(eff)}
              onSend={(steer) => activeSid && void hermesChatStore.sendMessage(activeSid, steer)}
              onStop={() => activeSid && void hermesChatStore.stopTurn(activeSid)}
            />
          </>
        )}

        <footer className="hc-statusbar">
          <span style={{ display: "inline-flex", alignItems: "center", gap: 6 }}>
            <span
              className="hc-row-dot"
              style={{
                background:
                  snap.connection === "ready"
                    ? "var(--hc-green)"
                    : snap.connection === "connecting"
                      ? "var(--hc-amber)"
                      : "var(--hc-red)",
              }}
            />
            <span>
              {snap.connection === "ready"
                ? "Gateway ready"
                : snap.connection === "connecting"
                  ? "Connecting…"
                  : "Gateway offline"}
            </span>
          </span>
          <span style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
            {snap.activeModel ? `${snap.activeModel} · ${isLocal ? "Local" : "Cloud"}` : "No active model"} ·{" "}
            {snap.transport === "ws" ? "WS" : "HTTPS"}
          </span>
        </footer>
      </div>
    </div>
  );
}
