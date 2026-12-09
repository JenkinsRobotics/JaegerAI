/**
 * Versioned pure reducer mapping GatewayEventEnvelope frames into SessionStreamState.
 */

import {
  PROTOCOL_VERSION,
  type ApprovalPart,
  type ChatMessage,
  type GatewayEventEnvelope,
  type MessagePart,
  type QueuedPromptItem,
  type SessionStreamState,
  type ToolCallPart,
} from "./types";

function parseQueueItems(raw: unknown): QueuedPromptItem[] | undefined {
  if (!Array.isArray(raw)) return undefined;
  return raw
    .filter((item): item is Record<string, unknown> => Boolean(item && typeof item === "object"))
    .map((item) => ({
      request_id: String(item.request_id ?? ""),
      prompt: String(item.prompt ?? ""),
      enqueued_at: typeof item.enqueued_at === "number" ? item.enqueued_at : undefined,
    }))
    .filter((item) => item.request_id && item.prompt);
}

export function createInitialSessionState(sessionId: string): SessionStreamState {
  return {
    protocolVersion: PROTOCOL_VERSION,
    sessionId,
    status: "idle",
    lastSeq: 0,
    messages: [],
    pendingApprovals: [],
    queuedPrompts: [],
    lastError: null,
  };
}

export function deriveClientKey(
  message: Pick<ChatMessage, "id" | "clientKey" | "role" | "request_id" | "record_id">,
): string {
  if (message.clientKey) return message.clientKey;
  if (message.role === "user") {
    if (message.request_id) return `cli_${message.request_id}`;
    if (message.id) return message.id.startsWith("cli_") || message.id.startsWith("steer_") ? message.id : `cli_${message.id}`;
  }
  if (message.role === "assistant") {
    if (message.request_id) return `asst_${message.request_id}`;
    if (message.record_id !== undefined) return `hist_${message.record_id}`;
  }
  return message.id || `msg_${Date.now()}`;
}

export function withImmutableClientKey(next: ChatMessage, previous?: ChatMessage): ChatMessage {
  const clientKey = previous?.clientKey ?? next.clientKey ?? deriveClientKey(next);
  return next.clientKey === clientKey ? next : { ...next, clientKey };
}

function finishStreamingThinking(parts: MessagePart[]): MessagePart[] {
  let changed = false;
  const next = parts.map((part) => {
    if (part.type === "thinking" && part.streaming) {
      changed = true;
      return { ...part, streaming: false };
    }
    return part;
  });
  return changed ? next : parts;
}

function reconcileFinalAssistantText(
  finalContent: string,
  parts: MessagePart[],
): { content: string; parts: MessagePart[] } {
  const textIndices: number[] = [];
  for (let i = 0; i < parts.length; i++) {
    if (parts[i]!.type === "text") textIndices.push(i);
  }
  if (textIndices.length === 0) {
    return {
      content: finalContent,
      parts: [...parts, { type: "text", text: finalContent }],
    };
  }
  if (textIndices.length === 1) {
    const idx = textIndices[0]!;
    const nextParts = parts.slice();
    nextParts[idx] = { type: "text", text: finalContent };
    return { content: finalContent, parts: nextParts };
  }
  const lastTextIdx = textIndices[textIndices.length - 1]!;
  let prefixText = "";
  for (let i = 0; i < textIndices.length - 1; i++) {
    const part = parts[textIndices[i]!]!;
    if (part.type === "text") prefixText += part.text;
  }
  if (prefixText && finalContent.startsWith(prefixText)) {
    const suffix = finalContent.slice(prefixText.length);
    const nextParts = parts.slice();
    if (suffix) {
      nextParts[lastTextIdx] = { type: "text", text: suffix };
    } else {
      nextParts.splice(lastTextIdx, 1);
    }
    return { content: finalContent, parts: nextParts };
  }
  const nextParts: MessagePart[] = [];
  for (let i = 0; i < parts.length; i++) {
    if (parts[i]!.type !== "text") {
      nextParts.push(parts[i]!);
    } else if (i === lastTextIdx) {
      nextParts.push({ type: "text", text: finalContent });
    }
  }
  return { content: finalContent, parts: nextParts };
}

function lastForegroundIndex(messages: ChatMessage[]): number {
  for (let i = messages.length - 1; i >= 0; i--) {
    if (!messages[i].background) return i;
  }
  return -1;
}

function ensureStreamingAssistant(
  messages: ChatMessage[],
  sessionId: string,
  requestId?: string,
): { messages: ChatMessage[]; index: number } {
  const copy = [...messages];
  const index = requestId
    ? copy.findIndex((message) => message.role === "assistant" && message.request_id === requestId)
    : lastForegroundIndex(copy);
  if (index >= 0 && copy[index].role === "assistant") {
    const existing = copy[index]!;
    if (!existing.clientKey) {
      copy[index] = withImmutableClientKey(existing);
    }
    return { messages: copy, index };
  }
  const id = requestId ? `asst_${requestId}` : `asst_${Date.now()}_${copy.length}`;
  const created: ChatMessage = {
    id,
    clientKey: id,
    session_id: sessionId,
    role: "assistant",
    content: "",
    parts: [],
    created_at: Date.now() / 1000,
    request_id: requestId,
  };
  copy.push(created);
  return { messages: copy, index: copy.length - 1 };
}

export function reduceSessionEvent(
  state: SessionStreamState,
  envelope: GatewayEventEnvelope,
): SessionStreamState {
  if (envelope.seq > 0 && envelope.seq <= state.lastSeq) {
    return state;
  }
  const nextSeq = envelope.seq > state.lastSeq ? envelope.seq : state.lastSeq;
  const p = envelope.payload || {};
  const requestId = typeof p.request_id === "string" ? p.request_id : undefined;

  switch (envelope.event) {
    case "run.started": {
      const existing = requestId && state.messages.find((message) => message.role === "user" && message.request_id === requestId);
      const recordId = typeof p.message_id === "number" ? p.message_id : undefined;
      const prompt = typeof p.prompt === "string" ? p.prompt : "";
      let messages = state.messages;
      if (existing) {
        if ((recordId !== undefined && existing.record_id === undefined) || !existing.clientKey) {
          messages = messages.map((message) =>
            message === existing
              ? withImmutableClientKey(
                  { ...message, record_id: recordId ?? message.record_id },
                  existing,
                )
              : message,
          );
        }
      } else if (requestId && prompt) {
        messages = [
          ...messages,
          {
            id: `opt_${requestId}`,
            clientKey: `cli_${requestId}`,
            session_id: state.sessionId,
            role: "user",
            content: prompt,
            parts: [{ type: "text", text: prompt }],
            created_at: typeof p.created_at === "number" ? p.created_at : Date.now() / 1000,
            request_id: requestId,
            record_id: recordId,
          },
        ];
      }
      const nextQueue = parseQueueItems(p.queue)
        ?? (state.queuedPrompts ?? []).filter((item) => item.request_id !== requestId);
      return { ...state, status: "running", lastSeq: nextSeq, lastError: null, messages, queuedPrompts: nextQueue };
    }

    case "queue.updated": {
      const nextQueue = parseQueueItems(p.queue) ?? [];
      return {
        ...state,
        lastSeq: nextSeq,
        queuedPrompts: nextQueue,
      };
    }

    case "run.steered": {
      const prompt = typeof p.prompt === "string" ? p.prompt : "";
      const recordId = typeof p.message_id === "number" ? p.message_id : undefined;
      if (!prompt) return { ...state, lastSeq: nextSeq };
      const msgId = recordId !== undefined ? `steer_${recordId}` : `steer_${nextSeq}`;
      const already = state.messages.some((m) => m.id === msgId || (recordId !== undefined && m.record_id === recordId));
      const messages = already
        ? state.messages
        : [
            ...state.messages,
            {
              id: msgId,
              clientKey: msgId,
              session_id: state.sessionId,
              role: "user" as const,
              content: prompt,
              parts: [{ type: "text" as const, text: prompt }],
              created_at: typeof p.created_at === "number" ? p.created_at : Date.now() / 1000,
              record_id: recordId,
            },
          ];
      return { ...state, lastSeq: nextSeq, messages };
    }

    case "text.delta": {
      const delta = String(p.delta ?? p.text ?? "");
      if (!delta) return { ...state, lastSeq: nextSeq };
      const { messages, index } = ensureStreamingAssistant(state.messages, state.sessionId, requestId);
      const target = { ...messages[index] };
      target.content = target.content + delta;
      const parts: MessagePart[] = [...finishStreamingThinking(target.parts)];
      const lastPart = parts[parts.length - 1];
      if (lastPart && lastPart.type === "text") {
        parts[parts.length - 1] = { type: "text", text: lastPart.text + delta };
      } else {
        parts.push({ type: "text", text: delta });
      }
      target.parts = parts;
      messages[index] = target;
      return { ...state, status: "running", lastSeq: nextSeq, messages };
    }

    case "thinking.delta": {
      const delta = String(p.delta ?? p.text ?? "");
      if (!delta) return { ...state, lastSeq: nextSeq };
      const { messages, index } = ensureStreamingAssistant(state.messages, state.sessionId, requestId);
      const target = { ...messages[index] };
      const parts: MessagePart[] = [...target.parts];
      const lastPart = parts[parts.length - 1];
      if (lastPart && lastPart.type === "thinking") {
        parts[parts.length - 1] = { ...lastPart, text: lastPart.text + delta, streaming: true };
      } else {
        parts.push({ type: "thinking", text: delta, streaming: true });
      }
      target.parts = parts;
      messages[index] = target;
      return { ...state, status: "running", lastSeq: nextSeq, messages };
    }

    case "tool.started":
    case "tool.completed":
    case "tool.failed": {
      const callId = String(p.call_id ?? p.callId ?? `call_${nextSeq}`);
      const toolName = String(p.tool ?? p.tool_name ?? p.name ?? "tool");
      const status =
        envelope.event === "tool.started"
          ? "running"
          : envelope.event === "tool.completed"
            ? "completed"
            : "failed";
      const { messages, index } = ensureStreamingAssistant(state.messages, state.sessionId, requestId);
      const target = { ...messages[index] };
      const parts: MessagePart[] = [...finishStreamingThinking(target.parts)];
      const existingIdx = parts.findIndex((part) => part.type === "tool" && part.callId === callId);
      const nextTool: ToolCallPart = {
        type: "tool",
        callId,
        toolName,
        status,
        args: (p.args ?? p.arguments) as Record<string, unknown> | undefined,
        output: p.output ?? p.result,
        error: typeof p.error === "string" ? p.error : undefined,
        durationMs: typeof p.duration_ms === "number" ? p.duration_ms : undefined,
      };
      if (existingIdx >= 0) {
        parts[existingIdx] = { ...(parts[existingIdx] as ToolCallPart), ...nextTool };
      } else {
        parts.push(nextTool);
      }
      target.parts = parts;
      messages[index] = target;
      return { ...state, lastSeq: nextSeq, messages };
    }

    case "approval.requested": {
      const approval: ApprovalPart = {
        type: "approval",
        approvalId: String(p.approval_id ?? p.id ?? `apr_${nextSeq}`),
        toolName: String(p.tool_name ?? p.tool ?? "tool"),
        prompt: String(p.prompt ?? "Approval required"),
        status: "pending",
      };
      const exists = state.pendingApprovals.some((a) => a.approvalId === approval.approvalId);
      return {
        ...state,
        status: "awaiting_approval",
        lastSeq: nextSeq,
        pendingApprovals: exists ? state.pendingApprovals : [...state.pendingApprovals, approval],
      };
    }

    case "approval.resolved": {
      const approvalId = String(p.approval_id ?? p.id ?? "");
      const remaining = state.pendingApprovals.filter((a) => a.approvalId !== approvalId);
      return {
        ...state,
        status: remaining.length > 0 ? "awaiting_approval" : "running",
        lastSeq: nextSeq,
        pendingApprovals: remaining,
      };
    }

    case "scheduled.result": {
      const recordId = typeof p.message_id === "number" ? p.message_id : undefined;
      const content = typeof p.content === "string" ? p.content : "";
      if (recordId === undefined || !content || state.messages.some((m) => m.record_id === recordId)) {
        return { ...state, lastSeq: nextSeq };
      }
      return { ...state, lastSeq: nextSeq, messages: [...state.messages, {
        id: `hist_${recordId}`, clientKey: `hist_${recordId}`, session_id: state.sessionId, role: "assistant", content,
        parts: [{ type: "text", text: content }], record_id: recordId, background: true,
        created_at: typeof p.created_at === "number" ? p.created_at : Date.now() / 1000,
      }] };
    }

    case "run.completed": {
      const content = typeof p.content === "string" ? p.content : "";
      let messages = state.messages;
      const existingIdx = requestId
        ? messages.findIndex((message) => message.role === "assistant" && message.request_id === requestId)
        : lastForegroundIndex(messages);
      if (content || (existingIdx >= 0 && messages[existingIdx].role === "assistant")) {
        const assistant = ensureStreamingAssistant(messages, state.sessionId, requestId);
        messages = assistant.messages;
        const target = messages[assistant.index]!;
        let parts = finishStreamingThinking(target.parts).map((part) =>
          part.type === "tool" && part.status === "running"
            ? { ...part, status: "completed" as const }
            : part,
        );
        let nextContent = target.content;
        if (content) {
          const reconciled = reconcileFinalAssistantText(content, parts);
          nextContent = reconciled.content;
          parts = reconciled.parts;
        }
        messages[assistant.index] = withImmutableClientKey({ ...target, content: nextContent, parts }, target);
      }
      const nextQueue = parseQueueItems(p.queue) ?? state.queuedPrompts ?? [];
      const queueRemaining = typeof p.queue_remaining === "number" ? p.queue_remaining : nextQueue.length;
      return {
        ...state,
        status: queueRemaining > 0 ? "queued" : "completed",
        lastSeq: nextSeq,
        messages,
        queuedPrompts: nextQueue,
      };
    }

    case "run.cancelled": {
      let messages = state.messages;
      const existingIdx = requestId
        ? messages.findIndex((message) => message.role === "assistant" && message.request_id === requestId)
        : lastForegroundIndex(messages);
      if (existingIdx >= 0 && messages[existingIdx]!.role === "assistant") {
        messages = messages.slice();
        const target = messages[existingIdx]!;
        const parts: MessagePart[] = finishStreamingThinking(target.parts).map((part) =>
          part.type === "tool" && part.status === "running"
            ? { ...part, status: "failed", error: "Cancelled before completion." }
            : part,
        );
        messages[existingIdx] = withImmutableClientKey({ ...target, parts }, target);
      }
      const nextQueue = parseQueueItems(p.queue) ?? state.queuedPrompts ?? [];
      const queueRemaining = typeof p.queue_remaining === "number" ? p.queue_remaining : nextQueue.length;
      return {
        ...state,
        status: queueRemaining > 0 ? "queued" : "cancelled",
        lastSeq: nextSeq,
        messages,
        queuedPrompts: nextQueue,
      };
    }

    case "run.failed": {
      const error = String(p.error ?? "Run failed");
      const content = String(p.content ?? error);
      const { messages, index } = ensureStreamingAssistant(state.messages, state.sessionId, requestId);
      const target = messages[index]!;
      const parts: MessagePart[] = finishStreamingThinking(target.parts).map((part) =>
        part.type === "tool" && part.status === "running"
          ? { ...part, status: "failed", error: "Interrupted before a result was confirmed." }
          : part,
      );
      const alreadyHasFailure = Boolean(content && target.content.trimEnd().endsWith(content.trimEnd()));
      const nextContent = alreadyHasFailure
        ? target.content
        : target.content
          ? `${target.content}\n\n${content}`
          : content;
      const nextParts = alreadyHasFailure || !content ? parts : [...parts, { type: "text" as const, text: content }];
      messages[index] = withImmutableClientKey({
        ...target,
        content: nextContent,
        parts: nextParts,
      }, target);
      const nextQueue = parseQueueItems(p.queue) ?? state.queuedPrompts ?? [];
      const queueRemaining = typeof p.queue_remaining === "number" ? p.queue_remaining : nextQueue.length;
      return {
        ...state,
        status: queueRemaining > 0 ? "queued" : "failed",
        lastSeq: nextSeq,
        lastError: error,
        messages,
        queuedPrompts: nextQueue,
      };
    }

    default:
      return { ...state, lastSeq: nextSeq };
  }
}
