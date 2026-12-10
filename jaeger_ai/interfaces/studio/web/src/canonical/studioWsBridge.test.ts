import { afterEach, describe, expect, it, vi } from "vitest";
import { MemorySubmissionJournal, type WebSocketLike } from "@jaeger/ui-protocol";
import type { GatewayActivityEvent, GatewayStreamCallbacks } from "../gatewayStreamManager";
import { StudioWsBridge, storedMessagesToStudioTurns, toGatewaySessionId } from "./studioWsBridge";
import {
  STUDIO_WS_FLAG_STORAGE_KEY,
  STUDIO_WS_URL_STORAGE_KEY,
  isStudioCanonicalWsEnabled,
  isStudioOperatorHostAvailable,
  resolveStudioGatewayWsUrl,
  setStudioCanonicalWsDefault,
  setStudioGatewayWsUrl,
  setStudioOperatorHostAvailable,
} from "./wsTransportFlag";

class FakeSocket implements WebSocketLike {
  readyState = 1;
  onopen: ((ev: unknown) => void) | null = null;
  onmessage: ((ev: { data: unknown }) => void) | null = null;
  onerror: ((ev: unknown) => void) | null = null;
  onclose: ((ev: unknown) => void) | null = null;
  sent: Array<Record<string, unknown>> = [];

  send(data: string): void {
    this.sent.push(JSON.parse(data) as Record<string, unknown>);
  }

  close(): void {
    this.readyState = 3;
    this.onclose?.({});
  }

  emitOpen(): void {
    this.onopen?.({});
  }

  emitFrame(frame: Record<string, unknown>): void {
    this.onmessage?.({ data: JSON.stringify(frame) });
  }
}

function makeFakeStorage(initial: Record<string, string> = {}): Pick<Storage, "getItem"> {
  return {
    getItem(key: string): string | null {
      return Object.prototype.hasOwnProperty.call(initial, key) ? initial[key]! : null;
    },
  };
}

function makeCallbacks(sessionId: string): {
  cb: GatewayStreamCallbacks;
  started: Array<{ sid: string; rid: string; prompt: string }>;
  deltas: Array<{ sid: string; rid: string; delta: string }>;
  finished: Array<{ sid: string; rid: string; opts: { content?: string; outcome: string; error?: string } }>;
  botEvents: number;
  getSeq: () => number;
} {
  let seq = 0;
  let streaming = false;
  const started: Array<{ sid: string; rid: string; prompt: string }> = [];
  const deltas: Array<{ sid: string; rid: string; delta: string }> = [];
  const finished: Array<{ sid: string; rid: string; opts: { content?: string; outcome: string; error?: string } }> = [];
  const state = { botEvents: 0 };

  const cb: GatewayStreamCallbacks = {
    getLastSeq: () => seq,
    setLastSeq: (_sid, next) => {
      seq = next;
    },
    isStreaming: () => streaming,
    getActiveSession: () => sessionId,
    onRunStarted: (sid, rid, prompt) => {
      streaming = true;
      started.push({ sid, rid, prompt });
    },
    onTextDelta: (sid, rid, delta) => {
      streaming = true;
      deltas.push({ sid, rid, delta });
    },
    onRunFinished: (sid, rid, opts) => {
      streaming = false;
      finished.push({ sid, rid, opts });
    },
    onBotEvent: () => {
      state.botEvents += 1;
    },
  };

  return {
    cb,
    started,
    deltas,
    finished,
    get botEvents() {
      return state.botEvents;
    },
    getSeq: () => seq,
  };
}

async function flushMicrotasks(turns = 6): Promise<void> {
  for (let i = 0; i < turns; i += 1) {
    await Promise.resolve();
  }
}

describe("wsTransportFlag", () => {
  afterEach(() => {
    setStudioGatewayWsUrl("");
    setStudioCanonicalWsDefault(true);
    setStudioOperatorHostAvailable(false);
  });

  it("is ON by default in 1.0.8 and respects explicit opt-out or host config", () => {
    expect(isStudioCanonicalWsEnabled("", makeFakeStorage())).toBe(true);
    expect(isStudioCanonicalWsEnabled("?foo=bar", makeFakeStorage())).toBe(true);
    expect(isStudioOperatorHostAvailable()).toBe(false);
    setStudioOperatorHostAvailable(true);
    expect(isStudioOperatorHostAvailable()).toBe(true);
    setStudioCanonicalWsDefault(false);
    expect(isStudioCanonicalWsEnabled("", makeFakeStorage())).toBe(false);
  });

  it("honors explicit query or localStorage overrides in both directions", () => {
    setStudioCanonicalWsDefault(false);
    expect(isStudioCanonicalWsEnabled("?ws_chat=1", makeFakeStorage())).toBe(true);
    expect(isStudioCanonicalWsEnabled("?transport=ws", makeFakeStorage())).toBe(true);
    expect(isStudioCanonicalWsEnabled("", makeFakeStorage({ [STUDIO_WS_FLAG_STORAGE_KEY]: "1" }))).toBe(true);
    setStudioCanonicalWsDefault(true);
    expect(
      isStudioCanonicalWsEnabled("", makeFakeStorage({ [STUDIO_WS_FLAG_STORAGE_KEY]: "0" })),
    ).toBe(false);
    expect(
      isStudioCanonicalWsEnabled("?ws_chat=0", makeFakeStorage({ [STUDIO_WS_FLAG_STORAGE_KEY]: "1" })),
    ).toBe(false);
    expect(
      isStudioCanonicalWsEnabled("?transport=sse", makeFakeStorage({ [STUDIO_WS_FLAG_STORAGE_KEY]: "1" })),
    ).toBe(false);
  });

  it("resolves Gateway WS URL with query > /ui/config > storage priority", () => {
    const storage = makeFakeStorage({ [STUDIO_WS_URL_STORAGE_KEY]: "ws://127.0.0.1:40000/v1/rpc/ws" });
    expect(resolveStudioGatewayWsUrl("", storage)).toBe("ws://127.0.0.1:40000/v1/rpc/ws");
    setStudioGatewayWsUrl("ws://127.0.0.1:33418/v1/rpc/ws");
    expect(resolveStudioGatewayWsUrl("", storage)).toBe("ws://127.0.0.1:33418/v1/rpc/ws");
    expect(resolveStudioGatewayWsUrl("?ws=ws://127.0.0.1:9999/v1/rpc/ws", storage)).toBe(
      "ws://127.0.0.1:9999/v1/rpc/ws",
    );
  });

  it("falls back to operator host HTTP/SSE on remote/HTTPS origins when Gateway WS URL is loopback", () => {
    setStudioOperatorHostAvailable(true);
    setStudioCanonicalWsDefault(true);
    setStudioGatewayWsUrl("ws://127.0.0.1:33418/v1/rpc/ws");

    // Local loopback stays on canonical WS
    expect(isStudioCanonicalWsEnabled("", makeFakeStorage(), { protocol: "http:", hostname: "127.0.0.1" })).toBe(true);
    expect(isStudioCanonicalWsEnabled("", makeFakeStorage(), { protocol: "http:", hostname: "localhost" })).toBe(true);

    // Remote Tailnet HTTPS falls back to same-origin operator host transport instead of failing Mixed Content
    expect(
      isStudioCanonicalWsEnabled("", makeFakeStorage(), { protocol: "https:", hostname: "mac.tail80f206.ts.net" }),
    ).toBe(false);
    // Remote LAN HTTP falls back when WS URL targets loopback 127.0.0.1
    expect(
      isStudioCanonicalWsEnabled("", makeFakeStorage(), { protocol: "http:", hostname: "192.168.1.50" }),
    ).toBe(false);
    // Explicit secure remote ?ws=wss://... stays on canonical WS
    expect(
      isStudioCanonicalWsEnabled(
        "?ws=wss://mac.tail80f206.ts.net/v1/rpc/ws",
        makeFakeStorage(),
        { protocol: "https:", hostname: "mac.tail80f206.ts.net" },
      ),
    ).toBe(true);
  });
});

describe("StudioWsBridge", () => {
  it("extracts bare Gateway session IDs from Studio gateway-* keys", () => {
    expect(toGatewaySessionId("gateway-sess_main")).toBe("sess_main");
    expect(toGatewaySessionId("gateway-")).toBeNull();
    expect(toGatewaySessionId("robot")).toBeNull();
  });

  it("bridges canonical streaming events, tool activity, and durable lost-ACK retry", async () => {
    const sockets: FakeSocket[] = [];
    const journal = new MemorySubmissionJournal();
    const activities: GatewayActivityEvent[] = [];
    const studioSid = "gateway-sess_studio_ws_1";
    const harness = makeCallbacks(studioSid);

    const bridge = new StudioWsBridge({
      urlResolver: () => "ws://127.0.0.1:33418/v1/rpc/ws",
      journal,
      maxReconnectDelayMs: 50,
      connectTimeoutMs: 2000,
      webSocketFactory: () => {
        const s = new FakeSocket();
        sockets.push(s);
        return s;
      },
    });

    bridge.attachSession(studioSid, harness.cb, (ev) => activities.push(ev));
    expect(sockets).toHaveLength(1);
    const sock1 = sockets[0]!;

    sock1.emitOpen();
    sock1.emitFrame({
      jsonrpc: "2.0",
      method: "event",
      params: {
        event: "gateway.ready",
        seq: 0,
        authority_epoch: 500,
        timestamp_ms: 1,
        payload: { protocol: "jaeger-gateway-v1", instance_id: "gw_bridge", authority_epoch: 500, gateway_version: "1.0.8" },
      },
    });
    await flushMicrotasks();

    const hello1 = sock1.sent.find((m) => m.method === "client.hello")!;
    // Cold load must NOT request seq=0 replay for previously completed turns.
    expect((hello1.params as { watermarks: Record<string, number> }).watermarks).toEqual({});

    sock1.emitFrame({
      jsonrpc: "2.0",
      id: hello1.id,
      result: { instance_id: "gw_bridge", authority_epoch: 500, replays: [], open_requests: [] },
    });
    await flushMicrotasks();

    // After hello, bridge subscribes at live tail via session.resume(after_seq=0, include_messages=false).
    const resume1 = sock1.sent.find((m) => m.method === "session.resume")!;
    expect(resume1.params).toEqual({ session_id: "sess_studio_ws_1", after_seq: 0, include_messages: false });
    sock1.emitFrame({
      jsonrpc: "2.0",
      id: resume1.id,
      result: {
        handle: {
          session_id: "sess_studio_ws_1",
          instance_id: "gw_bridge",
          authority_epoch: 500,
          revision: 1,
          execution_generation: 0,
          execution_state: "idle",
        },
        latest_seq: 10,
        messages: [],
        queued: [],
        open_requests: [],
      },
    });
    await flushMicrotasks();
    expect(harness.getSeq()).toBe(10);

    // Submit a prompt and drop the socket BEFORE ACK arrives
    const submitPromise = bridge.submitTurn({
      studioSessionId: studioSid,
      prompt: "Check build status",
      images: ["iVBORw0KGgo="],
    });
    await flushMicrotasks();
    const submit1 = sock1.sent.find((m) => m.method === "prompt.submit")!;
    const submit1Params = submit1.params as Record<string, unknown>;
    const inputId = String(submit1Params.input_id);
    expect(submit1Params.session_id).toBe("sess_studio_ws_1");
    expect(submit1Params.images).toEqual(["iVBORw0KGgo="]);

    sock1.close();
    const pendingRes = await submitPromise;
    expect(pendingRes.admitted).toBe(false);
    expect(pendingRes.pendingRetry).toBe(true);
    expect(pendingRes.requestId).toBe(inputId);
    expect(journal.load().map((r) => r.input_id)).toEqual([inputId]);

    // Wait for automatic reconnect on sock2
    await vi.waitFor(() => expect(sockets.length).toBeGreaterThanOrEqual(2), { timeout: 2000 });
    const sock2 = sockets[1]!;
    sock2.emitOpen();
    sock2.emitFrame({
      jsonrpc: "2.0",
      method: "event",
      params: {
        event: "gateway.ready",
        seq: 0,
        authority_epoch: 500,
        timestamp_ms: 20,
        payload: { protocol: "jaeger-gateway-v1", instance_id: "gw_bridge", authority_epoch: 500, gateway_version: "1.0.8" },
      },
    });
    await flushMicrotasks();

    const hello2 = sock2.sent.find((m) => m.method === "client.hello")!;
    expect((hello2.params as { watermarks: Record<string, number> }).watermarks).toEqual({
      sess_studio_ws_1: 10,
    });
    sock2.emitFrame({
      jsonrpc: "2.0",
      id: hello2.id,
      result: {
        instance_id: "gw_bridge",
        authority_epoch: 500,
        replays: [
          {
            session_id: "sess_studio_ws_1",
            authority_epoch: 500,
            latest_seq: 12,
            truncated: false,
            snapshot_required: false,
            events: [
              {
                seq: 11,
                event: "turn.state",
                session_id: "sess_studio_ws_1",
                authority_epoch: 500,
                execution_generation: 1,
                timestamp_ms: 21,
                payload: {
                  session_id: "sess_studio_ws_1",
                  request_id: inputId,
                  execution_generation: 1,
                  state: "running",
                  phase: "run.started",
                  queued_count: 0,
                },
              },
              {
                seq: 12,
                event: "message.delta",
                session_id: "sess_studio_ws_1",
                authority_epoch: 500,
                execution_generation: 1,
                timestamp_ms: 22,
                payload: {
                  session_id: "sess_studio_ws_1",
                  request_id: inputId,
                  execution_generation: 1,
                  delta: "Build is ",
                  channel: "answer",
                },
              },
            ],
            error: null,
          },
        ],
        open_requests: [],
      },
    });
    await flushMicrotasks();

    // Bridge retries prompt.submit with the EXACT same input_id & images
    const retrySubmit = sock2.sent.find((m) => m.method === "prompt.submit")!;
    expect(retrySubmit.params).toEqual(submit1Params);

    sock2.emitFrame({
      jsonrpc: "2.0",
      id: retrySubmit.id,
      result: {
        admitted: true,
        session_id: "sess_studio_ws_1",
        input_id: inputId,
        request_id: inputId,
        execution_generation: 1,
        queued: false,
        queue_position: 0,
        replayed: true,
        refusal_reason: null,
      },
    });
    sock2.emitFrame({
      jsonrpc: "2.0",
      method: "event",
      params: {
        event: "tool.start",
        seq: 13,
        authority_epoch: 500,
        session_id: "sess_studio_ws_1",
        execution_generation: 1,
        timestamp_ms: 23,
        payload: {
          session_id: "sess_studio_ws_1",
          request_id: inputId,
          execution_generation: 1,
          call_id: "c1",
          tool_name: "run_tests",
          step: 1,
          summary: "Running tests",
          arguments: {},
        },
      },
    });
    sock2.emitFrame({
      jsonrpc: "2.0",
      method: "event",
      params: {
        event: "tool.complete",
        seq: 14,
        authority_epoch: 500,
        session_id: "sess_studio_ws_1",
        execution_generation: 1,
        timestamp_ms: 24,
        payload: {
          session_id: "sess_studio_ws_1",
          request_id: inputId,
          execution_generation: 1,
          call_id: "c1",
          tool_name: "run_tests",
          step: 1,
          ok: true,
          output_preview: "green",
          error: null,
          duration_ms: 42,
        },
      },
    });
    sock2.emitFrame({
      jsonrpc: "2.0",
      method: "event",
      params: {
        event: "message.delta",
        seq: 15,
        authority_epoch: 500,
        session_id: "sess_studio_ws_1",
        execution_generation: 1,
        timestamp_ms: 25,
        payload: {
          session_id: "sess_studio_ws_1",
          request_id: inputId,
          execution_generation: 1,
          delta: "green.",
          channel: "answer",
        },
      },
    });
    sock2.emitFrame({
      jsonrpc: "2.0",
      method: "event",
      params: {
        event: "message.complete",
        seq: 16,
        authority_epoch: 500,
        session_id: "sess_studio_ws_1",
        execution_generation: 1,
        timestamp_ms: 26,
        payload: {
          session_id: "sess_studio_ws_1",
          request_id: inputId,
          execution_generation: 1,
          message_id: 2,
          content: "Build is green.",
          verdict: "complete",
          error: null,
        },
      },
    });
    await flushMicrotasks();

    expect(journal.load()).toEqual([]);
    expect(harness.started).toEqual([{ sid: studioSid, rid: inputId, prompt: "Check build status" }]);
    expect(harness.deltas).toEqual([
      { sid: studioSid, rid: inputId, delta: "Build is " },
      { sid: studioSid, rid: inputId, delta: "green." },
    ]);
    expect(harness.finished).toEqual([
      { sid: studioSid, rid: inputId, opts: { content: "Build is green.", outcome: "completed", error: undefined } },
    ]);
    expect(activities.map((a) => a.type)).toEqual([
      "run.started",
      "tool.started",
      "tool.completed",
      "run.completed",
    ]);

    bridge.closeAll();
  });

  it("throws truthfully and retires journal on explicit Gateway refusal", async () => {
    const sockets: FakeSocket[] = [];
    const journal = new MemorySubmissionJournal();
    const bridge = new StudioWsBridge({
      urlResolver: () => "ws://127.0.0.1:33418/v1/rpc/ws",
      journal,
      webSocketFactory: () => {
        const s = new FakeSocket();
        sockets.push(s);
        return s;
      },
    });

    const p = bridge.submitTurn({ studioSessionId: "gateway-sess_refuse", prompt: "hello" });
    await flushMicrotasks();
    const sock = sockets[0]!;
    sock.emitOpen();
    sock.emitFrame({
      jsonrpc: "2.0",
      method: "event",
      params: {
        event: "gateway.ready",
        seq: 0,
        authority_epoch: 600,
        timestamp_ms: 1,
        payload: { protocol: "jaeger-gateway-v1", instance_id: "gw_r", authority_epoch: 600, gateway_version: "1.0.8" },
      },
    });
    await flushMicrotasks();
    const hello = sock.sent.find((m) => m.method === "client.hello")!;
    sock.emitFrame({
      jsonrpc: "2.0",
      id: hello.id,
      result: { instance_id: "gw_r", authority_epoch: 600, replays: [], open_requests: [] },
    });
    await flushMicrotasks();

    const submit = sock.sent.find((m) => m.method === "prompt.submit")!;
    const inputId = String((submit.params as Record<string, unknown>).input_id);
    sock.emitFrame({
      jsonrpc: "2.0",
      id: submit.id,
      result: {
        admitted: false,
        session_id: "sess_refuse",
        input_id: inputId,
        request_id: inputId,
        execution_generation: 0,
        queued: false,
        queue_position: 0,
        replayed: false,
        refusal_reason: "attachment_write_failed: disk full",
      },
    });

    await expect(p).rejects.toThrow("attachment_write_failed: disk full");
    expect(journal.load()).toEqual([]);
    bridge.closeAll();
  });

  it("targets prompt.stop to the exact tab session and execution_generation", async () => {
    const sockets: FakeSocket[] = [];
    const bridge = new StudioWsBridge({
      urlResolver: () => "ws://127.0.0.1:33418/v1/rpc/ws",
      journal: new MemorySubmissionJournal(),
      webSocketFactory: () => {
        const s = new FakeSocket();
        sockets.push(s);
        return s;
      },
    });
    const cbA = makeCallbacks("gateway-sess_tab_a");
    const cbB = makeCallbacks("gateway-sess_tab_b");
    bridge.attachSession("gateway-sess_tab_a", cbA.cb, () => {});
    bridge.attachSession("gateway-sess_tab_b", cbB.cb, () => {});

    const sock = sockets[0]!;
    sock.emitOpen();
    sock.emitFrame({
      jsonrpc: "2.0",
      method: "event",
      params: {
        event: "gateway.ready",
        seq: 0,
        authority_epoch: 700,
        timestamp_ms: 1,
        payload: { protocol: "jaeger-gateway-v1", instance_id: "gw_stop", authority_epoch: 700, gateway_version: "1.0.8" },
      },
    });
    await flushMicrotasks();
    const hello = sock.sent.find((m) => m.method === "client.hello")!;
    sock.emitFrame({
      jsonrpc: "2.0",
      id: hello.id,
      result: { instance_id: "gw_stop", authority_epoch: 700, replays: [], open_requests: [] },
    });
    await flushMicrotasks();

    // Tab A is on generation 2, Tab B is on generation 4
    sock.emitFrame({
      jsonrpc: "2.0",
      method: "event",
      params: {
        event: "turn.state",
        seq: 1,
        authority_epoch: 700,
        session_id: "sess_tab_a",
        execution_generation: 2,
        timestamp_ms: 2,
        payload: { session_id: "sess_tab_a", request_id: "req_a", execution_generation: 2, state: "running", phase: "run.started" },
      },
    });
    sock.emitFrame({
      jsonrpc: "2.0",
      method: "event",
      params: {
        event: "turn.state",
        seq: 1,
        authority_epoch: 700,
        session_id: "sess_tab_b",
        execution_generation: 4,
        timestamp_ms: 3,
        payload: { session_id: "sess_tab_b", request_id: "req_b", execution_generation: 4, state: "running", phase: "run.started" },
      },
    });

    const stopPromise = bridge.stopTurn("gateway-sess_tab_b");
    await flushMicrotasks();
    const stopReq = sock.sent.find((m) => m.method === "prompt.stop")!;
    expect(stopReq.params).toEqual({ session_id: "sess_tab_b", execution_generation: 4 });
    sock.emitFrame({
      jsonrpc: "2.0",
      id: stopReq.id,
      result: { ok: true, session_id: "sess_tab_b", execution_generation: 4, detail: "Stopped" },
    });
    const stopRes = await stopPromise;
    expect(stopRes.ok).toBe(true);
    expect(bridge.isSessionRunning("gateway-sess_tab_a")).toBe(true);
    bridge.closeAll();
  });

  it("tracks live request.open approvals, recovers via hello open_requests, and sends request.respond", async () => {
    const sockets: FakeSocket[] = [];
    const seen: number[] = [];
    const bridge = new StudioWsBridge({
      urlResolver: () => "ws://127.0.0.1:33418/v1/rpc/ws",
      journal: new MemorySubmissionJournal(),
      webSocketFactory: () => {
        const s = new FakeSocket();
        sockets.push(s);
        return s;
      },
    });
    bridge.subscribeApprovals((rows) => seen.push(rows.length));
    const cb = makeCallbacks("gateway-sess_appr");
    bridge.attachSession("gateway-sess_appr", cb.cb, () => {});

    const sock = sockets[0]!;
    sock.emitOpen();
    sock.emitFrame({
      jsonrpc: "2.0",
      method: "event",
      params: {
        event: "gateway.ready",
        seq: 0,
        authority_epoch: 800,
        timestamp_ms: 1,
        payload: { protocol: "jaeger-gateway-v1", instance_id: "gw_ap", authority_epoch: 800, gateway_version: "1.0.8" },
      },
    });
    await flushMicrotasks();
    const hello = sock.sent.find((m) => m.method === "client.hello")!;
    sock.emitFrame({
      jsonrpc: "2.0",
      id: hello.id,
      result: {
        instance_id: "gw_ap",
        authority_epoch: 800,
        replays: [],
        open_requests: [
          {
            kind: "approval",
            prompt_id: "appr_1",
            session_id: "sess_appr",
            execution_generation: 3,
            created_at: 100,
            approval: {
              prompt_id: "appr_1",
              session_id: "sess_appr",
              execution_generation: 3,
              tool_name: "shell",
              summary: "Run deploy script",
              choices: ["approve", "deny"],
            },
            clarify: null,
          },
        ],
      },
    });
    await flushMicrotasks();

    expect(bridge.getPendingApprovals("gateway-sess_appr")).toHaveLength(1);
    const respPromise = bridge.respondApproval("appr_1", "approve");
    await flushMicrotasks();
    const respondReq = sock.sent.find((m) => m.method === "request.respond")!;
    expect(respondReq.params).toEqual({
      prompt_id: "appr_1",
      session_id: "sess_appr",
      execution_generation: 3,
      payload: { decision: "approve" },
    });
    sock.emitFrame({
      jsonrpc: "2.0",
      id: respondReq.id,
      result: { ok: true, prompt_id: "appr_1", status: "approved" },
    });
    await respPromise;
    expect(bridge.getPendingApprovals("gateway-sess_appr")).toHaveLength(0);
    expect(seen).toContain(1);
    expect(seen.at(-1)).toBe(0);

    const turns = storedMessagesToStudioTurns([
      { id: 1, role: "user", content: "hi", created_at: 1, request_id: "r1" },
      { id: 2, role: "assistant", content: "stopped", created_at: 2, request_id: "r1", metadata: { verdict: "cancelled" } },
    ]);
    expect(turns).toHaveLength(1);
    expect(turns[0]?.outcome).toBe("interrupted");
    bridge.closeAll();
  });

  it("ensures a bot session via session.resume fallback to session.create without legacy HTTP", async () => {
    const sockets: FakeSocket[] = [];
    const bridge = new StudioWsBridge({
      urlResolver: () => "ws://127.0.0.1:33418/v1/rpc/ws",
      journal: new MemorySubmissionJournal(),
      webSocketFactory: () => {
        const s = new FakeSocket();
        sockets.push(s);
        return s;
      },
    });
    const ensurePromise = bridge.ensureBotSession("gemini", "Direct Chat · Gemini");
    await flushMicrotasks();

    const sock = sockets[0]!;
    sock.emitOpen();
    sock.emitFrame({
      jsonrpc: "2.0",
      method: "event",
      params: {
        event: "gateway.ready",
        seq: 0,
        authority_epoch: 900,
        timestamp_ms: 1,
        payload: { protocol: "jaeger-gateway-v1", instance_id: "gw_bot", authority_epoch: 900, gateway_version: "1.0.8" },
      },
    });
    await flushMicrotasks();
    const hello = sock.sent.find((m) => m.method === "client.hello")!;
    sock.emitFrame({
      jsonrpc: "2.0",
      id: hello.id,
      result: { instance_id: "gw_bot", authority_epoch: 900, replays: [], open_requests: [] },
    });
    await flushMicrotasks();

    const resumeReq = sock.sent.find((m) => m.method === "session.resume")!;
    expect(resumeReq.params).toMatchObject({ session_id: "sess_bot_gemini" });
    sock.emitFrame({
      jsonrpc: "2.0",
      id: resumeReq.id,
      error: { code: 4004, message: "Session not found: sess_bot_gemini" },
    });
    await flushMicrotasks();

    const createReq = sock.sent.find((m) => m.method === "session.create")!;
    expect(createReq.params).toEqual({
      title: "Direct Chat · Gemini",
      source: "web",
      session_id: "sess_bot_gemini",
    });
    sock.emitFrame({
      jsonrpc: "2.0",
      id: createReq.id,
      result: {
        handle: {
          session_id: "sess_bot_gemini",
          instance_id: "gw_bot",
          authority_epoch: 900,
          revision: 1,
          execution_generation: 0,
          execution_state: "idle",
          title: "Direct Chat · Gemini",
        },
        latest_seq: 0,
        messages: [],
        queued: [],
        open_requests: [],
      },
    });

    const snap = await ensurePromise;
    expect(snap.handle.session_id).toBe("sess_bot_gemini");
    bridge.closeAll();
  });
});
