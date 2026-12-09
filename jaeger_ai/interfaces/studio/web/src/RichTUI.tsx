// Rich TUI: the windowed terminal-style surface from Mochi's original rich_tui.
// Original banner/palette retained; transport now attaches to Agent's one runtime.
import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "./api";
import { ChatControls, type ChatMenu } from "./ChatControls";
import { ErrorBoundary, parseSafeJson } from "./ErrorBoundary";
import type { Conversation, Settings, State, Turn } from "./types";
import { useCommands } from "./commands/useCommands";
import { parseCommand, messageText } from "./commands/catalog";
import { subscribeStudioEvents } from "./sharedEvents";
import { useCommandCompletion } from "./commands/Completion";
import { CommandResult } from "./commands/CommandResult";
import { useStickToBottom } from "./useStickToBottom";
import "./rich-tui.css";

export function RichTUI() {
  const [banner, setBanner] = useState("");
  const [turns, setTurns] = useState<Turn[]>([]);
  const [state, setState] = useState<State>({
    ready: false,
    provider: "",
    voice: false,
    robot_name: "Jaeger",
    status: "connecting",
    model: "",
    queued: 0,
    session: "",
  });
  const [draft, updateDraft] = useState("");
  const draftRef = useRef(""),
    sessionRef = useRef("");
  const setDraft = (text: string) => {
    draftRef.current = text;
    updateDraft(text);
  };
  const [message, setMessage] = useState("");
  const [delta, setDelta] = useState("");
  const [activity, setActivity] = useState("");
  const [settings, setSettings] = useState<Settings | null>(null);
  const [controlMenu, setControlMenu] = useState<ChatMenu>("");
  const [sending, setSending] = useState(false);
  const sendingRef = useRef(false),
    readSequence = useRef(0);
  const stick = useStickToBottom({ thresholdPx: 24, initialPinned: true });
  const refresh = useCallback(async () => {
    const sequence = ++readSequence.current;
    const value = await api<Conversation>("/api/conversation");
    if (sequence !== readSequence.current) return;
    if (sessionRef.current !== value.state.session) {
      setDelta("");
      setActivity("");
      setControlMenu("");
    }
    sessionRef.current = value.state.session || "";
    setTurns(value.history);
    setState(value.state);
  }, []);
  const navigate = async (page: string) => {
    const bridge = (
      window as unknown as {
        pywebview?: { api?: { open_page: (page: string) => Promise<void> } };
      }
    ).pywebview?.api;
    if (bridge) await bridge.open_page(page);
    else window.open(`/#${page}`, "jaeger-agent");
  };
  const commands = useCommands({
    session: state.session,
    refresh,
    consume: (text) => {
      if (draftRef.current === text) setDraft("");
    },
    controls: (menu, next) => {
      setSettings(next);
      setControlMenu(menu);
    },
    navigate,
    saved: (next, current) => {
      setSettings(next);
      setState(current);
    },
  });
  const completion = useCommandCompletion(draft, setDraft);
  useEffect(() => {
    fetch("/identity/rich-tui-banner.txt")
      .then((r) => r.text())
      .then(setBanner);
    const load = () => refresh().catch((e) => setMessage(String(e)));
    void load();
    const timer = setInterval(() => {
      if (typeof document !== "undefined" && document.hidden) return;
      load();
    }, 2000);
    const unsubEvents = subscribeStudioEvents((e) => {
      const item = parseSafeJson<Record<string, any>>(e.data);
      if (!item) return;
      if (item.session && item.session !== sessionRef.current) {
        void load();
        return;
      }
      if (item.event === "delta") setDelta((d) => d + item.text);
      if (item.event === "user") setDelta("");
      if (item.event === "tool")
        setActivity(`${item.text} · ${item.data?.phase || ""}`);
      if (
        item.event === "done" ||
        item.event === "resync" ||
        item.event === "conversation"
      ) {
        setDelta("");
        setActivity("");
        void load();
      }
    });
    return () => {
      clearInterval(timer);
      unsubEvents();
    };
  }, [refresh]);
  useEffect(() => {
    stick.notifyContentAppended();
  }, [turns.length, delta, stick.notifyContentAppended]);
  async function send() {
    const text = draft.trim();
    if (!text) return;
    if (parseCommand(text)) {
      await commands.run(draft);
      return;
    }
    if (sendingRef.current) return;
    sendingRef.current = true;
    setSending(true);
    setMessage("");
    try {
      await api(
        state.status === "working" && commands.busyMode === "steer"
          ? "/api/chat/steer"
          : "/api/chat",
        { text: messageText(text), session: state.session },
      );
      commands.remember(text);
      if (draftRef.current.trim() === text) setDraft("");
    } catch (e) {
      setMessage(String(e));
    } finally {
      sendingRef.current = false;
      setSending(false);
    }
  }
  return (
    <div className="rich-tui">
      <header>
        jros · {state.robot_name} · {state.model || "local"}
        <span>Rich TUI</span>
      </header>
      <main ref={stick.scrollRef} aria-label="Rich TUI transcript">
        <div ref={stick.contentRef}>
          <pre className="rich-banner">{banner}</pre>
          <p className="rich-tagline">
            ✦ real-world local agentic agent framework ✦
          </p>
          <ErrorBoundary label="Rich TUI transcript">
            {turns
              .filter((t) => t.id > commands.hiddenBefore)
              .map((t) => (
                <section key={t.id}>
                  <p className="rich-user">❯ {t.user}</p>
                  <pre>{t.error || t.answer}</pre>
                  {t.outcome !== "completed" && <small>{t.outcome}</small>}
                </section>
              ))}
            {delta && <pre aria-live="polite">{delta}</pre>}
            {message && <p role="status">{message}</p>}
          </ErrorBoundary>
        </div>
        {stick.showJumpButton && (
          <button
            type="button"
            className="jump-to-latest"
            onClick={() => stick.scrollToBottom()}
          >
            Jump to latest
          </button>
        )}
      </main>
      <CommandResult
        result={commands.result}
        busy={commands.busy}
        onAction={commands.action}
        onClose={commands.dismiss}
      />
      {controlMenu && settings && (
        <div className="rich-command-controls">
          <ChatControls
            settings={settings}
            state={state}
            menu={controlMenu}
            onMenu={setControlMenu}
            onSaved={(next, current) => {
              setSettings(next);
              setState(current);
            }}
            onAttach={(text) => setDraft(draftRef.current + text)}
            onPage={(page) => {
              void navigate(page).catch((e) => setMessage(String(e)));
            }}
          />
        </div>
      )}
      <footer>
        {activity || `${state.status} · ${state.queued} queued`}
        {state.status === "working" && (
          <button
            onClick={() =>
              api("/api/stop", {}).catch((e) => setMessage(String(e)))
            }
          >
            Stop
          </button>
        )}
      </footer>
      <form
        onSubmit={(e) => {
          e.preventDefault();
          void send();
        }}
      >
        {completion.menu}
        <span>❯</span>
        <input
          {...completion.inputProps}
          aria-label="Rich TUI message"
          placeholder={`Message ${state.robot_name}…   (/help for commands)`}
          value={draft}
          onChange={(e) => setDraft(e.target.value)}
          onKeyDown={(e) => {
            if (e.nativeEvent.isComposing && e.key === "Enter") {
              e.preventDefault();
              return;
            }
            if (e.altKey && ["ArrowUp", "ArrowDown"].includes(e.key)) {
              e.preventDefault();
              setDraft(commands.recall(e.key === "ArrowUp" ? -1 : 1, draft));
              return;
            }
            completion.key(e);
          }}
        />
        <button
          disabled={
            !draft.trim() ||
            commands.busy ||
            sending ||
            (!parseCommand(draft) &&
              !["ready", "working"].includes(state.status))
          }
        >
          {parseCommand(draft)
            ? "Run"
            : state.status === "working"
              ? commands.busyMode === "steer"
                ? "Steer"
                : "Queue"
              : "Send"}
        </button>
      </form>
    </div>
  );
}
