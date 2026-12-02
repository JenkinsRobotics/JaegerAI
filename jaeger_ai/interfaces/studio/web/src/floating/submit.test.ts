import { beforeEach, describe, expect, it, vi } from "vitest";
import { api } from "../api";
import { submitFloating } from "./submit";
vi.mock("../api", () => ({ api: vi.fn() }));
const request = vi.mocked(api);
beforeEach(() => request.mockReset());

describe("floating input handoff", () => {
  it("creates a separate conversation and sends only after its session is selected", async () => {
    const created = vi.fn();
    request
      .mockResolvedValueOnce({ session: "new" })
      .mockResolvedValueOnce({ session: "old", status: "switching" })
      .mockResolvedValueOnce({ session: "new", status: "ready" })
      .mockResolvedValueOnce({ ok: true });
    await submitFloating("Hello", {
      create: true,
      session: "old",
      steer: false,
      created,
    });
    expect(created).toHaveBeenCalledWith("new");
    expect(request).toHaveBeenLastCalledWith("/api/chat", {
      text: "Hello",
      session: "new",
    });
    expect(
      request.mock.calls.filter(([path]) => path === "/api/chat"),
    ).toHaveLength(1);
  });
  it("does not redirect a draft when another window changes the current conversation", async () => {
    request.mockResolvedValueOnce({ session: "other", status: "ready" });
    await expect(
      submitFloating("Private draft", {
        create: false,
        session: "original",
        steer: false,
        created: vi.fn(),
      }),
    ).rejects.toThrow("conversation changed");
    expect(request).toHaveBeenCalledTimes(1);
  });
  it("uses the existing steering API for an active current chat", async () => {
    request
      .mockResolvedValueOnce({ session: "current", status: "working" })
      .mockResolvedValueOnce({ delivery: "steering" });
    await submitFloating("Follow-up", {
      create: false,
      session: "current",
      steer: true,
      created: vi.fn(),
    });
    expect(request).toHaveBeenLastCalledWith("/api/chat/steer", {
      text: "Follow-up",
      session: "current",
    });
  });
  it("reports a created session even when delivery fails so retry can reuse it", async () => {
    const created = vi.fn();
    request
      .mockResolvedValueOnce({ session: "new" })
      .mockResolvedValueOnce({ session: "new", status: "ready" })
      .mockRejectedValueOnce(new Error("Offline"));
    await expect(
      submitFloating("Retry me", { create: true, steer: false, created }),
    ).rejects.toThrow("Offline");
    expect(created).toHaveBeenCalledWith("new");
  });
});
