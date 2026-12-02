/** Capability adapter for a body-hosted session in the standard Agent UI. */
import { useEffect, useRef, useState } from "react";
import { AppShell, Row } from "../app-shell/AppShell";
import { sections } from "../navigation";
import { Panes } from "../Panes";
import { Activity } from "../Activity";
import { Composer } from "../chat/Composer";
import { ChatWelcome } from "../chat/ChatWelcome";
import { ReplyMarkdown } from "../ReplyMarkdown";
import { MessageActions } from "../MessageActions";
import { SettingsSurface } from "../settings/SettingsSurface";
import { PAGES } from "./pages/registry";
import { Settings } from "./pages/Settings";
import { StageControls } from "./pages/StageControls";
import { useBodySession } from "./useBodySession";
import type { Config } from "./agent";
import type { State } from "../types";
import "./body-session.css";

export function BodySession({ config }: { config: Config }) {
  const body = useBodySession(config);
  const messages = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const box = messages.current;
    if (box) box.scrollTop = box.scrollHeight;
  }, [body.chat.messages]);
  const [page, setPage] = useState("chat"),
    [draft, setDraft] = useState("");
  const [sending, setSending] = useState(false),
    [activity, setActivity] = useState(true);
  const ready = !!body.status?.ready;
  const state: State = {
    ready,
    status: body.chat.busy ? "working" : ready ? "ready" : "connecting",
    model: body.status?.brain || "",
    provider: "body",
    queued: 0,
    voice: !!body.status?.voice,
    robot_name: body.cfg.name,
  };
  const send = async () => {
    const text = draft.trim();
    if (!text || sending || body.chat.busy || body.changing) return;
    setSending(true);
    try {
      if (await body.send(text))
        setDraft((current) => (current === draft ? "" : current));
    } finally {
      setSending(false);
    }
  };
  const available = new Set([
    "chat",
    "settings-home",
    ...PAGES.map((p) => p.id),
  ]);
  const nav = sections(() => (
    <>
      {body.cfg.new_conversation && (
        <Row
          item={{
            id: "new",
            label: "New chat",
            icon: "edit",
            disabled: body.changing || body.chat.busy,
            onSelect: () => void body.newChat(),
          }}
        />
      )}
      <p className="sidebar-note">
        Connected to {body.cfg.name}. Conversation and permissions are owned by
        this body host.
      </p>
    </>
  ))
    .map((section) => ({
      ...section,
      items: section.items.filter((item) => available.has(item.id)),
    }))
    .filter((section) => section.items.length);
  const extra = PAGES.find((p) => p.id === page);
  const go = (id: string) => setPage(id === "home" ? "chat" : id);
  const chat = (
    <section className="card conversation">
      <div
        className="messages"
        role="log"
        aria-label="Conversation"
        ref={messages}
      >
        {!body.chat.messages.length && <ChatWelcome />}
        {!body.chat.messages.length && body.cfg.suggestions.length > 0 && (
          <div className="chips">
            {body.cfg.suggestions.map((text) => (
              <button key={text} onClick={() => setDraft(text)}>
                {text}
              </button>
            ))}
          </div>
        )}
        {body.chat.messages.map((message, i) => (
          <div className="exchange" key={i}>
            <div className={`msg ${message.role}`}>
              {message.role === "user" ? (
                message.text
              ) : (
                <ReplyMarkdown text={message.text} streaming={message.open} />
              )}
            </div>
            {!message.open && message.text && (
              <div className={message.role === "user" ? "user-actions" : undefined}>
                <MessageActions text={message.text} />
              </div>
            )}
          </div>
        ))}
      </div>
      <div className="chat-status" role="status">
        {body.changing
          ? "Starting a new conversation…"
          : body.chat.busy
            ? body.chat.status
            : ready
              ? "Ready"
              : body.status?.why || "Connecting…"}
      </div>
      {body.mic !== null && (
        <button onClick={body.toggleMic}>
          {body.mic ? "Mute microphone" : "Enable microphone"}
        </button>
      )}
      <Composer
        connectedBody
        draft={draft}
        setDraft={setDraft}
        editing={false}
        cancelEdit={() => {}}
        state={state}
        settings={null}
        menu=""
        setMenu={() => {}}
        busy={body.chat.busy}
        sending={sending || body.changing}
        send={() => void send()}
        stop={body.stop}
        onSaved={() => {}}
        onPage={go}
        onError={body.setError}
        commandBusy={false}
        busyMode="queue"
        recall={(_, text) => text}
      />
    </section>
  );
  return (
    <AppShell
      id="jaeger-agent"
      brand={{
        name: "Jaeger",
        suffix: "Agent",
        mark: "/identity/legacy-app.png",
      }}
      sections={nav}
      current={page}
      onSelect={go}
      profile={{
        name: body.cfg.name,
        detail: body.status?.brain || "Connecting…",
        avatar: (
          <span className="agent-initials">{body.cfg.name.slice(0, 1)}</span>
        ),
        connection: ready ? "connected" : "waiting",
      }}
      header={{
        newLabel: "New chat",
        onNew:
          body.cfg.new_conversation && !body.changing && !body.chat.busy
            ? () => void body.newChat()
            : undefined,
        right: {
          open: activity,
          onToggle: () => setActivity(!activity),
          label: "Activity",
        },
      }}
    >
      <div className="operator-page">
        {body.error && (
          <div className="banner error" role="alert">
            {body.error}
          </div>
        )}
        <div className={`page-body ${page === "chat" ? "chat-body" : ""}`}>
          {page === "chat" ? (
            <Panes
              id="chat"
              panes={[
                { id: "chat", title: "Conversation", content: chat },
                ...(body.cfg.stage
                  ? [
                      {
                        id: "avatar",
                        title: "Avatar",
                        content: (
                          <section className="avatar-view">
                            <iframe
                              ref={body.stage}
                              src={body.cfg.stage}
                              allow="microphone; camera; autoplay"
                              title="Avatar renderer"
                            />
                            <StageControls onStop={body.stop} />
                          </section>
                        ),
                      },
                    ]
                  : []),
                ...(activity
                  ? [
                      {
                        id: "activity",
                        title: "Activity",
                        content: <Activity events={body.feed} />,
                      },
                    ]
                  : []),
                ...body.cfg.tabs.map((tab) => ({
                  id: tab.name,
                  title: tab.name,
                  content: (
                    <iframe
                      className="tab-page"
                      src={tab.url}
                      title={tab.name}
                    />
                  ),
                })),
              ]}
            />
          ) : page === "settings-home" ? (
            <SettingsSurface>
              <div className="robot-ui">
                <Settings health={body.status} />
              </div>
            </SettingsSurface>
          ) : extra ? (
            <div className="robot-ui">
              <extra.Page go={go} />
            </div>
          ) : null}
        </div>
      </div>
    </AppShell>
  );
}
