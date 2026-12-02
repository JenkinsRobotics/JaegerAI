import { render, screen, cleanup } from "@testing-library/react";
import { afterEach, expect, it } from "vitest";
import { CurrentWork } from "./CurrentWork";
afterEach(cleanup);
it("makes current work and queue counts readable without opening receipts", () => {
  render(
    <CurrentWork
      current={{
        state: "working",
        label: "Working",
        detail: "Review the skill library",
        queued: 2,
        helpers: 1,
      }}
    />,
  );
  expect(screen.getByRole("status").textContent).toContain(
    "Review the skill library",
  );
  expect(screen.getByRole("status").textContent).toContain(
    "2 queued · 1 sub-agent working",
  );
});
it("does not present stale working data as a live status after losing connection", () => {
  render(
    <CurrentWork
      disconnected
      current={{
        state: "working",
        label: "Working",
        detail: "Old task",
        queued: 2,
        helpers: 1,
      }}
    />,
  );
  expect(screen.getByRole("status").textContent).toContain("Connection lost");
  expect(screen.queryByText("Old task")).toBeNull();
});
