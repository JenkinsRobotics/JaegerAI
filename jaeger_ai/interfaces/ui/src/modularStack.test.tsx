import { describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";
import {
  SeqCursor,
  createInitialSessionState,
  parseSSEChunk,
  reduceSessionEvent,
} from "@jaeger/ui-protocol";
import {
  SessionStore,
  StreamingDeltaBatcher,
  WkWebViewBridgeTransport,
  type BridgeRpcHost,
} from "@jaeger/ui-sdk";
import {
  ApprovalCard,
  CommandPalette,
  ContextXrayBar,
  ScrollFollowMachine,
  StreamingMarkdown,
  StudioTimeline,
  ThinkingDisclosure,
  ToolCallCard,
} from "@jaeger/ui-kit";
import { AvatarStage } from "@jaeger/ui-avatar";
import { JAEGER_DESTINATIONS, JaegerApp, getDestination } from "@jaeger/ui-features";

describe("100% Modular @jaeger/ui-* Frontend Stack", () => {
  it("@jaeger/ui-protocol: SeqCursor, SSE parser, and versioned session reducer", () => {
    const cursor = new SeqCursor(0);
    expect(cursor.advance(1).accepted).toBe(true);
    expect(cursor.advance(1).accepted).toBe(false);
    expect(cursor.advance(4).gapDetected).toBe(true);
    expect(cursor.lastEventIdHeader).toBe("4");

    const parsed = parseSSEChunk('id: 5\nevent: text.delta\ndata: {"delta":"hello"}\n\n');
    expect(parsed.frames).toEqual([{ id: "5", event: "text.delta", data: { delta: "hello" } }]);

    let state = createInitialSessionState("s1");
    state = reduceSessionEvent(state, { seq: 1, event: "run.started", payload: { request_id: "r1" } });
    state = reduceSessionEvent(state, { seq: 2, event: "thinking.delta", payload: { delta: "Plan...", request_id: "r1" } });
    state = reduceSessionEvent(state, { seq: 3, event: "tool.started", payload: { call_id: "c1", tool: "read_file", request_id: "r1" } });
    state = reduceSessionEvent(state, { seq: 4, event: "tool.completed", payload: { call_id: "c1", tool: "read_file", output: "ok", request_id: "r1" } });
    state = reduceSessionEvent(state, { seq: 5, event: "text.delta", payload: { delta: "Done!", request_id: "r1" } });
    state = reduceSessionEvent(state, { seq: 6, event: "run.completed", payload: { request_id: "r1" } });

    expect(state.status).toBe("completed");
    expect(state.messages[0].content).toBe("Done!");
    expect(state.messages[0].parts.map((p) => p.type)).toEqual(["thinking", "tool", "text"]);
    expect(state.messages[0].parts[0].type === "thinking" && state.messages[0].parts[0].streaming).toBe(false);
  });

  it("@jaeger/ui-sdk: write-ahead SessionStore, rollback, and delta batcher", async () => {
    const flushed: string[][] = [];
    const batcher = new StreamingDeltaBatcher<string>((items) => flushed.push(items));
    batcher.push("a");
    batcher.push("b");
    batcher.flushNow();
    expect(flushed).toEqual([["a", "b"]]);
    batcher.dispose();

    const host: BridgeRpcHost = {
      invoke: vi.fn(async (method: string) =>
        method === "runs.submit" ? { request_id: "req-1", status: "queued" } : [],
      ) as unknown as BridgeRpcHost["invoke"],
      onEvent: () => () => {},
    };
    const store = new SessionStore("s-mac", new WkWebViewBridgeTransport(host));
    expect(await store.sendPrompt("Build modular UI", "req-1")).toBe("req-1");
    expect(store.getSnapshot().messages[0].optimistic).toBe(false);
  });

  it("keeps scheduled notices separate from the current run and deduplicates history replay", () => {
    let state = createInitialSessionState("s1");
    const event = (seq: number, name: string, payload: Record<string, unknown>) => {
      state = reduceSessionEvent(state, { seq, event: name, payload });
    };
    event(1, "run.started", { request_id: "foreground", prompt: "Question" });
    event(2, "text.delta", { request_id: "foreground", delta: "Owner " });
    event(3, "scheduled.result", { message_id: 42, content: "Report" });
    expect(state.status).toBe("running");
    event(4, "text.delta", { request_id: "foreground", delta: "reply" });
    event(5, "scheduled.result", { message_id: 42, content: "Report" });
    expect(state.messages.map((m) => m.content)).toEqual(["Question", "Owner reply", "Report"]);
    expect(state.messages[2]).toMatchObject({ id: "hist_42", record_id: 42, background: true });
    event(6, "run.completed", { request_id: "foreground", content: "Owner reply" });
    expect(state.status).toBe("completed");
  });

  it("keeps saved turns and gives a new stream its own user and assistant entries", () => {
    const host: BridgeRpcHost = {
      invoke: vi.fn(async () => []) as unknown as BridgeRpcHost["invoke"],
      onEvent: () => () => {},
    };
    const store = new SessionStore("s1", new WkWebViewBridgeTransport(host));
    store.reconcileHistory([{
      id: "asst_r1", session_id: "s1", request_id: "r1",
      role: "assistant", content: "Saved", parts: [{ type: "text", text: "Saved" }], created_at: 1,
    }], 10);
    store.applyEvent({ seq: 11, event: "text.delta", payload: { request_id: "r1", delta: "Duplicate" } }, true);
    store.applyEvent({ seq: 12, event: "run.started", payload: { request_id: "r2", prompt: "Next" } }, true);
    store.applyEvent({ seq: 13, event: "text.delta", payload: { request_id: "r2", delta: "Reply" } }, true);
    store.applyEvent({ seq: 14, event: "run.completed", payload: { request_id: "r2", content: "Reply" } }, true);
    expect(store.getSnapshot().messages.map((message) => [message.role, message.content])).toEqual([
      ["assistant", "Saved"], ["user", "Next"], ["assistant", "Reply"],
    ]);
    store.dispose();
  });

  it("opens live disclosures independently and collapses them as activity moves on", () => {
    const cards = (reasoning: boolean, tools: boolean) => (
      <>
        <ThinkingDisclosure autoOpen={reasoning} part={{ type: "thinking", text: "Live reasoning text" }} />
        <ToolCallCard autoOpen={tools} part={{ type: "tool", callId: "live", toolName: "read_file", status: "completed", output: "Live tool output" }} />
      </>
    );
    const view = render(cards(true, false));
    expect(screen.queryByText("Live reasoning text")).not.toBeNull();
    expect(screen.queryByText("Live tool output")).toBeNull();
    view.rerender(cards(false, true));
    expect(screen.queryByText("Live reasoning text")).toBeNull();
    expect(screen.queryByText("Live tool output")).not.toBeNull();
    view.rerender(cards(false, false));
    expect(screen.queryByText("Live tool output")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: /read_file/ }));
    expect(screen.queryByText("Live tool output")).not.toBeNull();
  });

  it("@jaeger/ui-kit: ScrollFollowMachine and pure --jg-* UI primitives", () => {
    const sm = new ScrollFollowMachine();
    sm.transition({ type: "USER_SCROLL_UP" });
    sm.transition({ type: "CONTENT_APPENDED" });
    expect(sm.state).toBe("NEW_CONTENT_BELOW");
    sm.transition({ type: "JUMP_REQUESTED" });
    expect(sm.shouldAutoScroll).toBe(true);
    sm.transition({ type: "REACHED_BOTTOM" });
    expect(sm.state).toBe("FOLLOWING");

    const onDecision = vi.fn();
    render(
      <div>
        <ThinkingDisclosure part={{ type: "thinking", text: "Step 1", durationMs: 1200 }} />
        <ToolCallCard part={{ type: "tool", callId: "t1", toolName: "shell", status: "completed", output: "ok" }} />
        <ApprovalCard
          approval={{ type: "approval", approvalId: "a1", toolName: "shell", prompt: "Allow?", status: "pending" }}
          onDecision={onDecision}
        />
      </div>,
    );
    fireEvent.click(screen.getByText("Approve"));
    expect(onDecision).toHaveBeenCalledWith("a1", "approve");
  });

  it("@jaeger/ui-features: renders JaegerApp with all 5 destinations", () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => ({
        ok: true,
        json: async () => ({ sessions: [], tools: [], workflows: [], facts: [], models: [], all_green: true }),
      })),
    );
    expect(JAEGER_DESTINATIONS.map((d) => d.id)).toEqual(["chat", "tasks", "tools", "memory", "settings"]);
    expect(getDestination("chat").authoritativeOwner).toBe("gateway");
    render(<JaegerApp />);
    expect(screen.getByTestId("jaeger-modular-app")).toBeTruthy();
    expect(screen.getByRole("link", { name: "Chat" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Approval mode" })).toBeTruthy();
    vi.unstubAllGlobals();
  });

  it("@jaeger/ui-features: switches approval mode via composer popover and PUT /v1/execution-mode", async () => {
    window.localStorage.clear();
    const calls: Array<{ url: string; method: string; body?: string }> = [];
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input);
        const method = init?.method || "GET";
        calls.push({ url, method, body: typeof init?.body === "string" ? init.body : undefined });
        if (url.includes("/v1/execution-mode") && method === "PUT") {
          const parsed = JSON.parse(String(init?.body || "{}"));
          return {
            ok: true,
            json: async () => ({ ok: true, autonomy_mode: parsed.autonomy_mode, elevated: parsed.autonomy_mode === "full_access" }),
          };
        }
        return {
          ok: true,
          json: async () => ({ sessions: [], tools: [], workflows: [], facts: [], models: [], all_green: true, autonomy_mode: "workspace_sandbox" }),
        };
      }),
    );
    render(<JaegerApp />);
    fireEvent.click(screen.getByRole("button", { name: "Approval mode" }));
    expect(screen.getByText("How should Jaeger actions be approved?")).toBeTruthy();
    expect(screen.getByText("Ask for approval")).toBeTruthy();
    expect(screen.getByText("Full access")).toBeTruthy();
    fireEvent.click(screen.getByRole("menuitemradio", { name: /Full access/i }));
    await vi.waitFor(() => {
      expect(calls.some((c) => c.url.includes("/v1/execution-mode") && c.method === "PUT" && c.body?.includes("full_access"))).toBe(true);
    });
    // Clicking "+ New Topic" starts a fresh non-destructive context on the continuous thread
    fireEvent.click(screen.getByRole("button", { name: /New Topic/i }));
    await vi.waitFor(() => {
      expect(calls.some((c) => c.url.includes("/reset") && c.method === "POST")).toBe(true);
    });
    expect(await screen.findByText(/Fresh topic started/i)).toBeTruthy();
    vi.unstubAllGlobals();
  });

  it("@jaeger/ui-features: queues, steers, and stops while Jaeger is actively running", async () => {
    window.localStorage.clear();
    const calls: Array<{ url: string; method: string; body?: string }> = [];
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input);
        const method = init?.method || "GET";
        calls.push({ url, method, body: typeof init?.body === "string" ? init.body : undefined });
        if (url.includes("/v1/chat/session")) {
          return { ok: true, json: async () => ({ session: { session_id: "sess-busy" } }) };
        }
        if (url.includes("/messages")) {
          return { ok: true, json: async () => ({ messages: [], has_older: false, after_seq: 0 }) };
        }
        if (url.includes("/v1/sessions/sess-busy/events")) {
          return await new Promise<Response>((_, reject) => {
            init?.signal?.addEventListener("abort", () => reject(new DOMException("Aborted", "AbortError")));
          });
        }
        if (url.includes("/v1/sessions/sess-busy/queue") && method === "GET") {
          return { ok: true, json: async () => ({ ok: true, active: true, queue: [] }) };
        }
        if (url.includes("/v1/sessions/sess-busy/runs") && method === "POST") {
          const parsed = JSON.parse(String(init?.body || "{}"));
          return {
            ok: true,
            json: async () => ({
              ok: true,
              request_id: parsed.request_id || "req_q1",
              status: "queued",
              queue: [{ request_id: parsed.request_id || "req_q1", prompt: parsed.prompt }],
            }),
          };
        }
        if (url.includes("/v1/sessions/sess-busy/steer") && method === "POST") {
          return { ok: true, json: async () => ({ ok: true, steered: true }) };
        }
        if (url.includes("/v1/sessions/sess-busy/cancel") && method === "POST") {
          return { ok: true, json: async () => ({ ok: true, cancelled: true }) };
        }
        return { ok: true, json: async () => ({ sessions: [], tools: [], workflows: [], facts: [], models: [], all_green: true }) };
      }),
    );

    render(<JaegerApp />);
    // Wait until session is ready and active run is detected from /queue
    const queueBtn = await screen.findByRole("button", { name: "Queue" });
    const steerBtn = screen.getByRole("button", { name: "Steer" });
    const stopBtn = screen.getByRole("button", { name: "Stop" });
    expect(queueBtn).toBeTruthy();
    expect(steerBtn).toBeTruthy();
    expect(stopBtn).toBeTruthy();

    // Composer stays unlocked while running: queue a follow-up message
    const box = screen.getByLabelText("Message Jaeger");
    fireEvent.change(box, { target: { value: "Check RackPC next" } });
    fireEvent.click(queueBtn);
    await vi.waitFor(() => {
      expect(calls.some((c) => c.url.includes("/runs") && c.body?.includes("Check RackPC next"))).toBe(true);
    });
    expect(await screen.findByText("Check RackPC next")).toBeTruthy();

    // Send a live steer mid-run
    fireEvent.change(box, { target: { value: "Use port 8790 instead" } });
    fireEvent.click(steerBtn);
    await vi.waitFor(() => {
      expect(calls.some((c) => c.url.includes("/steer") && c.body?.includes("Use port 8790 instead"))).toBe(true);
    });

    // Click Stop to cancel active run cleanly
    fireEvent.click(stopBtn);
    await vi.waitFor(() => {
      expect(calls.some((c) => c.url.includes("/cancel") && c.method === "POST")).toBe(true);
    });
    vi.unstubAllGlobals();
  });

  it("@jaeger/ui-features: supports all 4 Antigravity sidebar states from the top header bar", async () => {
    window.localStorage.clear();
    window.history.pushState(null, "", "/");
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input);
        if (url.includes("/v1/chat/session")) {
          return { ok: true, json: async () => ({ session: { session_id: "sess-shell" } }) };
        }
        if (url.includes("/messages")) {
          return { ok: true, json: async () => ({ messages: [], has_older: false, after_seq: 0 }) };
        }
        if (url.includes("/v1/chat/topics")) {
          return { ok: true, json: async () => ({ topics: [] }) };
        }
        if (url.includes("/v1/workflows")) {
          return {
            ok: true,
            json: async () => ({
              workflows: [
                { run_id: "wf-1", name: "Nightly Repo Audit", status: "running", total_steps: 3, next_ready: ["scan"] },
              ],
            }),
          };
        }
        return { ok: true, json: async () => ({ sessions: [], tools: [], workflows: [], facts: [], models: [], all_green: true }) };
      }),
    );

    render(<JaegerApp />);
    const shell = screen.getByTestId("jaeger-modular-app");
    const leftToggle = screen.getByRole("button", { name: "Toggle left sidebar" });
    const rightToggle = screen.getByRole("button", { name: "Toggle right sidebar" });

    // Both sidebar toggles live in the top header bar, never trapped inside the checkpoint rail
    const header = screen.getByRole("banner", { name: "Jaeger toolbar" });
    expect(header.contains(leftToggle)).toBe(true);
    expect(header.contains(rightToggle)).toBe(true);
    expect(screen.queryByRole("button", { name: "Conversation tracker" })).toBeNull();

    // State 1 (initial): Left open, Right closed
    expect(shell.getAttribute("data-left-open")).toBe("true");
    expect(shell.getAttribute("data-right-open")).toBe("false");
    expect(screen.getByRole("link", { name: "Settings" })).toBeVisible();

    // Switch Left Sidebar to Checkpoints tab -> Conversation tracker renders inside left sidebar
    fireEvent.click(screen.getByRole("tab", { name: "Checkpoints" }));
    expect(screen.getByRole("heading", { name: "Conversation tracker" })).toBeVisible();
    fireEvent.click(screen.getByRole("tab", { name: "Workspace" }));
    expect(screen.getByRole("link", { name: "Chat" })).toBeVisible();

    // State 2: Both sidebars open (Left + Right simultaneously)
    fireEvent.click(rightToggle);
    expect(shell.getAttribute("data-left-open")).toBe("true");
    expect(shell.getAttribute("data-right-open")).toBe("true");
    expect(screen.getByRole("complementary", { name: "Workspace inspector" })).toBeVisible();
    expect(await screen.findByText("Nightly Repo Audit")).toBeVisible();

    // Search inside right sidebar filters destinations
    const rightSearch = screen.getByRole("searchbox", { name: "Search tabs, tools, tasks and more" });
    fireEvent.change(rightSearch, { target: { value: "Droid" } });
    expect(screen.getByText("Matching Tabs")).toBeVisible();

    // Right sidebar stays available across non-chat destinations and tabs (Avatar, Mind)
    fireEvent.click(screen.getByRole("tab", { name: "Mind" }));
    expect(screen.getByText("24/7 Cognitive Life Loop")).toBeVisible();

    // State 3: Left closed, Right open
    fireEvent.click(leftToggle);
    expect(shell.getAttribute("data-left-open")).toBe("false");
    expect(shell.getAttribute("data-right-open")).toBe("true");

    // State 4: Both sidebars closed (Zen focus)
    fireEvent.click(rightToggle);
    expect(shell.getAttribute("data-left-open")).toBe("false");
    expect(shell.getAttribute("data-right-open")).toBe("false");

    // Keyboard shortcuts Cmd+B and Cmd+. toggle left and right sidebars
    fireEvent.keyDown(window, { key: "b", metaKey: true });
    expect(shell.getAttribute("data-left-open")).toBe("true");
    fireEvent.keyDown(window, { key: ".", metaKey: true });
    expect(shell.getAttribute("data-right-open")).toBe("true");

    vi.unstubAllGlobals();
  });

  it("@jaeger/ui-avatar & Studio kit: renders 2D AvatarStage, Patchmark Markdown, ContextXray, Cmd+K & Timeline", () => {
    const onDryRun = vi.fn();
    render(
      <div>
        <AvatarStage name="Jaeger" mode="2d_character" emotion="happy" cognitiveMode="idle_life" />
        <StreamingMarkdown text="**Bold** and `code`" />
        <ContextXrayBar usedTokens={4096} maxTokens={32768} hostTotalGb={32} hostAvailableGb={12.4} activeModel="gemma4:12b" />
        <CommandPalette open={true} onClose={() => {}} items={[{ id: "1", label: "Open Studio", group: "Nav", onSelect: () => {} }]} />
        <StudioTimeline
          projectTitle="Episode 1"
          clips={[{ id: "c1", track: "video", label: "Intro", startSec: 0, durationSec: 30, status: "ready" }]}
          onDryRun={onDryRun}
        />
      </div>,
    );
    expect(screen.getByText("Playing Minecraft")).toBeTruthy();
    expect(screen.getByText("12.4/32 GB free")).toBeTruthy();
    expect(screen.getByText("Open Studio")).toBeTruthy();
    fireEvent.click(screen.getByText("Safe Dry-Run"));
    expect(onDryRun).toHaveBeenCalled();
  });

  it("@jaeger/ui-features: attaches non-image files, enables attachment-only send, and renders modular workspace pages", async () => {
    window.localStorage.clear();
    window.history.pushState(null, "", "/");
    const calls: Array<{ url: string; method: string; body?: string }> = [];
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input);
        const method = init?.method || "GET";
        calls.push({ url, method, body: typeof init?.body === "string" ? init.body : undefined });
        if (url.includes("/v1/chat/session")) {
          return { ok: true, json: async () => ({ session: { session_id: "sess-attach" } }) };
        }
        if (url.includes("/messages")) {
          return { ok: true, json: async () => ({ messages: [], has_older: false, after_seq: 0 }) };
        }
        if (url.includes("/v1/sessions/sess-attach/events")) {
          return await new Promise<Response>((_, reject) => {
            init?.signal?.addEventListener("abort", () => reject(new DOMException("Aborted", "AbortError")));
          });
        }
        if (url.includes("/v1/sessions/sess-attach/queue")) {
          return { ok: true, json: async () => ({ ok: true, active: false, queue: [] }) };
        }
        if (url.includes("/v1/sessions/sess-attach/runs") && method === "POST") {
          return { ok: true, json: async () => ({ ok: true, request_id: "req_att1", status: "queued" }) };
        }
        if (url.includes("/v1/mcp/servers")) {
          return { ok: true, json: async () => ({ servers: [{ name: "aether_studio", transport: "streamable_http", connected: true, tools_count: 17 }] }) };
        }
        return { ok: true, json: async () => ({ sessions: [], tools: [], workflows: [], facts: [], models: [], all_green: true }) };
      }),
    );

    render(<JaegerApp />);
    const fileInput = await screen.findByLabelText("Choose files or images to attach");
    const sampleFile = new File(["print('hello jaeger')\n"], "servo_controller.py", { type: "text/x-python" });
    fireEvent.change(fileInput, { target: { files: [sampleFile] } });

    expect(await screen.findByText("servo_controller.py")).toBeTruthy();

    // Send button is enabled even with empty prompt when a file is attached
    const sendBtn = screen.getByRole("button", { name: "Send" });
    expect((sendBtn as HTMLButtonElement).disabled).toBe(false);
    fireEvent.click(sendBtn);

    await vi.waitFor(() => {
      expect(
        calls.some(
          (c) =>
            c.url.includes("/v1/sessions/sess-attach/runs") &&
            c.method === "POST" &&
            c.body?.includes("servo_controller.py"),
        ),
      ).toBe(true);
    });

    // Navigate to modular Integrations page and verify Jenkins Robotics preset + live server render
    fireEvent.click(screen.getByRole("link", { name: "Integrations" }));
    expect(await screen.findByText("Integrations & MCP Servers")).toBeTruthy();
    expect(await screen.findByText("Aether Studio & Aether-CAD")).toBeTruthy();
    expect(await screen.findByText("Connected (17)")).toBeTruthy();

    vi.unstubAllGlobals();
  });
});
