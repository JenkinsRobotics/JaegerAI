/** Draft, conversation handoff and shared commands for the floating launcher. */
import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
} from "react";
import { api } from "../api";
import type { ChatMenu } from "../ChatControls";
import { useCommandCompletion } from "../commands/Completion";
import { messageText, parseCommand } from "../commands/catalog";
import { useCommands } from "../commands/useCommands";
import { desktop, hideFloating, openPage } from "../desktopBridge";
import { usePreferences } from "../settings/preferences";
import type { Settings, State } from "../types";
import { floatingSession, submitFloating } from "./submit";

const INITIAL: State = {
  status: "connecting",
  ready: false,
  robot_name: "Jaeger",
  provider: "",
  model: "",
  voice: false,
  queued: 0,
};

export function useFloatingInput() {
  const [state, setState] = useState(INITIAL),
    [settings, setSettings] = useState<Settings | null>(null);
  const [draft, setDraft] = useState(""),
    [target, setTarget] = useState<"new" | "current">("new");
  const [error, setError] = useState(""),
    [connectionError, setConnectionError] = useState("");
  const [notice, setNotice] = useState(""),
    [sending, setSending] = useState(false);
  const [menu, setMenu] = useState<ChatMenu>("");
  const [visible, setVisible] = useState(true);
  const root = useRef<HTMLDivElement>(null),
    input = useRef<HTMLTextAreaElement>(null);
  const draftRef = useRef(draft),
    session = useRef<string | undefined>(undefined),
    sendingRef = useRef(false),
    sequence = useRef(0);
  draftRef.current = draft;
  usePreferences(settings?.app);
  useLayoutEffect(() => {
    const fit = () => {
      const field = input.current;
      if (!field) return;
      field.style.height = "42px";
      field.style.height = `${Math.min(130, Math.max(42, field.scrollHeight))}px`;
    };
    fit();
    window.addEventListener("resize", fit);
    return () => window.removeEventListener("resize", fit);
  }, [draft]);
  const refresh = useCallback(async () => {
    const id = ++sequence.current;
    const [s, c] = await Promise.all([
      api<State>("/api/state"),
      api<Settings>("/api/settings"),
    ]);
    if (id === sequence.current) {
      setState(s);
      setSettings(c);
      setConnectionError("");
    }
  }, []);
  useEffect(() => {
    let active = true,
      loading = false;
    const read = async () => {
      if (!active || loading) return;
      loading = true;
      try {
        await refresh();
      } catch (e) {
        if (active) setConnectionError(String(e));
      } finally {
        loading = false;
      }
    };
    const shown = () => {
      setVisible(true);
      void read();
      input.current?.focus();
    };
    const hidden = () => setVisible(false);
    shown();
    const timer = setInterval(read, 2000);
    window.addEventListener("jaeger-floating-show", shown);
    window.addEventListener("jaeger-floating-hide", hidden);
    return () => {
      active = false;
      sequence.current++;
      clearInterval(timer);
      window.removeEventListener("jaeger-floating-show", shown);
      window.removeEventListener("jaeger-floating-hide", hidden);
    };
  }, [refresh]);
  useEffect(() => {
    const resize = () => {
      if (root.current)
        void desktop()?.resize_floating?.(
          Math.ceil(root.current.getBoundingClientRect().height),
        );
    };
    const observer = new ResizeObserver(resize);
    if (root.current) observer.observe(root.current);
    window.addEventListener("pywebviewready", resize);
    window.addEventListener("jaeger-floating-show", resize);
    return () => {
      observer.disconnect();
      window.removeEventListener("pywebviewready", resize);
      window.removeEventListener("jaeger-floating-show", resize);
    };
  }, []);
  function change(text: string) {
    if (!draftRef.current && !session.current) session.current = state.session;
    setDraft(text);
    setNotice("");
    setError("");
  }
  const commands = useCommands({
    session: session.current || state.session,
    selectedSession: (value) => {
      session.current = value;
      setTarget("current");
    },
    refresh,
    navigate: openPage,
    consume: (text) => {
      if (draftRef.current === text) setDraft("");
    },
    controls: (next, value) => {
      setSettings(value);
      setMenu(next);
    },
    saved: (value, current) => {
      setSettings(value);
      setState(current);
    },
  });
  const completion = useCommandCompletion(draft, change, !sending && !menu);
  const command = !!parseCommand(draft);
  const working = state.status === "working" || state.queued > 0;
  const blocked =
    sending ||
    commands.busy ||
    !draft.trim() ||
    draft.length > 16000 ||
    (!command &&
      (!!connectionError ||
        !["ready", "working"].includes(state.status) ||
        (target === "new" && working)));

  async function send() {
    if (blocked || sendingRef.current) return;
    if (command) {
      await commands.run(draft);
      return;
    }
    sendingRef.current = true;
    setSending(true);
    setError("");
    const text = draft;
    try {
      await submitFloating(messageText(text.trim()), {
        create: target === "new",
        session: session.current || state.session,
        steer: commands.busyMode === "steer",
        created: (value) => {
          session.current = value;
          setTarget("current");
        },
      });
      commands.remember(text);
      if (draftRef.current === text) {
        setDraft("");
        session.current = undefined;
      }
      setNotice("Sent. Follow the response in chat.");
      // Sending succeeded even if the optional window handoff fails.
      try {
        await openPage("chat");
        await hideFloating();
      } catch {
        /* Keep the receipt and Open chat action. */
      }
    } catch (e) {
      setError(String(e));
    } finally {
      sendingRef.current = false;
      setSending(false);
    }
  }

  const selectTarget = (value: "new" | "current") => {
    setTarget(value);
    session.current = state.session;
    setError("");
  };
  const beforeVoice = async () => {
    await floatingSession({
      create: target === "new",
      session: session.current || state.session,
      created: (value) => {
        session.current = value;
        setTarget("current");
      },
    });
    await refresh();
  };
  return {
    state,
    settings,
    draft,
    target,
    error,
    connectionError,
    notice,
    sending,
    menu,
    setMenu,
    root,
    input,
    change,
    commands,
    completion,
    command,
    working,
    blocked,
    send,
    selectTarget,
    saved: (value: Settings, current: State) => {
      setSettings(value);
      setState(current);
    },
    visible,
    beforeVoice,
    setError,
    attach: (text: string) => change(draftRef.current + text),
    dictate: (text: string) =>
      change(draftRef.current ? `${draftRef.current.trimEnd()} ${text}` : text),
  };
}
