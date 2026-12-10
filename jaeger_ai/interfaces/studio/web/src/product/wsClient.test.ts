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
});
