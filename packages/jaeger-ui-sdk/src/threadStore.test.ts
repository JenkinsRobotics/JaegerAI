import { describe, expect, it, vi } from "vitest";
import type { GatewayEventEnvelope } from "@jaeger/ui-protocol";
import { createThreadStore } from "./threadStore";
import type { GatewayTransport } from "./transport";

interface ControlledStream {
  sessionId: string;
  afterSeq: number;
  emit: (envelope: GatewayEventEnvelope) => void;
  aborted: boolean;
  signal?: AbortSignal;
}

function makeControlledTransport() {
  const streams = new Map<string, ControlledStream[]>();
  const subscribeCalls: Array<{ sessionId: string; afterSeq: number }> = [];

  const transport: GatewayTransport = {
    kind: "http-sse",
    listSessions: vi.fn(async () => []),
    submitRun: vi.fn(async (_sid, _prompt, rid) => ({ request_id: rid, status: "queued" })),
    resolveApproval: vi.fn(async () => {}),
    subscribe: vi.fn((sessionId, afterSeq, onEvent, signal) => {
      subscribeCalls.push({ sessionId, afterSeq });
      return new Promise<void>((resolve) => {
        const entry: ControlledStream = {
          sessionId,
          afterSeq,
          emit: onEvent,
          aborted: Boolean(signal?.aborted),
          signal,
        };
        const list = streams.get(sessionId) ?? [];
        list.push(entry);
        streams.set(sessionId, list);

        if (signal?.aborted) {
          resolve();
          return;
        }
        signal?.addEventListener(
          "abort",
          () => {
            entry.aborted = true;
            resolve();
          },
          { once: true },
        );
      });
    }),
  };

  const latestStream = (sessionId: string): ControlledStream => {
    const list = streams.get(sessionId);
    if (!list || list.length === 0) throw new Error(`No stream for ${sessionId}`);
    return list[list.length - 1]!;
  };

  return { transport, streams, subscribeCalls, latestStream };
}

describe("@jaeger/ui-sdk ThreadStore M3.1", () => {
  it("isolates per-tab drafts and scroll state with granular useSyncExternalStore notifications", () => {
    const { transport } = makeControlledTransport();
    const store = createThreadStore({
      transport,
      initialActiveTabId: "tab-a",
      initialTabs: ["tab-a", "tab-b"],
    });

    const draftACalls = vi.fn();
    const draftBCalls = vi.fn();
    const scrollACalls = vi.fn();
    const scrollBCalls = vi.fn();
    const activeTabsCalls = vi.fn();
    const busyCountCalls = vi.fn();

    store.subscribeTabDraft("tab-a", draftACalls);
    store.subscribeTabDraft("tab-b", draftBCalls);
    store.subscribeTabScroll("tab-a", scrollACalls);
    store.subscribeTabScroll("tab-b", scrollBCalls);
    store.subscribeActiveTabs(activeTabsCalls);
    store.subscribeBackgroundBusyCount(busyCountCalls);

    // Referential stability before edits
    expect(store.getGlobalSnapshot()).toBe(store.getGlobalSnapshot());
    expect(store.getActiveTabsSnapshot()).toBe(store.getActiveTabsSnapshot());
    expect(store.getTabDraftSnapshot("tab-a")).toBe(store.getTabDraftSnapshot("tab-a"));
    expect(store.getTabScrollSnapshot("tab-a")).toBe(store.getTabScrollSnapshot("tab-a"));

    // Mutate tab-a draft
    store.setTabDraft("tab-a", {
      text: "Draft for A",
      images: [{ name: "shot.png", url: "data:image/png;base64,abc" }],
      editing: true,
    });
    expect(draftACalls).toHaveBeenCalledTimes(1);
    expect(draftBCalls).toHaveBeenCalledTimes(0);
    expect(scrollACalls).toHaveBeenCalledTimes(0);
    expect(activeTabsCalls).toHaveBeenCalledTimes(0);
    expect(busyCountCalls).toHaveBeenCalledTimes(0);
    expect(store.getTabDraftSnapshot("tab-a")).toEqual({
      text: "Draft for A",
      images: [{ name: "shot.png", url: "data:image/png;base64,abc" }],
      editing: true,
    });
    expect(store.getTabDraftSnapshot("tab-b")).toEqual({
      text: "",
      images: [],
      editing: false,
    });

    // Mutate tab-b scroll
    store.setTabScroll("tab-b", { scrollTop: 420, isPinnedToBottom: false });
    expect(scrollBCalls).toHaveBeenCalledTimes(1);
    expect(scrollACalls).toHaveBeenCalledTimes(0);
    expect(draftACalls).toHaveBeenCalledTimes(1);
    expect(activeTabsCalls).toHaveBeenCalledTimes(0);

    // Identical scroll update is a no-op
    store.setTabScroll("tab-b", { scrollTop: 420, isPinnedToBottom: false });
    expect(scrollBCalls).toHaveBeenCalledTimes(1);

    // Switch tabs and ensure drafts/scroll stay preserved across switches
    store.switchTab("tab-b");
    expect(activeTabsCalls).toHaveBeenCalledTimes(1);
    expect(store.getTabDraftSnapshot("tab-a").text).toBe("Draft for A");
    expect(store.getTabScrollSnapshot("tab-b")).toEqual({ scrollTop: 420, isPinnedToBottom: false });

    store.clearTabDraft("tab-a");
    expect(draftACalls).toHaveBeenCalledTimes(2);
    expect(store.getTabDraftSnapshot("tab-a").text).toBe("");

    store.dispose();
  });

  it("supports non-blocking tab switching mid-stream without losing tokens or background turn receipts", () => {
    const { transport, latestStream } = makeControlledTransport();
    const store = createThreadStore({
      transport,
      initialActiveTabId: "tab-a",
      initialTabs: [
        { tabId: "tab-a", sessionId: "sess-a" },
        { tabId: "tab-b", sessionId: "sess-b" },
      ],
    });

    const activeTabsCalls = vi.fn();
    const busyCountCalls = vi.fn();
    store.subscribeActiveTabs(activeTabsCalls);
    store.subscribeBackgroundBusyCount(busyCountCalls);

    store.connectSession("sess-a");
    const streamA = latestStream("sess-a");

    // Start streaming on tab-a
    streamA.emit({ seq: 1, event: "run.started", payload: { request_id: "req-1", prompt: "Explain shaders" } });
    streamA.emit({ seq: 2, event: "text.delta", payload: { request_id: "req-1", delta: "First " } });
    store.getSessionStore("sess-a").flush();

    expect(store.getBackgroundBusyCountSnapshot()).toBe(0); // active tab is not background

    // Switch mid-stream to tab-b (non-blocking)
    store.switchTab("tab-b");
    expect(store.getActiveTabsSnapshot().activeTabId).toBe("tab-b");
    expect(store.getActiveTabsSnapshot().activeBackgroundStreams).toEqual({ "tab-a": true });
    expect(store.getBackgroundBusyCountSnapshot()).toBe(1);

    // tab-a in-flight stream MUST stay connected while tab-b also connects
    expect(store.isSessionConnected("sess-a")).toBe(true);
    expect(store.isSessionConnected("sess-b")).toBe(true);
    expect(streamA.aborted).toBe(false);

    // Continue receiving deltas on background tab-a while typing in tab-b
    store.setTabDraft("tab-b", { text: "Draft in B" });
    streamA.emit({ seq: 3, event: "text.delta", payload: { request_id: "req-1", delta: "Second" } });
    store.getSessionStore("sess-a").flush();
    expect(store.getSessionSnapshot("sess-a").messages[1]?.content).toBe("First Second");

    // Complete background run on tab-a -> clears activity dot AND auto-closes idle bg SSE connection
    streamA.emit({ seq: 4, event: "run.completed", payload: { request_id: "req-1", content: "First Second!" } });
    store.getSessionStore("sess-a").flush();

    expect(store.getActiveTabsSnapshot().activeBackgroundStreams).toEqual({});
    expect(store.getBackgroundBusyCountSnapshot()).toBe(0);
    expect(store.isSessionConnected("sess-a")).toBe(false);
    expect(streamA.aborted).toBe(true);
    expect(store.isSessionConnected("sess-b")).toBe(true);
    expect(store.getActiveConnectionSessionIds()).toEqual(["sess-b"]);

    // Switch back to tab-a -> resumes from seq=4 and preserves Thread -> Turn -> Item structure
    store.switchTab("tab-a");
    expect(store.isSessionConnected("sess-b")).toBe(false); // idle tab-b disconnected
    expect(store.isSessionConnected("sess-a")).toBe(true);
    expect(latestStream("sess-a").afterSeq).toBe(4);

    const turns = store.getThreadTurns("sess-a");
    expect(turns).toHaveLength(1);
    expect(turns[0]?.userMessage?.content).toBe("Explain shaders");
    expect(turns[0]?.assistantMessage?.content).toBe("First Second!");
    expect(turns[0]?.status).toBe("completed");

    store.dispose();
  });

  it("enforces max 1 active SSE connection when switching between idle tabs and cleans up on closeTab", () => {
    const { transport, subscribeCalls, latestStream } = makeControlledTransport();
    const store = createThreadStore({
      transport,
      initialActiveTabId: "tab-1",
      initialTabs: ["tab-1", "tab-2", "tab-3"],
      autoConnect: true,
    });

    expect(store.getActiveConnectionSessionIds()).toEqual(["tab-1"]);
    const s1 = latestStream("tab-1");

    // Idempotent connectSession must NOT open duplicate SSE stream
    store.connectSession("tab-1");
    expect(subscribeCalls).toHaveLength(1);

    // Switching idle tab-1 -> tab-2 disconnects tab-1 and connects tab-2
    store.switchTab("tab-2");
    expect(s1.aborted).toBe(true);
    expect(store.getActiveConnectionSessionIds()).toEqual(["tab-2"]);

    // Background run started explicitly on tab-3 tracks busy count even before connecting tab-3
    store.getSessionStore("tab-3").applyEvent(
      { seq: 1, event: "run.started", payload: { request_id: "r3", prompt: "Hi" } },
      true,
    );
    expect(store.getBackgroundBusyCountSnapshot()).toBe(1);
    expect(store.getActiveTabsSnapshot().activeBackgroundStreams).toEqual({ "tab-3": true });

    // Closing active tab-2 selects adjacent tab and disconnects closed tab's connection
    store.closeTab("tab-2");
    expect(store.getActiveTabsSnapshot().openTabIds).toEqual(["tab-1", "tab-3"]);
    expect(store.isSessionConnected("tab-2")).toBe(false);

    store.dispose();
  });
});
