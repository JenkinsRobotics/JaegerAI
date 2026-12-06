import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { StudioLiveWorkCard, describeStudioTool } from "./StudioLiveWorkCard";
import type { ActivityEvent } from "../activity/model";
import type { State } from "../types";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

const workingState: State = {
  ready: true,
  status: "working",
  model: "glm-5.3:cloud",
  provider: "Gateway",
  queued: 0,
  voice: true,
  robot_name: "Jaeger",
  current_request: "req-42",
  phase: "speaking",
};

describe("StudioLiveWorkCard", () => {
  it("renders human-friendly active tool headline, step progress pill, elapsed timer, and merged thinking snippet", () => {
    const onDetails = vi.fn();
    const events: ActivityEvent[] = [
      { request_id: "req-42", event: "user", text: "Check my calendar and run git status" },
      { request_id: "req-42", event: "thinking", text: "Thinking…" },
      { request_id: "req-42", event: "thinking", text: "First I will check " },
      { request_id: "req-42", event: "thinking", text: "Apple Calendar events." },
      {
        request_id: "req-42",
        event: "tool",
        text: "apple_calendar",
        data: { phase: "start", call_id: "c1", arguments: { action: "list", calendar: "Work" } },
      },
      {
        request_id: "req-42",
        event: "tool",
        text: "apple_calendar",
        data: { phase: "result", call_id: "c1", result: { ok: true }, elapsed_s: 0.42 },
      },
      {
        request_id: "req-42",
        event: "tool",
        text: "shell",
        data: { phase: "start", call_id: "c2", arguments: { command: "git status -sb" } },
      },
    ];

    render(
      <StudioLiveWorkCard
        state={workingState}
        events={events}
        requestId="req-42"
        hasAnswer={false}
        onDetails={onDetails}
      />,
    );

    expect(screen.getByText("Running command · git status -sb")).toBeTruthy();
    expect(screen.getByText("1/2 steps")).toBeTruthy();
    expect(screen.getByText("0:00")).toBeTruthy();
    expect(screen.getByText("Checking Calendar")).toBeTruthy();
    expect(screen.getByText("420ms")).toBeTruthy();
    expect(screen.getByText("First I will check Apple Calendar events.")).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "Details" }));
    expect(onDetails).toHaveBeenCalledTimes(1);
  });

  it("shows model stage when no tool is running yet", () => {
    const events: ActivityEvent[] = [
      { request_id: "req-99", event: "model_step", text: "Reviewing results (step 2)…" },
    ];
    render(
      <StudioLiveWorkCard
        state={{ ...workingState, current_request: "req-99", phase: "" }}
        events={events}
        requestId="req-99"
        hasAnswer={false}
      />,
    );
    expect(screen.getByText("Reviewing results (step 2)…")).toBeTruthy();
  });

  it("describes common tools with concise paths and targets", () => {
    expect(
      describeStudioTool({
        kind: "tool",
        id: "t1",
        name: "read_file",
        args: { path: "/Users/test/repo/src/App.tsx" },
        files: [],
        status: "running",
      }),
    ).toEqual({ label: "Reading file", target: "…/src/App.tsx" });
  });
});
