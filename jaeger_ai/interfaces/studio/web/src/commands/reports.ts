import type { Conversation, Settings } from "../types";
import { turns } from "../activity/model";

export function statusReport({ state }: Conversation) {
  return `${state.robot_name} · ${state.status}\nModel: ${state.model || "Not loaded"} (${state.provider || "Not configured"})\nConversation: ${state.session || "None"}\nQueued: ${state.chat_queue?.length ?? state.queued}\nVoice runtime: ${state.voice ? "Loaded" : "Off"}`;
}
export function usageReport(
  { state, history }: Conversation,
  settings: Settings,
) {
  const usage = state.usage;
  return `Loaded exchanges: ${history.length}\nLast reported prompt: ${usage?.prompt_tokens ?? "Unavailable"} tokens\nLast reported completion: ${usage?.completion_tokens ?? "Unavailable"} tokens\nModel rounds: ${usage?.model_rounds ?? "Unavailable"}\nConfigured context: ${settings.agent.ctx} tokens\nThese are the runtime’s latest reported values, not lifetime billing totals.`;
}
export function peekReport(conversation: Conversation) {
  const { state, activity } = conversation;
  if (state.status !== "working")
    return `Agent is ${state.status}. No active turn.`;
  const turn = turns(activity).find((t) => t.id === state.current_request);
  if (!turn)
    return `Working · ${state.phase || "Waiting for activity"}\nNo tool evidence received yet.`;
  const tools = turn.steps.filter((s) => s.kind === "tool");
  const active = tools.filter((s) => s.status === "running");
  return [
    `Working · ${state.phase || "Agent turn"}`,
    `${tools.length} tool calls recorded`,
    ...active.map((t) => `Running: ${t.kind === "tool" ? t.name : ""}`),
    ...tools
      .slice(-5)
      .map((t) => `${t.kind === "tool" ? t.name : ""}: ${t.status}`),
    "Activity is observed progress, not a guarantee that the task is healthy.",
  ].join("\n");
}
export function conversationMarkdown(conversation: Conversation) {
  const title =
    conversation.conversations.find((c) => c.id === conversation.state.session)
      ?.title || "Conversation";
  return (
    `# ${title}\n\n` +
    conversation.history
      .map(
        (t) =>
          `## You\n\n${t.user}\n\n## ${conversation.state.robot_name}\n\n${t.answer || t.error || "(No reply)"}\n\n` +
          (t.outcome !== "completed" ? `Outcome: ${t.outcome}\n\n` : ""),
      )
      .join("")
  );
}
export function downloadConversation(conversation: Conversation) {
  const url = URL.createObjectURL(
    new Blob([conversationMarkdown(conversation)], {
      type: "text/markdown;charset=utf-8",
    }),
  );
  const link = document.createElement("a");
  link.href = url;
  link.download = "jaeger-conversation.md";
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
