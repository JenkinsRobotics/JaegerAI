import { describe, expect, it } from "vitest";
import {
  buildCanonicalWsUrl,
  JaegerRpcError,
  JaegerWsClient,
  MemorySubmissionJournal,
  type WebSocketLike,
} from "@jaeger/ui-protocol";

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

describe("JaegerWsClient", () => {
  it("builds dedicated /v1/rpc/ws URLs cleanly without colliding with /v1/ws", () => {
    expect(buildCanonicalWsUrl("http://127.0.0.1:33418")).toBe("ws://127.0.0.1:33418/v1/rpc/ws");
    expect(buildCanonicalWsUrl("https://host.ts.net/", "tok 1")).toBe(
      "wss://host.ts.net/v1/rpc/ws?token=tok%201",
    );
  });

  it("persists submissions before send, retires on admit, and deduplicates seq on hello replay", async () => {
    const sock = new FakeSocket();
    const journal = new MemorySubmissionJournal();
    const seenEvents: Array<{ event: string; seq: number }> = [];

    const client = new JaegerWsClient({
      url: "http://127.0.0.1:33418",
      clientId: "test_ui",
      reconnect: false,
      journal,
      webSocketFactory: () => sock,
    });
    client.onEvent((frame) => {
      seenEvents.push({ event: frame.params.event, seq: frame.params.seq });
    });

    client.connect();
    sock.emitOpen();

    // Server sends gateway.ready -> client automatically sends client.hello
    sock.emitFrame({
      jsonrpc: "2.0",
      method: "event",
      params: {
        event: "gateway.ready",
        seq: 0,
        authority_epoch: 10,
        timestamp_ms: 1,
        payload: {
          protocol: "jaeger-gateway-v1",
          instance_id: "gw_test",
          authority_epoch: 10,
          gateway_version: "1.0.8",
          capabilities: ["resumed_handshake"],
        },
      },
    });
    expect(sock.sent[0]?.method).toBe("client.hello");
    sock.emitFrame({
      jsonrpc: "2.0",
      id: sock.sent[0]!.id,
      result: {
        instance_id: "gw_test",
        authority_epoch: 10,
        server_requests_enabled: true,
        replays: [],
        open_requests: [],
      },
    });

    // Submit prompt -> journal holds entry BEFORE reply, retires AFTER reply
    const submitPromise = client.submitPrompt({
      session_id: "s1",
      input_id: "in_1",
      prompt: "hello",
    });
    expect(client.getPendingSubmissions().map((r) => r.input_id)).toEqual(["in_1"]);
    const submitFrame = sock.sent[1]!;
    expect(submitFrame.method).toBe("prompt.submit");

    sock.emitFrame({
      jsonrpc: "2.0",
      id: submitFrame.id,
      result: {
        admitted: true,
        session_id: "s1",
        input_id: "in_1",
        request_id: "in_1",
        execution_generation: 1,
        queued: false,
        queue_position: 0,
        replayed: false,
        refusal_reason: null,
      },
    });
    const admitted = await submitPromise;
    expect(admitted.admitted).toBe(true);
    expect(client.getPendingSubmissions()).toEqual([]);

    // Monotonic seq deduplication: seq=1 delivered once, duplicate seq=1 dropped
    const deltaFrame = {
      jsonrpc: "2.0",
      method: "event",
      params: {
        event: "message.delta",
        seq: 1,
        authority_epoch: 10,
        session_id: "s1",
        execution_generation: 1,
        timestamp_ms: 2,
        payload: { session_id: "s1", request_id: "in_1", execution_generation: 1, delta: "Hi", channel: "answer" },
      },
    };
    sock.emitFrame(deltaFrame);
    sock.emitFrame(deltaFrame);
    expect(seenEvents.filter((e) => e.event === "message.delta")).toHaveLength(1);
    expect(client.getWatermark("s1")).toBe(1);

    // RPC validation error propagates typed JaegerRpcError
    const badCall = client.call("prompt.stop", { session_id: "s1", execution_generation: 0 });
    const stopFrame = sock.sent[2]!;
    sock.emitFrame({
      jsonrpc: "2.0",
      id: stopFrame.id,
      error: { code: 4001, message: "execution_generation: Input should be >= 1", field_path: "execution_generation" },
    });
    await expect(badCall).rejects.toBeInstanceOf(JaegerRpcError);
    client.close();
  });

  it("resets per-session watermarks on Gateway restart so boot-2 seq=1 deltas are never dropped", async () => {
    const sockets: FakeSocket[] = [];
    const seenDeltas: Array<{ seq: number; epoch: number; delta: string }> = [];
    const snapshotRequests: string[] = [];

    const client = new JaegerWsClient({
      url: "http://127.0.0.1:33418",
      clientId: "restart_ui",
      reconnect: false,
      journal: new MemorySubmissionJournal(),
      webSocketFactory: () => {
        const s = new FakeSocket();
        sockets.push(s);
        return s;
      },
    });
    client.onEvent((frame) => {
      if (frame.params.event === "message.delta") {
        const payload = frame.params.payload as { delta: string };
        seenDeltas.push({
          seq: frame.params.seq,
          epoch: frame.params.authority_epoch,
          delta: payload.delta,
        });
      }
    });
    client.onSnapshotRequired((sid) => snapshotRequests.push(sid));

    // Boot 1 (epoch 100): observe seq=1, seq=2, seq=3
    client.connect();
    const sock1 = sockets[0]!;
    sock1.emitOpen();
    sock1.emitFrame({
      jsonrpc: "2.0",
      method: "event",
      params: {
        event: "gateway.ready",
        seq: 0,
        authority_epoch: 100,
        timestamp_ms: 1,
        payload: { protocol: "jaeger-gateway-v1", instance_id: "gw_boot1", authority_epoch: 100, gateway_version: "1.0.8", capabilities: [] },
      },
    });
    for (const seq of [1, 2, 3]) {
      sock1.emitFrame({
        jsonrpc: "2.0",
        method: "event",
        params: {
          event: "message.delta",
          seq,
          authority_epoch: 100,
          session_id: "s1",
          execution_generation: 1,
          timestamp_ms: seq,
          payload: { session_id: "s1", request_id: "r1", execution_generation: 1, delta: `b1_${seq}`, channel: "answer" },
        },
      });
    }
    expect(client.getWatermark("s1")).toBe(3);

    // Gateway restarts -> socket 1 closes, client reconnects to Boot 2 (epoch 200, instance gw_boot2)
    sock1.close();
    client.connect();
    const sock2 = sockets[1]!;
    sock2.emitOpen();
    sock2.emitFrame({
      jsonrpc: "2.0",
      method: "event",
      params: {
        event: "gateway.ready",
        seq: 0,
        authority_epoch: 200,
        timestamp_ms: 10,
        payload: { protocol: "jaeger-gateway-v1", instance_id: "gw_boot2", authority_epoch: 200, gateway_version: "1.0.8", capabilities: [] },
      },
    });
    // Watermark must reset to 0 immediately for the new epoch
    expect(client.getWatermark("s1")).toBe(0);
    expect(sock2.sent[0]?.method).toBe("client.hello");
    expect((sock2.sent[0]?.params as Record<string, unknown>).authority_epoch).toBe(100);

    sock2.emitFrame({
      jsonrpc: "2.0",
      id: sock2.sent[0]!.id,
      result: {
        instance_id: "gw_boot2",
        authority_epoch: 200,
        server_requests_enabled: true,
        replays: [
          {
            session_id: "s1",
            authority_epoch: 200,
            latest_seq: 0,
            truncated: false,
            snapshot_required: true,
            events: [],
            error: null,
          },
        ],
        open_requests: [],
      },
    });
    await Promise.resolve();
    expect(snapshotRequests).toEqual(["s1"]);

    // Boot 2 emits its first new delta at seq=1 -> MUST be delivered, never dropped!
    sock2.emitFrame({
      jsonrpc: "2.0",
      method: "event",
      params: {
        event: "message.delta",
        seq: 1,
        authority_epoch: 200,
        session_id: "s1",
        execution_generation: 1,
        timestamp_ms: 11,
        payload: { session_id: "s1", request_id: "r2", execution_generation: 1, delta: "b2_first", channel: "answer" },
      },
    });
    expect(seenDeltas.at(-1)).toEqual({ seq: 1, epoch: 200, delta: "b2_first" });
    expect(client.getWatermark("s1")).toBe(1);
    client.close();
  });

  it("preserves attachments and model in the durable journal when ACK is lost mid-flight", async () => {
    const sockets: FakeSocket[] = [];
    const journal = new MemorySubmissionJournal();
    const client = new JaegerWsClient({
      url: "http://127.0.0.1:33418",
      clientId: "file_retry_ui",
      reconnect: false,
      journal,
      webSocketFactory: () => {
        const s = new FakeSocket();
        sockets.push(s);
        return s;
      },
    });

    client.connect();
    const sock1 = sockets[0]!;
    sock1.emitOpen();

    const submitParams = {
      session_id: "s1",
      input_id: "file_in_1",
      prompt: "check attachment",
      attachments: [{ name: "spec.txt", mime_type: "text/plain", data_base64: "cGF5bG9hZD0x" }],
      model: "gpt-5.4-mini",
    };

    const firstAttempt = client.submitPrompt(submitParams);
    // Socket disconnects BEFORE server ACK arrives
    sock1.close();
    await expect(firstAttempt).rejects.toThrow("WebSocket disconnected");

    // Durable journal retains exact input_id, attachments, and model for retry
    const pending = client.getPendingSubmissions();
    expect(pending).toHaveLength(1);
    expect(pending[0]?.input_id).toBe("file_in_1");
    expect(pending[0]?.attachments).toEqual(submitParams.attachments);
    expect(pending[0]?.model).toBe("gpt-5.4-mini");

    // Reconnect and retry from journal -> server replays admission and journal retires cleanly
    client.connect();
    const sock2 = sockets[1]!;
    sock2.emitOpen();
    const retryPromise = client.submitPrompt({
      session_id: pending[0]!.session_id,
      input_id: pending[0]!.input_id,
      prompt: pending[0]!.prompt,
      attachments: pending[0]!.attachments,
      model: pending[0]!.model,
    });
    const retryFrame = sock2.sent[0]!;
    expect(retryFrame.method).toBe("prompt.submit");
    sock2.emitFrame({
      jsonrpc: "2.0",
      id: retryFrame.id,
      result: {
        admitted: true,
        session_id: "s1",
        input_id: "file_in_1",
        request_id: "file_in_1",
        execution_generation: 1,
        queued: false,
        queue_position: 0,
        replayed: true,
        refusal_reason: null,
      },
    });
    const res = await retryPromise;
    expect(res.admitted).toBe(true);
    expect(res.replayed).toBe(true);
    expect(client.getPendingSubmissions()).toEqual([]);
    client.close();
  });
});
