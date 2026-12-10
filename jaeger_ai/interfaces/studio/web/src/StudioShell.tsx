import type { ReactNode } from "react";
import { AgentIcon } from "./AgentIcon";
import { AgentMenu } from "./AgentMenu";
import { AppShell, Row, type ShellMenu } from "./app-shell/AppShell";
import { isStudioCanonicalWsEnabled } from "./canonical/wsTransportFlag";
import { ContextMenu, ContextRing, contextUsed } from "./ContextMenu";
import { ErrorBoundary } from "./ErrorBoundary";
import { sections as buildSections } from "./navigation";
import { TITLES } from "./operator-pages/catalog";
import { productTitles } from "./product/registry";
import { UnifiedChatSidebar } from "./product/UnifiedChatSidebar";
import { ApprovalRequests } from "./settings/ApprovalRequests";
import { getOrCreateSlice } from "./studioStreamStore";
import type { Settings, State } from "./types";
import type { StudioSessionController } from "./useStudioSession";
import "./workspacePages.css";

export function StudioShell({
  compact,
  session,
  children,
}: {
  compact: boolean;
  session: StudioSessionController;
  children: ReactNode;
}) {
  const {
    route, page, setPage, state, setState, settings, setSettings,
    currentSession, draft, conversations, setConversations, bots,
    changingChat, showingMainPreview, chatBusy, streamingSessions,
    avatarShown, toggleAvatar, activityVisible, toggleActivity, trayOpen, toggleTray, workspaceVisible, toggleWorkspace,
    notice, setNotice, error, setError, chatTitle, chatKind, tabs, closeAllTabs, allClosed,
    changeChat, openMainChat, openBotDm, freshTopic, openMain,
  } = session;

  const sections = buildSections((close, floating) => (
    <UnifiedChatSidebar
      conversations={conversations}
      bots={bots}
      selected={allClosed && !compact ? undefined : currentSession}
      hasDraft={id => Boolean((id === currentSession ? draft : getOrCreateSlice(id).draft)?.trim() || getOrCreateSlice(id).images.length || getOrCreateSlice(id).attachments.length)}
      busy={chatBusy}
      streamingIds={streamingSessions}
      ready={state.ready}
      floating={floating}
      onChanged={setConversations}
      onOpenMain={() => { close(); void openMainChat(); }}
      onOpenBot={botId => { close(); void openBotDm(botId); }}
      onFreshTopic={freshTopic}
      onSelect={id => { close(); if (!compact) { location.hash = "chat"; setPage("chat"); } void changeChat(id); }}
      onNew={() => { close(); if (!compact) { location.hash = "chat"; setPage("chat"); } void changeChat(); }}
      onClose={close}
    />
  ));

  const sectionId = sections.find(section => section.items.some(item => item.id === route))?.id;
  const brand = { name: "Jaeger", suffix: "AI", mark: `/api/identity/app.png?icon=${settings?.appearance.app_icon || "legacy"}` };
  const newChat = () => { void changeChat(); };
  const visit = (id: string) => { if (compact) openMain(id); else { location.hash = id; setPage(id); } };

  const applySavedState = (next: Settings, current?: State) => {
    setSettings(next);
    if (!current) return;
    setState(
      isStudioCanonicalWsEnabled()
        ? {
            ...current,
            ready: state.ready,
            status: state.status,
            session: state.session || current.session,
            model: current.model || state.model,
          }
        : current,
    );
  };

  const menus: ShellMenu[] = [
    {
      id: "context",
      label: "Context",
      icon: <ContextRing used={contextUsed(state, settings)} />,
      content: close => settings
        ? (
          <ContextMenu
            state={state}
            settings={settings}
            busy={chatBusy}
            onSaved={(next, current) => applySavedState(next, current)}
            onNewChat={() => { close(); visit("chat"); newChat(); }}
            onTasks={() => { close(); visit("tasks"); }}
          />
        )
        : <div className="nx-pop-head">Loading…</div>,
    },
    {
      id: "avatar-menu",
      label: state.robot_name || "Agent",
      icon: <AgentIcon name={state.robot_name || "Agent"} avatar={settings?.avatar} pack={settings?.appearance.agent_icon_pack} />,
      content: () => settings
        ? <AgentMenu state={state} settings={settings} onSaved={(next, current) => applySavedState(next, current)} />
        : <div className="nx-pop-head">Loading…</div>,
    },
  ];

  if (compact) {
    return (
      <AppShell
        id="jaeger-agent-chat"
        brand={brand}
        sections={sections}
        menus={menus}
        current="chat"
        defaultDocked={false}
        categoryClick="panel"
        onSelect={id => { if (id !== "chat") openMain(id); }}
        header={{
          newLabel: "New chat",
          onNew: newChat,
          title: (
            <>
              <span className="chat-title" title={chatTitle}>{chatTitle}</span>
              <span className="chat-mode-pill" data-kind={chatKind}>{chatKind === "main" ? "Main" : chatKind === "bot" ? "Agent DM" : "Focus"}</span>
              <span className="chat-status" role="status"><i data-ready={state.ready} />{state.status}</span>
            </>
          ),
        }}
      >
        <div className="operator-page quick-chat">
          {page !== "chat-v2" && <ApprovalRequests sessionId={currentSession} />}
          {(error || state.error) && <div className="banner error" role="alert">{error || state.error}</div>}
          <div className="page-body chat-body">
            <ErrorBoundary label="Quick chat" resetKeys={[currentSession]}>{children}</ErrorBoundary>
          </div>
        </div>
      </AppShell>
    );
  }

  return (
    <AppShell
      id="jaeger-agent"
      brand={brand}
      sections={sections}
      current={route}
      onSelect={(id) => { location.hash = id; setPage(id); }}
      header={{
        newLabel: "New chat or view",
        newMenu: close => (
          <>
            <Row item={{ id: "main-chat", label: "Jaeger (Main)", icon: "chat", onSelect: () => { close(); void openMainChat(); } }} />
            <Row item={{ id: "new-chat", label: "New focus chat", icon: "edit", onSelect: () => { close(); location.hash = "chat"; setPage("chat"); newChat(); } }} />
            {!!tabs.length && (
              <Row
                item={{
                  id: "close-chat-tabs",
                  label: "Close all chat tabs",
                  icon: "close",
                  disabled: changingChat || showingMainPreview,
                  onSelect: () => { close(); closeAllTabs(); },
                }}
              />
            )}
            <span className="nx-sep" />
            <div className="nx-pop-head">Views beside the conversation</div>
            <Row item={{ id: "view-avatar", label: "Avatar", icon: "character", pressed: avatarShown, onSelect: () => { location.hash = "chat"; setPage("chat"); toggleAvatar(); } }} />
            <Row item={{ id: "view-workspace", label: "Workspace", icon: "folder", pressed: workspaceVisible, onSelect: () => { location.hash = "chat"; setPage("chat"); toggleWorkspace(); } }} />
            <Row item={{ id: "view-activity", label: "Activity", icon: "workflow", pressed: activityVisible, onSelect: () => { location.hash = "chat"; setPage("chat"); toggleActivity(); } }} />
          </>
        ),
        bottom: { open: trayOpen, onToggle: toggleTray, label: trayOpen ? "Hide the bottom tray" : "Show the bottom tray" },
        right: page === "chat" ? { open: activityVisible, onToggle: toggleActivity, label: activityVisible ? "Hide activity" : "Show activity" } : undefined,
      }}
      menus={menus}
      tray={<p className="tray-empty">The bottom tray. Nothing uses it yet.</p>}
    >
      <div
        className="operator-page"
        data-studio-route={route}
        data-studio-section={sectionId}
        data-workspace-style={Boolean(sectionId) || undefined}
      >
        {page !== "chat-v2" && <ApprovalRequests sessionId={currentSession} />}
        <h1 className="sr-only">{productTitles[page] || TITLES[page]}</h1>
        {(error || state.error) && (
          <div role="alert" className="banner error">
            {error || state.error}
            <button aria-label="Dismiss error" onClick={() => { setError(""); setState(s => ({ ...s, error: undefined })); }}>×</button>
          </div>
        )}
        {notice && (
          <div role="status" className="banner">
            {notice}
            <button aria-label="Dismiss notice" onClick={() => setNotice("")}>×</button>
          </div>
        )}
        <div className={page === "chat" || page === "chat-v2" ? "page-body chat-body" : "page-body"}>
          <ErrorBoundary label={productTitles[page] || TITLES[page] || "View"} resetKeys={[page]}>
            {children}
          </ErrorBoundary>
        </div>
      </div>
    </AppShell>
  );
}
