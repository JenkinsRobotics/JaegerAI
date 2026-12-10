import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { RoomsView } from "./RoomsView";
import { LivePagesView } from "./LivePagesView";
import { RoutinesAcpView } from "./RoutinesAcpView";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe("Grok Bot Studio Team Views", () => {
  it("renders RoomsView with @mention messages, quote-reply, reactions, and zero iframes", async () => {
    const fetchMock = vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = String(input);
      if (url === "/v1/rooms") {
        return {
          ok: true,
          json: async () => ({
            ok: true,
            rooms: [
              {
                room_id: "rm_1",
                slug: "launch-room",
                name: "Launch Room",
                kind: "group",
                description: "Ship v1.0.9",
                working_folder: "",
                shared_instructions: "",
                members: ["coder", "ops"],
                lead_bot_id: "coder",
                auto_route: true,
                max_rounds: 3,
                max_replies: 10,
                pinned: true,
                updated_at: 100,
                badge: { chat_id: "rm_1", latest_rev: 2, read_rev: 0, waiting: 0, unread: 1, dot: "white" },
              },
            ],
          }),
        } as Response;
      }
      if (url.includes("/messages")) {
        return {
          ok: true,
          json: async () => ({
            ok: true,
            messages: [
              {
                entry_id: "msg_1",
                room_id: "rm_1",
                author: "coder",
                author_kind: "bot",
                content: "Tests passed!",
                reply_to_id: "",
                reply_to_preview: "",
                reactions: { "✅": ["owner"] },
                round_num: 1,
                created_at: 100,
              },
            ],
          }),
        } as Response;
      }
      return { ok: true, json: async () => ({ ok: true }) } as Response;
    });

    const { container } = render(<RoomsView />);
    await waitFor(() => expect(screen.getByText("Tests passed!")).toBeTruthy());
    expect(container.querySelectorAll("iframe")).toHaveLength(0);
    fireEvent.click(screen.getByRole("button", { name: "Reply" }));
    expect(screen.getByText(/Replying to @coder/)).toBeTruthy();
    expect(fetchMock).toHaveBeenCalled();
  });

  it("renders LivePagesView Markdown without iframes and triggers Ask Bot handoff", async () => {
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = String(input);
      if (url === "/v1/pages") {
        return {
          ok: true,
          json: async () => ({
            ok: true,
            pages: [
              {
                page_id: "pg_1",
                slug: "ops-status",
                title: "Ops Status",
                bot_id: "ops",
                format: "markdown",
                content: "# Healthy\nAll services nominal.",
                summary: "Daily ops",
                version: 2,
                pinned: true,
                created_at: 10,
                updated_at: 20,
              },
            ],
          }),
        } as Response;
      }
      return { ok: true, json: async () => ({ ok: true, revisions: [{ version: 2, updated_by: "ops", created_at: 20, bytes: 32 }] }) } as Response;
    });

    const onAskBot = vi.fn();
    const { container } = render(<LivePagesView onAskBot={onAskBot} />);
    await waitFor(() => expect(screen.getByText("All services nominal.")).toBeTruthy());
    expect(container.querySelectorAll("iframe")).toHaveLength(0);
    fireEvent.click(screen.getByRole("button", { name: "Ask Bot About Page" }));
    expect(onAskBot).toHaveBeenCalledWith(expect.stringContaining("ops-status"));
  });

  it("renders RoutinesAcpView with routines, follow-ups, ACP agents, and provider rests", async () => {
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = String(input);
      if (url === "/v1/routines") {
        return { ok: true, json: async () => ({ ok: true, routines: [{ routine_id: "r1", bot_id: "coder", name: "PR Sweep", instruction: "Scan", trigger_type: "cron", cron_expr: "0 9 * * *", interval_s: null, folder: "", enabled: true, progress_note: "At PR #42", next_run_at: null, last_run_at: null, last_status: "completed" }] }) } as Response;
      }
      if (url === "/v1/follow-ups") {
        return { ok: true, json: async () => ({ ok: true, follow_ups: [{ follow_up_id: "f1", bot_id: "ops", room_id: "", note: "Check deploy", due_at: 1700000000, chain: 1, status: "pending" }] }) } as Response;
      }
      if (url === "/v1/acp/agents") {
        return { ok: true, json: async () => ({ ok: true, agents: [{ agent_id: "claude", display_name: "Claude Code", binary: "claude", provider_key: "anthropic", install_hint: "npm i", available: true, executable: "/usr/local/bin/claude", version: "1.0" }] }) } as Response;
      }
      if (url.startsWith("/v1/bots")) {
        return { ok: true, json: async () => ({ ok: true, bots: [{ bot_id: "local_qwen4", name: "Local Qwen4", role: "Local MoE", specialty: "Local MoE", model_override: "omlx:mlx-community/Qwen4-35B-A3B-oQ3e-mtp", backend: "jaeger_loop", enabled: true }] }) } as Response;
      }
      if (url === "/v1/models") {
        return { ok: true, json: async () => ({ ok: true, models: [], omlx_models: [{ id: "omlx:mlx-community/Qwen4-35B-A3B-oQ3e-mtp", label: "Qwen4-35B-A3B-oQ3e-mtp" }] }) } as Response;
      }
      return { ok: true, json: async () => ({ ok: true, rests: [] }) } as Response;
    });

    render(<RoutinesAcpView />);
    await waitFor(() => expect(screen.getByText(/PR Sweep/)).toBeTruthy());
    expect(screen.getByText(/At PR #42/)).toBeTruthy();
    expect(screen.getByText("Check deploy")).toBeTruthy();
    expect(screen.getByText("Claude Code")).toBeTruthy();
    expect(screen.getByText(/oMLX · Qwen4-35B-A3B-oQ3e-mtp/)).toBeTruthy();
  });

  it("saves both local oMLX and ACP Codex specialist bots from BotCustomizeCard", async () => {
    const savedBodies: Array<Record<string, unknown>> = [];
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const url = String(input);
      if (url === "/v1/bots" && init?.method === "POST") {
        const parsed = JSON.parse(String(init.body || "{}")) as Record<string, unknown>;
        savedBodies.push(parsed);
        return { ok: true, json: async () => ({ ok: true, bot: parsed }) } as Response;
      }
      if (url.startsWith("/v1/bots")) return { ok: true, json: async () => ({ ok: true, bots: [] }) } as Response;
      if (url === "/v1/acp/agents") {
        return { ok: true, json: async () => ({ ok: true, agents: [{ agent_id: "codex", display_name: "Codex CLI", binary: "codex-acp", provider_key: "openai", install_hint: "npm i", available: true, executable: "/opt/homebrew/bin/codex-acp", version: "2.13.0" }] }) } as Response;
      }
      if (url === "/v1/models") return { ok: true, json: async () => ({ ok: true, models: [], omlx_models: [] }) } as Response;
      if (url === "/v1/routines") return { ok: true, json: async () => ({ ok: true, routines: [] }) } as Response;
      if (url === "/v1/follow-ups") return { ok: true, json: async () => ({ ok: true, follow_ups: [] }) } as Response;
      return { ok: true, json: async () => ({ ok: true, rests: [] }) } as Response;
    });

    render(<RoutinesAcpView />);
    await waitFor(() => expect(screen.getByRole("button", { name: "+ New Specialist Bot" })).toBeTruthy());

    // 1) Create a local oMLX Qwen4 bot using the preset button
    fireEvent.click(screen.getByRole("button", { name: "+ New Specialist Bot" }));
    fireEvent.change(screen.getByLabelText("Bot display name"), { target: { value: "Local Qwen4" } });
    fireEvent.change(screen.getByLabelText("Bot ID"), { target: { value: "local_qwen4" } });
    fireEvent.change(screen.getByLabelText("Bot specialty"), { target: { value: "Local 35B MoE" } });
    fireEvent.click(screen.getByRole("button", { name: "Use Qwen4-35B oMLX" }));
    fireEvent.click(screen.getByRole("button", { name: /Update @local_qwen4|Save Bot/ }));
    await waitFor(() => expect(savedBodies).toHaveLength(1));
    expect(savedBodies[0]).toMatchObject({
      bot_id: "local_qwen4",
      backend: "jaeger_loop",
      model_override: "omlx:mlx-community/Qwen4-35B-A3B-oQ3e-mtp",
    });

    // 2) Create an ACP Codex bot with isolated worktree enabled
    fireEvent.click(screen.getByRole("button", { name: "+ New Specialist Bot" }));
    fireEvent.change(screen.getByLabelText("Bot display name"), { target: { value: "Codex" } });
    fireEvent.change(screen.getByLabelText("Bot ID"), { target: { value: "codex" } });
    fireEvent.change(screen.getByLabelText("Bot specialty"), { target: { value: "External ACP coding" } });
    fireEvent.change(screen.getByLabelText("Bot execution backend"), { target: { value: "acp" } });
    fireEvent.change(screen.getByLabelText("ACP agent CLI"), { target: { value: "codex" } });
    fireEvent.click(screen.getByRole("button", { name: /Update @codex|Save Bot/ }));
    await waitFor(() => expect(savedBodies).toHaveLength(2));
    expect(savedBodies[1]).toMatchObject({
      bot_id: "codex",
      backend: "acp",
      acp_agent: "codex",
      use_worktree: true,
    });
  });
});
