import { describe, expect, it, vi } from "vitest";
import { createInitialSessionState, reduceSessionEvent } from "../../jaeger-ui-protocol/src/index";
import { SessionStore } from "./store";
import { HttpSseTransport, type GatewayTransport } from "./transport";

function makeMockTransport(overrides: Partial<GatewayTransport> = {}): GatewayTransport {
  return {
    kind: "http-sse",
    listSessions: vi.fn(async () => []),
    submitRun: vi.fn(async (_sid, _prompt, rid) => ({ request_id: rid, status: "queued" })),
    resolveApproval: vi.fn(async () => {}),
    subscribe: vi.fn(async () => {}),
    ...overrides,
  };
}

describe("@jaeger/ui-protocol & @jaeger/ui-sdk M1.2 invariants", () => {
  it("reconciles run.completed canonically in-place without duplicating 1-char whitespace/markdown diffs", () => {
    let state = createInitialSessionState("s1");
    state = reduceSessionEvent(state, { seq: 1, event: "run.started", payload: { request_id: "r1", prompt: "Hi" } });
    state = reduceSessionEvent(state, { seq: 2, event: "text.delta", payload: { request_id: "r1", delta: "Hello world " } });
    state = reduceSessionEvent(state, {
      seq: 3,
      event: "run.completed",
      payload: { request_id: "r1", content: "Hello world!" },
    });

    expect(state.status).toBe("completed");
    expect(state.messages).toHaveLength(2);
    expect(state.messages[1]!.content).toBe("Hello world!");
    expect(state.messages[1]!.parts).toEqual([{ type: "text", text: "Hello world!" }]);
    expect(state.messages[1]!.clientKey).toBe("asst_r1");
  });

  it("reconciles interleaved tool + text parts canonically on run.completed", () => {
    let state = createInitialSessionState("s1");
    state = reduceSessionEvent(state, { seq: 1, event: "run.started", payload: { request_id: "r1" } });
    state = reduceSessionEvent(state, { seq: 2, event: "text.delta", payload: { request_id: "r1", delta: "Checking... " } });
    state = reduceSessionEvent(state, { seq: 3, event: "tool.started", payload: { request_id: "r1", call_id: "c1", tool: "read_file" } });
    state = reduceSessionEvent(state, { seq: 4, event: "tool.completed", payload: { request_id: "r1", call_id: "c1", tool: "read_file", output: "ok" } });
    state = reduceSessionEvent(state, { seq: 5, event: "text.delta", payload: { request_id: "r1", delta: "All good." } });
    state = reduceSessionEvent(state, {
      seq: 6,
      event: "run.completed",
      payload: { request_id: "r1", content: "Checking... All good!" },
    });

    expect(state.messages[0]!.content).toBe("Checking... All good!");
    expect(state.messages[0]!.parts).toEqual([
      { type: "text", text: "Checking... " },
      { type: "tool", callId: "c1", toolName: "read_file", status: "completed", args: undefined, output: "ok", error: undefined, durationMs: undefined },
      { type: "text", text: "All good!" },
    ]);
  });

  it("preserves immutable clientKey and in-flight turns across reconcileHistory after flushing buffered deltas", async () => {
    const store = new SessionStore("s1", makeMockTransport());
    await store.sendPrompt("First", "r1");
    store.applyEvent({ seq: 1, event: "run.started", payload: { request_id: "r1" } });
    store.applyEvent({ seq: 2, event: "text.delta", payload: { request_id: "r1", delta: "Streaming..." } });

    const beforeMsgs = store.getSnapshot().messages;
    expect(beforeMsgs).toHaveLength(1); // still buffered in batcher

    // reconcileHistory MUST call flush() first, preserve clientKey even if server assigns hist_* id, and keep in-flight turn!
    store.reconcileHistory(
      [
        {
          id: "hist_100",
          session_id: "s1",
          role: "user",
          content: "First",
          parts: [{ type: "text", text: "First" }],
          created_at: 1,
          request_id: "r1",
          record_id: 100,
        },
      ],
      1,
    );

    const afterMsgs = store.getSnapshot().messages;
    expect(afterMsgs.map((m) => [m.role, m.content])).toEqual([
      ["user", "First"],
      ["assistant", "Streaming..."],
    ]);
    expect(afterMsgs[0]!.clientKey).toBe("cli_r1");
    expect(afterMsgs[1]!.clientKey).toBe("asst_r1");
    expect(store.lastSeq).toBe(2); // never rewinds below already-flushed seq
    expect(store.getSnapshot().status).toBe("running");
    store.dispose();
  });

  it("rolls back ONLY the failed optimistic message ID on sendPrompt error", async () => {
    let rejectFirst!: (err: Error) => void;
    const submitRun = vi.fn(
      (_sid: string, _prompt: string, rid: string) =>
        new Promise<{ request_id: string; status: string }>((resolve, reject) => {
          if (rid === "r-fail") rejectFirst = reject;
          else resolve({ request_id: rid, status: "queued" });
        }),
    );
    const store = new SessionStore("s1", makeMockTransport({ submitRun }));

    const pendingPromise = store.sendPrompt("Will fail", "r-fail");
    // Concurrent background notice arrives while submitRun is still in flight
    store.applyEvent({ seq: 5, event: "scheduled.result", payload: { message_id: 77, content: "Concurrent notice" } }, true);

    rejectFirst(new Error("Network offline"));
    await expect(pendingPromise).rejects.toThrow("Network offline");

    const msgs = store.getSnapshot().messages;
    expect(msgs.map((m) => m.content)).toEqual(["Concurrent notice"]);
    store.dispose();
  });

  it("notifies only the active streaming leaf and emits 0 meta notifications during text.delta", async () => {
    const store = new SessionStore("s1", makeMockTransport());
    store.applyEvent({ seq: 1, event: "run.started", payload: { request_id: "r1", prompt: "Hi" } }, true);
    store.applyEvent({ seq: 2, event: "text.delta", payload: { request_id: "r1", delta: "A" } }, true);

    const metaCalls = vi.fn();
    const r1LeafCalls = vi.fn();
    const otherLeafCalls = vi.fn();
    const unsubMeta = store.subscribeSessionMeta(metaCalls);
    const unsubR1 = store.subscribeStreamingLeaf("r1", r1LeafCalls);
    const unsubOther = store.subscribeStreamingLeaf("r2", otherLeafCalls);

    const initialMeta = store.getSessionMetaSnapshot();
    store.applyEvent({ seq: 3, event: "text.delta", payload: { request_id: "r1", delta: "B" } }, true);
    store.applyEvent({ seq: 4, event: "text.delta", payload: { request_id: "r1", delta: "C" } }, true);

    expect(metaCalls).toHaveBeenCalledTimes(0);
    expect(store.getSessionMetaSnapshot()).toBe(initialMeta);
    expect(r1LeafCalls).toHaveBeenCalledTimes(2);
    expect(otherLeafCalls).toHaveBeenCalledTimes(0);
    expect(store.getStreamingSnapshot("r1")?.content).toBe("ABC");

    unsubMeta();
    unsubR1();
    unsubOther();
    store.dispose();
  });

  it("sends after_seq and Last-Event-ID on HttpSseTransport subscribe", async () => {
    const encoder = new TextEncoder();
    const stream = new ReadableStream<Uint8Array>({
      start(controller) {
        controller.enqueue(encoder.encode('id: 12\nevent: text.delta\ndata: {"delta":"hi"}\n\n'));
        controller.close();
      },
    });
    const fetchSpy = vi.fn(async () => new Response(stream, { status: 200 }));
    vi.stubGlobal("fetch", fetchSpy);

    const transport = new HttpSseTransport({ baseUrl: "http://127.0.0.1:39418", token: "tok" });
    const received: number[] = [];
    await transport.subscribe("sess-1", 10, (env) => received.push(env.seq));

    expect(received).toEqual([12]);
    expect(fetchSpy).toHaveBeenCalledWith(
      "http://127.0.0.1:39418/v1/sessions/sess-1/events?after_seq=10",
      expect.objectContaining({
        headers: expect.objectContaining({
          "Last-Event-ID": "10",
          Authorization: "Bearer tok",
        }),
      }),
    );
    vi.unstubAllGlobals();
  });
});
