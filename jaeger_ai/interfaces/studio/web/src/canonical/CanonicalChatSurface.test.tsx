import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
import { MemorySubmissionJournal, type WebSocketLike } from "@jaeger/ui-protocol";
import { CanonicalChatSurface } from "./CanonicalChatSurface";
import { MemorySessionIdStore } from "./useCanonicalChat";

afterEach(() => {
  cleanup();
});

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

describe("CanonicalChatSurface", () => {
  it("retries an unacknowledged file submission with the same input_id after mid-stream reconnect", async () => {
    const sockets: FakeSocket[] = [];
    const journal = new MemorySubmissionJournal();

    render(
      <CanonicalChatSurface
        wsUrl="http://127.0.0.1:33418"
        initialModel="gpt-5.4-mini"
        journal={journal}
        maxReconnectDelayMs={500}
        webSocketFactory={() => {
          const s = new FakeSocket();
          sockets.push(s);
          return s;
        }}
      />,
    );

    const sock1 = sockets[0]!;
    await act(async () => {
      sock1.emitOpen();
      sock1.emitFrame({
        jsonrpc: "2.0",
        method: "event",
        params: {
          event: "gateway.ready",
          seq: 0,
          authority_epoch: 100,
          timestamp_ms: 1,
          payload: {
            protocol: "jaeger-gateway-v1",
            instance_id: "gw_unit",
            authority_epoch: 100,
            gateway_version: "1.0.8",
            capabilities: ["resumed_handshake"],
          },
        },
      });
    });

    // Respond to initial client.hello -> triggers session.create
    await act(async () => {
      const helloReq = sock1.sent.find((m) => m.method === "client.hello")!;
      sock1.emitFrame({
        jsonrpc: "2.0",
        id: helloReq.id,
        result: {
          instance_id: "gw_unit",
          authority_epoch: 100,
          server_requests_enabled: true,
          replays: [],
          open_requests: [],
        },
      });
    });

    await waitFor(() => expect(sock1.sent.some((m) => m.method === "session.create")).toBe(true));

    await act(async () => {
      const createReq = sock1.sent.find((m) => m.method === "session.create")!;
      sock1.emitFrame({
        jsonrpc: "2.0",
        id: createReq.id,
        result: {
          handle: {
            session_id: "sess_unit_1",
            instance_id: "gw_unit",
            authority_epoch: 100,
            revision: 1,
            execution_generation: 0,
            execution_state: "idle",
            title: "Canonical Chat",
            model: null,
            workspace: null,
            archived: false,
            updated_at: 1,
          },
          latest_seq: 0,
          messages: [],
          queued: [],
          open_requests: [],
        },
      });
    });

    await waitFor(() => expect(screen.getByTestId("canonical-session-id").textContent).toBe("sess_unit_1"));

    // Attach a real File object and submit
    const file = new File(["token=alpha\n"], "proof.txt", { type: "text/plain" });
    const fileInput = screen.getByTestId("canonical-file-input") as HTMLInputElement;
    await act(async () => {
      fireEvent.change(fileInput, { target: { files: [file] } });
    });
    await waitFor(() => expect(screen.getByTestId("canonical-attached-file").textContent).toContain("proof.txt"));

    fireEvent.change(screen.getByTestId("canonical-prompt-input"), {
      target: { value: "Verify proof file" },
    });
    await act(async () => {
      fireEvent.click(screen.getByTestId("canonical-send-btn"));
    });

    await waitFor(() => expect(sock1.sent.some((m) => m.method === "prompt.submit")).toBe(true));
    const firstSubmit = sock1.sent.find((m) => m.method === "prompt.submit")!;
    const firstParams = firstSubmit.params as Record<string, unknown>;
    const inputId = String(firstParams.input_id);
    expect(firstParams.model).toBe("gpt-5.4-mini");
    expect(firstParams.attachments).toEqual([
      { name: "proof.txt", mime_type: "text/plain", data_base64: btoa("token=alpha\n") },
    ]);

    // Drop sock1 BEFORE ACK arrives! Entry must remain in durable journal
    await act(async () => {
      sock1.close();
    });
    expect(journal.load().map((r) => r.input_id)).toEqual([inputId]);

    // Wait for automatic reconnect on sock2
    await waitFor(() => expect(sockets.length).toBeGreaterThanOrEqual(2), { timeout: 2000 });
    const sock2 = sockets[1]!;
    await act(async () => {
      sock2.emitOpen();
      sock2.emitFrame({
        jsonrpc: "2.0",
        method: "event",
        params: {
          event: "gateway.ready",
          seq: 0,
          authority_epoch: 100,
          timestamp_ms: 5,
          payload: {
            protocol: "jaeger-gateway-v1",
            instance_id: "gw_unit",
            authority_epoch: 100,
            gateway_version: "1.0.8",
            capabilities: ["resumed_handshake"],
          },
        },
      });
    });

    await waitFor(() => expect(sock2.sent.some((m) => m.method === "client.hello")).toBe(true));
    await act(async () => {
      const hello2 = sock2.sent.find((m) => m.method === "client.hello")!;
      sock2.emitFrame({
        jsonrpc: "2.0",
        id: hello2.id,
        result: {
          instance_id: "gw_unit",
          authority_epoch: 100,
          server_requests_enabled: true,
          replays: [
            {
              session_id: "sess_unit_1",
              authority_epoch: 100,
              latest_seq: 1,
              truncated: false,
              snapshot_required: false,
              events: [
                {
                  seq: 1,
                  event: "message.delta",
                  session_id: "sess_unit_1",
                  authority_epoch: 100,
                  execution_generation: 1,
                  timestamp_ms: 6,
                  payload: {
                    session_id: "sess_unit_1",
                    request_id: inputId,
                    execution_generation: 1,
                    delta: "Part 1 ",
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
    });

    // onHello automatically retries the exact same input_id + attachment + model
    await waitFor(() => expect(sock2.sent.some((m) => m.method === "prompt.submit")).toBe(true));
    const retrySubmit = sock2.sent.find((m) => m.method === "prompt.submit")!;
    expect(retrySubmit.params).toEqual(firstParams);

    await act(async () => {
      sock2.emitFrame({
        jsonrpc: "2.0",
        id: retrySubmit.id,
        result: {
          admitted: true,
          session_id: "sess_unit_1",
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
          event: "message.delta",
          seq: 2,
          authority_epoch: 100,
          session_id: "sess_unit_1",
          execution_generation: 1,
          timestamp_ms: 7,
          payload: {
            session_id: "sess_unit_1",
            request_id: inputId,
            execution_generation: 1,
            delta: "Part 2",
            channel: "answer",
          },
        },
      });
      sock2.emitFrame({
        jsonrpc: "2.0",
        method: "event",
        params: {
          event: "message.complete",
          seq: 3,
          authority_epoch: 100,
          session_id: "sess_unit_1",
          execution_generation: 1,
          timestamp_ms: 8,
          payload: {
            session_id: "sess_unit_1",
            request_id: inputId,
            execution_generation: 1,
            message_id: 2,
            content: "Part 1 Part 2",
            verdict: "complete",
            error: null,
          },
        },
      });
    });

    await waitFor(() => expect(journal.load()).toEqual([]));
    const rendered = screen.getAllByTestId("canonical-message");
    expect(rendered).toHaveLength(2);
    expect(rendered[0]?.getAttribute("data-role")).toBe("user");
    expect(rendered[1]?.getAttribute("data-role")).toBe("assistant");
    expect(rendered[1]?.textContent).toContain("Part 1 Part 2");
    expect(screen.getByTestId("canonical-replayed-count").textContent).toContain("1");
  });

  it("restores the active session and completed messages across an ordinary remount without ?session=", async () => {
    const sockets: FakeSocket[] = [];
    const journal = new MemorySubmissionJournal();
    const sessionStore = new MemorySessionIdStore();
    const factory = () => {
      const s = new FakeSocket();
      sockets.push(s);
      return s;
    };

    const first = render(
      <CanonicalChatSurface
        wsUrl="http://127.0.0.1:33418"
        journal={journal}
        sessionStore={sessionStore}
        webSocketFactory={factory}
      />,
    );

    const sock1 = sockets[0]!;
    await act(async () => {
      sock1.emitOpen();
      sock1.emitFrame({
        jsonrpc: "2.0",
        method: "event",
        params: {
          event: "gateway.ready",
          seq: 0,
          authority_epoch: 200,
          timestamp_ms: 1,
          payload: { protocol: "jaeger-gateway-v1", instance_id: "gw_r", authority_epoch: 200, gateway_version: "1.0.8" },
        },
      });
    });
    await act(async () => {
      const hello1 = sock1.sent.find((m) => m.method === "client.hello")!;
      sock1.emitFrame({
        jsonrpc: "2.0",
        id: hello1.id,
        result: { instance_id: "gw_r", authority_epoch: 200, replays: [], open_requests: [] },
      });
    });
    await waitFor(() => expect(sock1.sent.some((m) => m.method === "session.create")).toBe(true));
    await act(async () => {
      const createReq = sock1.sent.find((m) => m.method === "session.create")!;
      sock1.emitFrame({
        jsonrpc: "2.0",
        id: createReq.id,
        result: {
          handle: {
            session_id: "sess_refresh_1",
            instance_id: "gw_r",
            authority_epoch: 200,
            revision: 1,
            execution_generation: 0,
            execution_state: "idle",
            title: "Canonical Chat",
          },
          latest_seq: 0,
          messages: [],
          queued: [],
          open_requests: [],
        },
      });
    });

    await waitFor(() => expect(screen.getByTestId("canonical-session-id").textContent).toBe("sess_refresh_1"));
    expect(sessionStore.load()).toBe("sess_refresh_1");

    // Simulate ordinary Refresh (unmount + remount with NO initialSessionId, same sessionStore)
    first.unmount();

    render(
      <CanonicalChatSurface
        wsUrl="http://127.0.0.1:33418"
        journal={journal}
        sessionStore={sessionStore}
        webSocketFactory={factory}
      />,
    );

    const sock2 = sockets[1]!;
    await act(async () => {
      sock2.emitOpen();
      sock2.emitFrame({
        jsonrpc: "2.0",
        method: "event",
        params: {
          event: "gateway.ready",
          seq: 0,
          authority_epoch: 200,
          timestamp_ms: 10,
          payload: { protocol: "jaeger-gateway-v1", instance_id: "gw_r", authority_epoch: 200, gateway_version: "1.0.8" },
        },
      });
    });
    await act(async () => {
      const hello2 = sock2.sent.find((m) => m.method === "client.hello")!;
      sock2.emitFrame({
        jsonrpc: "2.0",
        id: hello2.id,
        result: { instance_id: "gw_r", authority_epoch: 200, replays: [], open_requests: [] },
      });
    });

    await waitFor(() => expect(sock2.sent.some((m) => m.method === "session.resume")).toBe(true));
    expect(sock2.sent.some((m) => m.method === "session.create")).toBe(false);

    await act(async () => {
      const resumeReq = sock2.sent.find((m) => m.method === "session.resume")!;
      expect((resumeReq.params as Record<string, unknown>).session_id).toBe("sess_refresh_1");
      sock2.emitFrame({
        jsonrpc: "2.0",
        id: resumeReq.id,
        result: {
          handle: {
            session_id: "sess_refresh_1",
            instance_id: "gw_r",
            authority_epoch: 200,
            revision: 2,
            execution_generation: 1,
            execution_state: "idle",
            title: "Canonical Chat",
          },
          latest_seq: 4,
          messages: [
            { id: 1, role: "user", content: "Saved question", created_at: 2, request_id: "req_1" },
            { id: 2, role: "assistant", content: "Saved reply", created_at: 3, request_id: "req_1" },
          ],
          queued: [],
          open_requests: [],
        },
      });
    });

    await waitFor(() => expect(screen.getAllByTestId("canonical-message")).toHaveLength(2));
    expect(screen.getByTestId("canonical-session-id").textContent).toBe("sess_refresh_1");
    expect(screen.getAllByTestId("canonical-message")[0]?.textContent).toContain("Saved question");
    expect(screen.getAllByTestId("canonical-message")[1]?.textContent).toContain("Saved reply");
  });
});
