import { api } from "../api";
import { copyText } from "../MessageActions";
import type { ChatMenu } from "../ChatControls";
import type { Conversation, Model, Settings, State } from "../types";
import { COMMANDS, GATEWAY_COMMANDS, LEGACY_GAPS, parseCommand } from "./catalog";
import {
  downloadConversation,
  peekReport,
  statusReport,
  usageReport,
} from "./reports";

export type CommandResult = {
  title: string;
  text?: string;
  error?: boolean;
  actions?: { label: string; run: () => void | Promise<void> }[];
};
export type CommandContext = {
  session?: string;
  clear: (conversation: Conversation | null) => void;
  controls: (menu: ChatMenu, settings: Settings) => void;
  navigate: (page: string) => void | Promise<void>;
  saved: (settings: Settings, state: State) => void;
  selectedSession?: (session: string) => void;
  busyMode: "queue" | "steer";
  setBusyMode: (mode: "queue" | "steer") => void;
};
const PAGES: Record<string, string> = {
  skills: "skills",
  facts: "memory",
  plugins: "integrations",
  goal: "goals",
  board: "board",
  deepthink: "proposals",
  settings: "settings-home",
};

export async function executeCommand(
  text: string,
  ctx: CommandContext,
): Promise<CommandResult> {
  const parsed = parseCommand(text)!;
  const { name, args, command } = parsed;
  const result = (body: string): CommandResult => ({
    title: `/${name}`,
    text: body,
  });
  if (!command)
    throw new Error(
      LEGACY_GAPS[name] ||
        `Unknown command /${name}. Use /help. Start with // to send a literal slash to the agent.`,
    );
  if (args && !command.args)
    throw new Error(`/${name} takes no arguments. ${command.hint}.`);
  if (name === "help")
    return result(
      COMMANDS.map(
        (c) => `/${c.name}${c.args ? " " + c.args : ""} — ${c.hint}`,
      ).join("\n") +
        "\n\n// sends a literal slash. Alt+↑/↓ recalls inputs from this window.",
    );
  if (name === "history") {
    ctx.clear(null);
    return result("Earlier messages are visible again.");
  }
  if (name === "busy") {
    if (args && !["queue", "steer"].includes(args))
      throw new Error(
        "Use /busy queue or /busy steer. Stop remains a separate explicit action.",
      );
    if (args) ctx.setBusyMode(args as "queue" | "steer");
    return result(
      `While working, Send will ${args || ctx.busyMode} your message. Applies to chat windows in this app.`,
    );
  }
  if (PAGES[name])
    return {
      title: `/${name}`,
      text: command.hint,
      actions: [{ label: command.hint, run: () => ctx.navigate(PAGES[name]) }],
    };
  if (name === "stop") {
    await api("/api/stop", {});
    return result(
      "Stop requested. Pending work is cancelled and idle autonomy is paused.",
    );
  }
  // Read a coupled snapshot; do not act on history from another selected chat.
  const conversation = await api<Conversation>("/api/conversation");
  if (ctx.session && ctx.session !== conversation.state.session)
    throw new Error(
      "The conversation changed in another window. Review it and try again.",
    );
  const session = conversation.state.session;
  if (GATEWAY_COMMANDS.some(c => c.name === name)) {
    await api('/api/chat', {text, session});
    return result('Submitted to JaegerAI. Its existing permissions and execution rules apply.');
  }
  if (name === "clear") {
    ctx.clear(conversation);
    return result(
      "Earlier messages hidden in this window. History and model context are unchanged. Use /history to show them.",
    );
  }
  if (name === "new") {
    const topic = await api<{ session: string }>("/api/topic", {});
    ctx.selectedSession?.(topic.session);
    return result(
      "New conversation created. The previous conversation is saved.",
    );
  }
  if (name === "sessions")
    return {
      title: "Saved conversations",
      text: "Select a conversation when the agent is idle.",
      actions: conversation.conversations.map((c) => ({
        label: c.title || "New chat",
        run: async () => {
          await api("/api/conversation/select", { session: c.id });
          ctx.selectedSession?.(c.id);
        },
      })),
    };
  if (name === "copy") {
    const reply = conversation.history.at(-1)?.answer;
    if (!reply) throw new Error("There is no completed reply to copy.");
    await copyText(reply);
    return result("Last reply copied.");
  }
  if (name === "save") {
    const exported = await api<Conversation>(
      `/api/conversation/export?session=${encodeURIComponent(session || "")}`,
    );
    downloadConversation(exported);
    return result(
      "Downloaded saved conversation as Markdown. A reply still in progress is not included.",
    );
  }
  if (name === "status") return result(statusReport(conversation));
  if (name === "peek") return result(peekReport(conversation));
  if (name === "queue" || name === "steer") {
    if (!args) {
      if (name === "steer") throw new Error("Use /steer <message>.");
      return result(
        conversation.state.chat_queue
          ?.map((m, i) => `${i + 1}. ${m.delivery}: ${m.text}`)
          .join("\n") || "No queued messages.",
      );
    }
    const response = await api<{ delivery?: string }>(
      name === "steer" ? "/api/chat/steer" : "/api/chat",
      { text: args, session },
    );
    return result(
      name === "steer" && response.delivery !== "queued"
        ? "Steering submitted at the next model boundary."
        : "Message queued as a follow-up.",
    );
  }
  if (name === "models") {
    const models = await api<Model[]>("/api/models");
    return result(
      models.map((m) => `${m.id} · ${m.source}`).join("\n") ||
        "No local models discovered. Use /model to configure a provider.",
    );
  }
  const settings = await api<Settings>("/api/settings");
  if (name === "usage") return result(usageReport(conversation, settings));
  if (name === "voice" && args) {
    if (!["on", "off"].includes(args))
      throw new Error(
        "Use /voice, /voice on, or /voice off. These toggle spoken replies; microphone controls remain separate.",
      );
    const changed = await api<{ settings: Settings; state: State }>(
      "/api/chat/settings",
      {
        voice: {
          ...(args === "on" ? { enabled: true } : {}),
          speak_replies: args === "on",
        },
      },
    );
    ctx.saved(changed.settings, changed.state);
    return result(`Spoken replies ${args}. Microphone setting unchanged.`);
  }
  ctx.controls(
    name === "model"
      ? "models"
      : name === "voice"
        ? "voice"
        : name === "permissions"
          ? "permissions"
          : "tools",
    settings,
  );
  return result(command.hint);
}
