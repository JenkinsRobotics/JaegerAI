import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, test, vi } from "vitest";
import type { StoredMessageRecord } from "@jaeger/ui-protocol";
import { setStudioCanonicalWsDefault } from "../canonical/wsTransportFlag";
import {
  HERMES_MAIN_SID,
  hermesChatStore,
  storedRecordsToHermesMessages,
} from "./hermesChatStore";
import { HermesChatView } from "./HermesChatView";

afterEach(() => {
  hermesChatStore.unmount();
  setStudioCanonicalWsDefault(true);
  cleanup();
  vi.unstubAllGlobals();
  localStorage.clear();
});

describe("Hermes Chat v2", () => {
  test("storedRecordsToHermesMessages extracts thinking, tools, voice badges, and routine metadata", () => {
    const rows: StoredMessageRecord[] = [
      {
        id: 1,
        role: "user",
        content: "Check status",
        created_at: 1730000000,
        metadata: { channel: "voice", voice_mode: true },
      },
      {
        id: 2,
        role: "assistant",
        content: "Work started on Check status...",
        created_at: 1730000001,
        metadata: { status: "running" },
      },
      {
        id: 3,
        role: "assistant",
        content: "All systems green.",
        created_at: 1730000005,
        metadata: {
          presentation: [
            { type: "thinking", text: "Inspecting live gateway health." },
            { type: "tool", call_id: "c1", name: "health_check", status: "completed", duration_ms: 42, output: "ok" },
          ],
        },
      },
      {
        id: 4,
        role: "assistant",
        content: "Nightly sweep completed with 0 issues.",
        created_at: 1730000010,
        metadata: { source: "routine", routine_id: "rt_nightly" },
      },
    ];

    const msgs = storedRecordsToHermesMessages(rows);
    expect(msgs).toHaveLength(3);
    expect(msgs[0]?.channel).toBe("voice");
    expect(msgs[1]?.reasoning).toBe("Inspecting live gateway health.");
    expect(msgs[1]?.tools).toHaveLength(1);
    expect(msgs[1]?.tools[0]?.name).toBe("health_check");
    expect(msgs[1]?.tools[0]?.durationMs).toBe(42);
    expect(msgs[2]?.source).toBe("routine");
    expect(msgs[2]?.routineId).toBe("rt_nightly");
  });

  test("renders Hermes sidebar, hides routines on toggle, groups Local/Cloud models, and sends messages", async () => {
    // Use HTTP transport path in jsdom unit test so fetch mocks drive the complete lifecycle deterministically.
    setStudioCanonicalWsDefault(false);

    const calls: Array<{ url: string; method: string; body?: string }> = [];
    let messages: StoredMessageRecord[] = [
      {
        id: 10,
        role: "assistant",
        content: "Morning routine digest ready.",
        created_at: 1730000000,
        metadata: { source: "routine", routine_id: "rt_morning" },
      },
      {
        id: 11,
        role: "user",
        content: "Hello Jaeger",
        created_at: 1730000010,
        metadata: {},
      },
      {
        id: 12,
        role: "assistant",
        content: "Ready when you are.",
        created_at: 1730000012,
        metadata: {
          presentation: [{ type: "tool", call_id: "t1", name: "status", status: "completed" }],
        },
      },
    ];

    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input);
        const method = init?.method || "GET";
        const body = typeof init?.body === "string" ? init.body : undefined;
        calls.push({ url, method, body });

        if (url === "/v1/models") {
          return {
            ok: true,
            json: async () => ({
              active: "mistral-large-4:cloud",
              routing: { primary: "mistral-large-4:cloud", reasoning_effort: "medium" },
              models: [
                {
                  id: "mlx:mlx-community/Qwen3-TTS-12Hz-0.6B-CustomVoice-8bit",
                  provider: "local_mlx",
                  residency: "local",
                  chat_capable: false,
                },
                {
                  id: "qwen3.5:9b",
                  provider: "ollama_local",
                  provider_label: "Ollama (Local)",
                  residency: "local",
                  chat_capable: true,
                },
                {
                  id: "mistral-large-4:cloud",
                  provider: "ollama_cloud",
                  provider_label: "Ollama Cloud",
                  residency: "cloud",
                  chat_capable: true,
                },
              ],
            }),
          } as Response;
        }
        if (url === "/v1/models/select") {
          const parsed = JSON.parse(body || "{}") as { model?: string };
          return {
            ok: true,
            json: async () => ({ ok: true, active: parsed.model }),
          } as Response;
        }
        if (url === "/v1/bots") {
          return {
            ok: true,
            json: async () => ({
              bots: [
                { bot_id: "coder", name: "Coder", role: "Engineering", kind: "internal" },
              ],
            }),
          } as Response;
        }
        if (url.startsWith("/v1/sessions?")) {
          return {
            ok: true,
            json: async () => ({
              sessions: [
                { session_id: HERMES_MAIN_SID, title: "Jaeger (Main)", updated_at: Math.floor(Date.now() / 1000) },
                { session_id: "sess_focus_1", title: "Release checklist", updated_at: Math.floor(Date.now() / 1000) - 120 },
              ],
            }),
          } as Response;
        }
        if (url.includes(`/v1/sessions/${HERMES_MAIN_SID}/messages`)) {
          return {
            ok: true,
            json: async () => ({ messages }),
          } as Response;
        }
        if (url === "/v1/chat") {
          const parsed = JSON.parse(body || "{}") as { prompt?: string };
          messages = [
            ...messages,
            { id: 13, role: "user", content: parsed.prompt || "", created_at: 1730000020, metadata: {} },
            { id: 14, role: "assistant", content: "Hermes Chat v2 received your message.", created_at: 1730000022, metadata: {} },
          ];
          return {
            ok: true,
            json: async () => ({ ok: true, content: "Hermes Chat v2 received your message." }),
          } as Response;
        }
        return { ok: true, json: async () => ({ ok: true }), text: async () => "{}" } as Response;
      }),
    );

    render(<HermesChatView />);

    await waitFor(() => expect(screen.getByText("Ready when you are.")).toBeTruthy());
    expect(screen.getByText("CHAT V2 · HERMES")).toBeTruthy();
    expect(screen.getByText("Coder")).toBeTruthy();
    expect(screen.getByText("Release checklist")).toBeTruthy();
    expect(screen.getByText("Explored 1 tool")).toBeTruthy();

    // Toggle hide routines: collapses routine card into hidden count banner
    fireEvent.click(screen.getByRole("button", { name: /Routines collapsed/i }));
    await waitFor(() => expect(screen.getByText(/1 background routine report hidden/i)).toBeTruthy());

    // Open grouped Local/Cloud model picker; non-chat Qwen3-TTS must be hidden
    fireEvent.click(screen.getByRole("button", { name: /mistral-large-4:cloud/i }));
    await waitFor(() => expect(screen.getByRole("dialog", { name: "Select provider and model" })).toBeTruthy());
    expect(screen.getByText("Ollama (Local)")).toBeTruthy();
    expect(screen.getByText("Ollama Cloud")).toBeTruthy();
    expect(screen.queryByText(/Qwen3-TTS/i)).toBeNull();

    // Switch to local model
    fireEvent.click(screen.getByRole("button", { name: /qwen3\.5:9b/i }));
    await waitFor(() => {
      const sel = calls.find((c) => c.url === "/v1/models/select");
      expect(sel).toBeTruthy();
      expect(JSON.parse(sel!.body!)).toEqual({ model: "qwen3.5:9b" });
    });

    // Send a message
    const input = screen.getByLabelText("Message Jaeger");
    fireEvent.change(input, { target: { value: "Ping Chat v2" } });
    fireEvent.click(screen.getByRole("button", { name: /Send/i }));
    await waitFor(() => expect(screen.getByText("Hermes Chat v2 received your message.")).toBeTruthy());
  });
});
