import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { UnifiedChatSidebar, MAIN_CHAT_KEY, BOT_DM_PREFIX } from "./UnifiedChatSidebar";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe("UnifiedChatSidebar", () => {
  it("separates Jaeger (Main), Agent DMs, and Focus threads without duplicates", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue({
      ok: true,
      json: async () => ({
        ok: true,
      }),
    } as Response);

    const onOpenMain = vi.fn();
    const onOpenBot = vi.fn();
    const onFreshTopic = vi.fn();
    const onSelect = vi.fn();
    const onNew = vi.fn();

    render(
      <UnifiedChatSidebar
        bots={[
          { bot_id: "coder", name: "Coder", role: "Engineering", color: "#38bdf8", presence: "working", status_line: "Running tests", waiting_count: 0, message_count: 3 },
          { bot_id: "ops", name: "Ops", role: "System Ops", color: "#f59e0b", presence: "waiting", status_line: "Needs decision", waiting_count: 1, message_count: 2 },
        ]}
        conversations={[
          { id: MAIN_CHAT_KEY, title: "Jaeger (Main)", created: 1, updated: 10, turns: 5, pinned: true },
          { id: `${BOT_DM_PREFIX}coder`, title: "Coder · Direct", created: 1, updated: 9, turns: 3 },
          { id: "gateway-sess_focus_1", title: "Invoice audit draft", created: 1, updated: 8, turns: 2 },
        ]}
        selected={MAIN_CHAT_KEY}
        busy={false}
        ready={true}
        floating={false}
        onOpenMain={onOpenMain}
        onOpenBot={onOpenBot}
        onFreshTopic={onFreshTopic}
        onSelect={onSelect}
        onNew={onNew}
        onClose={() => {}}
      />,
    );

    // 1. Primary Main Chat is pinned at top
    expect(screen.getByText("Jaeger (Main)")).toBeTruthy();

    // 2. Specialist Agents appear in Agents (Direct) with live badges
    await waitFor(() => expect(screen.getByText("Coder")).toBeTruthy());
    expect(screen.getByText("Working")).toBeTruthy();
    expect(screen.getByText("1 needs you")).toBeTruthy();

    // 3. Focus threads show ONLY focus sessions (no Main Chat or Bot DM duplicates)
    expect(screen.getByText("Focus threads (1)")).toBeTruthy();
    expect(screen.getByText("Invoice audit draft")).toBeTruthy();
    expect(screen.queryByText("Coder · Direct")).toBeNull();

    // 4. Interactions wire to the right handlers
    fireEvent.click(screen.getByText("Ops"));
    expect(onOpenBot).toHaveBeenCalledWith("ops");

    fireEvent.click(screen.getByText("Invoice audit draft"));
    expect(onSelect).toHaveBeenCalledWith("gateway-sess_focus_1");

    fireEvent.click(screen.getByRole("button", { name: /^New focus chat$/ }));
    expect(onNew).toHaveBeenCalledTimes(1);

    fireEvent.click(screen.getByRole("button", { name: "Fresh topic" }));
    await waitFor(() => expect(onFreshTopic).toHaveBeenCalledTimes(1));
  });

  it("displays unit_id + ai_name cleanly as the Main Dispatch Chat label from /v1/identity", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue({
      ok: true,
      json: async () => ({
        ok: true,
        identity: { ai_name: "ARES", unit_id: "JP-02" },
      }),
    } as Response);

    render(
      <UnifiedChatSidebar
        bots={[]}
        conversations={[{ id: MAIN_CHAT_KEY, title: "Jaeger (Main)", created: 1, updated: 10, turns: 5, pinned: true }]}
        selected={MAIN_CHAT_KEY}
        busy={false}
        ready={true}
        floating={false}
        onOpenMain={() => {}}
        onOpenBot={() => {}}
        onFreshTopic={() => {}}
        onSelect={() => {}}
        onNew={() => {}}
        onClose={() => {}}
      />,
    );

    await waitFor(() => expect(screen.getByText("JP-02 ARES")).toBeTruthy());
  });
});
