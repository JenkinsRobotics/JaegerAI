import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { ProfileIdentitySettings } from "../../../../packages/jaeger-ui-features/src/GatewaySettingsPages";

afterEach(() => vi.unstubAllGlobals());

it("confirms a reported profile entry without sharing it by default", async () => {
  const statement = "I prefer independently checked evidence.";
  const reported = { key: "chat-42", category: "preferences", status: "reported", value: statement, source: { message_id: 42 } };
  const request = vi.fn(async (target: string, init?: RequestInit) => {
    if (!target.endsWith("/owner-profile")) {
      return Response.json({ ok: true, identity: { owner_name: "Owner" } });
    }
    const entry = init?.method === "PUT" ? { ...reported, ...JSON.parse(String(init.body)), status: "confirmed" } : reported;
    return Response.json({ ok: true, profile: { learning: true, entries: [entry] }, forecast: {
      sample_size: 0, minimum_sample_size: 12, budget_units: 0, recommended_preparation: null, branches: [],
    } });
  });
  vi.stubGlobal("fetch", request);

  render(<ProfileIdentitySettings baseUrl="" />);
  fireEvent.click(await screen.findByRole("button", { name: "Review" }));
  expect(screen.getByRole("textbox", { name: "Profile entry" })).toHaveValue(statement);
  expect(screen.getByRole("checkbox", { name: "Share this entry with Main Chat" })).not.toBeChecked();
  fireEvent.click(screen.getByRole("button", { name: "Save confirmed entry" }));
  await waitFor(() => expect(screen.getByText("Profile entry confirmed.")).toBeInTheDocument());
  const write = request.mock.calls.find(([, init]) => init?.method === "PUT");
  expect(write?.[0]).toBe("/v1/identity/owner-profile");
  expect(JSON.parse(String(write?.[1]?.body))).toEqual({
    key: "chat-42", category: "preferences", value: statement, use_in_chat: false,
  });
  expect(screen.getByText(/Showing alternatives only/)).toBeInTheDocument();
});
