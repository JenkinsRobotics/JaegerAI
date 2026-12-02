import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, expect, it } from "vitest";
import { InlineActivity } from "./InlineActivity";
afterEach(cleanup);
const events = [
  { request_id: "first", event: "user", text: "same message" },
  {
    request_id: "first",
    event: "tool",
    text: "write_file",
    data: { phase: "start", call_id: "one", arguments: { path: "first.txt" } },
  },
  { request_id: "second", event: "user", text: "same message" },
  {
    request_id: "second",
    event: "tool",
    text: "shell",
    data: { phase: "start", call_id: "two", arguments: { command: "pwd" } },
  },
];
it("renders only the exact turn and leaves side-panel data untouched", () => {
  render(<InlineActivity events={events} requestId="second" />);
  expect(screen.getByText(/Activity · 1 tool call/)).toBeTruthy();
  expect(document.body.textContent).toContain("pwd");
  expect(document.body.textContent).not.toContain("first.txt");
  expect(events.length).toBe(4);
});
it("does not guess an association for old transcripts without a request ID", () => {
  render(<InlineActivity events={events} />);
  expect(document.querySelector(".inline-activity")).toBeNull();
});
