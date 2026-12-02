import { afterEach, describe, expect, it, vi } from "vitest";
import { api } from "../api";
import type { Conversation, Settings } from "../types";
import { COMMANDS, messageText, parseCommand, suggestions } from "./catalog";
import { executeCommand, type CommandContext } from "./execute";
import { conversationMarkdown, peekReport, usageReport } from "./reports";

vi.mock("../api", () => ({ api: vi.fn() }));
const request = vi.mocked(api);
const conversation: Conversation = {
  state: {
    session: "a",
    robot_name: "Jaeger",
    status: "ready",
    ready: true,
    model: "Gemma",
    provider: "llama_cpp",
    queued: 0,
    voice: false,
  },
  history: [
    { id: 1, user: "Write a scene", answer: "Scene one", outcome: "completed" },
  ],
  activity: [],
  conversations: [
    { id: "a", title: "The scene", created: 0, updated: 0, turns: 1 },
  ],
};
const context = (): CommandContext => ({
  session: "a",
  clear: vi.fn(),
  controls: vi.fn(),
  navigate: vi.fn(),
  saved: vi.fn(),
  busyMode: "queue",
  setBusyMode: vi.fn(),
});
afterEach(() => vi.resetAllMocks());

it("parses aliases and multiline arguments while keeping literal slashes as messages", () => {
  expect(parseCommand(" /RESET ")).toMatchObject({ name: "new", args: "" });
  expect(parseCommand("/steer first\nsecond")).toMatchObject({
    name: "steer",
    args: "first\nsecond",
  });
  expect(parseCommand("//help")).toBeNull();
  expect(messageText(" //help")).toBe("/help");
  expect(messageText("Explain /help")).toBe("Explain /help");
  expect(suggestions("/ST")).toEqual(
    COMMANDS.filter((c) => ["stop", "steer", "status"].includes(c.name)),
  );
  expect(suggestions("/queue text")).toEqual([]);
});

it.each([
  "/unknown",
  "/undo",
  "/retry",
  "/stop now",
  "/new text",
  "/busy interrupt",
])("rejects %s without any runtime request", async (text) => {
  await expect(executeCommand(text, context())).rejects.toThrow();
  expect(request).not.toHaveBeenCalled();
});

it("help and input behavior work offline; Stop does not depend on a ready model", async () => {
  const ctx = context();
  expect((await executeCommand("/help", ctx)).text).toContain(
    "/steer <message>",
  );
  await executeCommand("/busy steer", ctx);
  expect(ctx.setBusyMode).toHaveBeenCalledWith("steer");
  expect(request).not.toHaveBeenCalled();
  await executeCommand("/stop", ctx);
  expect(request).toHaveBeenCalledTimes(1);
  expect(request).toHaveBeenCalledWith("/api/stop", {});
});

it("rejects a stale chat before queuing or clearing anything", async () => {
  request.mockResolvedValue({
    ...conversation,
    state: { ...conversation.state, session: "b" },
  });
  const ctx = context();
  await expect(executeCommand("/queue Keep this in A", ctx)).rejects.toThrow(
    "conversation changed",
  );
  expect(request).toHaveBeenCalledTimes(1);
  expect(request).toHaveBeenCalledWith("/api/conversation");
  expect(ctx.clear).not.toHaveBeenCalled();
});

it("clear and history only change the view; session selection is an explicit action", async () => {
  request.mockResolvedValue(conversation);
  const ctx = context();
  await executeCommand("/clear", ctx);
  expect(ctx.clear).toHaveBeenCalledWith(conversation);
  await executeCommand("/history", ctx);
  expect(ctx.clear).toHaveBeenLastCalledWith(null);
  const result = await executeCommand("/sessions", ctx);
  expect(
    request.mock.calls.every(([path]) => path === "/api/conversation"),
  ).toBe(true);
  await result.actions![0].run();
  expect(request).toHaveBeenLastCalledWith("/api/conversation/select", {
    session: "a",
  });
});

it("reports the selected conversation to launchers after new and saved-chat commands", async () => {
  const ctx = { ...context(), selectedSession: vi.fn() };
  request
    .mockResolvedValueOnce(conversation)
    .mockResolvedValueOnce({ session: "new-chat" });
  await executeCommand("/new", ctx);
  expect(ctx.selectedSession).toHaveBeenCalledWith("new-chat");
  request.mockResolvedValueOnce(conversation).mockResolvedValueOnce({});
  const sessions = await executeCommand("/sessions", ctx);
  await sessions.actions![0].run();
  expect(ctx.selectedSession).toHaveBeenLastCalledWith("a");
});

describe("commands use the existing APIs", () => {
  it.each([
    ["queue", "/api/chat"],
    ["steer", "/api/chat/steer"],
  ])("%s preserves message and session", async (name, path) => {
    request
      .mockResolvedValueOnce(conversation)
      .mockResolvedValueOnce({ delivery: "queued" });
    const result = await executeCommand(`/${name} first\nsecond`, context());
    expect(request).toHaveBeenLastCalledWith(path, {
      text: "first\nsecond",
      session: "a",
    });
    expect(result.text).toContain("queued");
  });
  it.each(["on", "off"])(
    "spoken replies %s leaves microphone preferences untouched",
    async (mode) => {
      request
        .mockResolvedValueOnce(conversation)
        .mockResolvedValueOnce({})
        .mockResolvedValueOnce({ settings: {}, state: conversation.state });
      await executeCommand(`/voice ${mode}`, context());
      expect(request).toHaveBeenLastCalledWith("/api/chat/settings", {
        voice:
          mode === "on"
            ? { enabled: true, speak_replies: true }
            : { speak_replies: false },
      });
    },
  );
  it.each([
    ["model", "models"],
    ["voice", "voice"],
    ["tools", "tools"],
    ["permissions", "permissions"],
  ])("%s opens inline controls", async (name, menu) => {
    const ctx = context(),
      settings = {} as Settings;
    request.mockResolvedValueOnce(conversation).mockResolvedValueOnce(settings);
    await executeCommand(`/${name}`, ctx);
    expect(ctx.controls).toHaveBeenCalledWith(menu, settings);
    expect(ctx.navigate).not.toHaveBeenCalled();
  });
});

it("reports only observed usage and exports all saved turns with outcomes", () => {
  expect(
    usageReport(conversation, { agent: { ctx: 8192 } } as Settings),
  ).toContain("Unavailable");
  expect(peekReport(conversation)).toContain("No active turn");
  const markdown = conversationMarkdown({
    ...conversation,
    history: [
      ...conversation.history,
      {
        id: 2,
        user: "Second request",
        answer: "",
        error: "Stopped by operator",
        outcome: "cancelled",
      },
    ],
  });
  expect(markdown).toContain("# The scene");
  expect(markdown).toContain("Scene one");
  expect(markdown).toContain("Stopped by operator");
  expect(markdown).toContain("Outcome: cancelled");
});
