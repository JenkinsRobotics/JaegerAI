import { useEffect, useRef, useState } from "react";
import type { Conversation } from "../types";
import {
  executeCommand,
  type CommandContext,
  type CommandResult,
} from "./execute";
import { parseCommand } from "./catalog";

const MODE_KEY = "agent-chat-busy-mode";
const readMode = (): "queue" | "steer" =>
  localStorage.getItem(MODE_KEY) === "steer" ? "steer" : "queue";
export function useCommands(
  ctx: Omit<CommandContext, "clear" | "busyMode" | "setBusyMode"> & {
    refresh: () => Promise<unknown>;
    consume: (text: string) => void;
  },
) {
  const [result, setResult] = useState<CommandResult | null>(null);
  const [busy, setBusy] = useState(false);
  const running = useRef(false);
  const [busyMode, setMode] = useState(readMode);
  const [hidden, setHidden] = useState<{
    session?: string;
    before: number;
  } | null>(null);
  const inputs = useRef<string[]>([]),
    cursor = useRef(-1),
    savedDraft = useRef("");
  const latest = useRef(ctx);
  latest.current = ctx;
  useEffect(() => {
    const read = () => setMode(readMode());
    window.addEventListener("storage", read);
    window.addEventListener(MODE_KEY, read);
    return () => {
      window.removeEventListener("storage", read);
      window.removeEventListener(MODE_KEY, read);
    };
  }, []);
  useEffect(() => {
    setHidden(null);
    setResult(null);
    cursor.current = -1;
  }, [ctx.session]);
  const remember = (text: string) => {
    if (text && inputs.current.at(-1) !== text)
      inputs.current = [...inputs.current, text].slice(-50);
    cursor.current = -1;
  };
  const recall = (direction: -1 | 1, draft: string) => {
    if (!inputs.current.length) return draft;
    if (cursor.current === -1) {
      if (direction === 1) return draft;
      savedDraft.current = draft;
      cursor.current = inputs.current.length;
    }
    cursor.current = Math.max(
      0,
      Math.min(inputs.current.length, cursor.current + direction),
    );
    if (cursor.current === inputs.current.length) {
      cursor.current = -1;
      return savedDraft.current;
    }
    return inputs.current[cursor.current];
  };
  const setBusyMode = (mode: "queue" | "steer") => {
    localStorage.setItem(MODE_KEY, mode);
    setMode(mode);
    window.dispatchEvent(new Event(MODE_KEY));
  };
  const clear = (value: Conversation | null) =>
    setHidden(
      value
        ? {
            session: value.state.session,
            before: value.history.at(-1)?.id || 0,
          }
        : null,
    );
  async function run(text: string) {
    const command = parseCommand(text);
    if (!command || running.current) return;
    running.current = true;
    setBusy(true);
    remember(text);
    ctx.consume(text);
    setResult(null);
    try {
      const output = await executeCommand(text, {
        ...ctx,
        clear,
        busyMode,
        setBusyMode,
      });
      if (["help", "history", "busy"].includes(command.name)) {
        // Local commands must not wait on a reconnecting server to show results.
        setResult(output);
        void ctx.refresh().catch(() => {});
      } else {
        await ctx.refresh().catch(() => {});
        setResult(output);
      }
    } catch (e) {
      setResult({
        title: command.name ? `/${command.name}` : "Command",
        text: (e as Error).message,
        error: true,
      });
    } finally {
      running.current = false;
      setBusy(false);
    }
  }
  async function action(run: () => void | Promise<void>) {
    if (running.current) return;
    running.current = true;
    setBusy(true);
    try {
      await run();
      await latest.current.refresh().catch(() => {});
    } catch (e) {
      setResult({ title: "Command", text: (e as Error).message, error: true });
    } finally {
      running.current = false;
      setBusy(false);
    }
  }
  return {
    run,
    action,
    result,
    dismiss: () => setResult(null),
    busy,
    busyMode,
    remember,
    recall,
    hiddenBefore: hidden && hidden.session === ctx.session ? hidden.before : 0,
  };
}
