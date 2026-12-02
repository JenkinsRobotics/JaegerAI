import React from "react";
import { render, screen, cleanup, fireEvent } from "@testing-library/react";
import { afterEach, expect, test } from "vitest";
import { Activity } from "./Activity";
import { turns, type ActivityEvent } from "./activity/model";
afterEach(cleanup);
test("activity nests arguments and failed results under their turn and tool", () => {
  render(
    <Activity
      events={[
        { request_id: "a", event: "user", text: "Read the sensor" },
        { request_id: "a", event: "model_step", text: "Model round 1" },
        {
          request_id: "a",
          event: "tool",
          text: "sensor",
          data: { phase: "start", detail: '{"arguments":{"id":1}}' },
        },
        {
          request_id: "a",
          event: "tool",
          text: "sensor",
          data: { phase: "result", detail: '{"ok":false,"error":"offline"}' },
        },
        { request_id: "a", event: "done" },
      ]}
    />,
  );
  const request = screen.getByText("Read the sensor").closest("details")!;
  const tool = screen.getByText("Tool · sensor").closest("details")!;
  expect(request.contains(tool)).toBe(true);
  expect(tool.textContent).toContain("failed");
  expect(tool.textContent).toContain("Arguments");
  expect(tool.textContent).toContain("offline");
  expect(screen.getByText(/Finished · 1 tool call/)).toBeTruthy();
});

test("same-name calls pair by execution id even when results arrive in reverse order", () => {
  const steps = turns([
    {
      request_id: "a",
      event: "tool",
      text: "read_file",
      data: {
        call_id: "one",
        phase: "start",
        arguments: { path: "first.txt" },
      },
    },
    {
      request_id: "a",
      event: "tool",
      text: "read_file",
      data: {
        call_id: "two",
        phase: "start",
        arguments: { path: "second.txt" },
      },
    },
    {
      request_id: "a",
      event: "tool",
      text: "read_file",
      data: {
        call_id: "two",
        phase: "result",
        ok: false,
        result: { error: "missing" },
      },
    },
    {
      request_id: "a",
      event: "tool",
      text: "read_file",
      data: {
        call_id: "one",
        phase: "result",
        ok: true,
        result: { text: "first" },
      },
    },
  ])[0].steps;
  expect(steps).toMatchObject([
    {
      args: { path: "first.txt" },
      result: { text: "first" },
      status: "completed",
    },
    { args: { path: "second.txt" }, status: "failed" },
  ]);
});

test("commands, diffs and errors stay searchable and model gaps are not presented as proof", () => {
  render(
    <Activity
      events={[
        { request_id: "a", event: "user", text: "Create the outline" },
        {
          request_id: "a",
          event: "tool",
          text: "write_file",
          data: {
            call_id: "f",
            phase: "result",
            ok: true,
            files: [
              {
                path: "outline.md",
                kind: "created",
                added: 1,
                removed: 0,
                diff: "--- outline.md\n+++ outline.md\n@@ -0,0 +1 @@\n+<script>unsafe()</script>",
              },
            ],
          },
        },
        {
          request_id: "a",
          event: "tool",
          text: "run_shell",
          data: {
            call_id: "c",
            phase: "start",
            arguments: { command: "echo outline" },
          },
        },
        {
          request_id: "a",
          event: "tool",
          text: "run_shell",
          data: {
            call_id: "c",
            phase: "result",
            ok: false,
            result: { exit_code: 2, stderr: "missing outline", stdout: "" },
            elapsed_s: 1.25,
          },
        },
        { request_id: "a", event: "done", data: { outcome: "interrupted" } },
      ]}
    />,
  );
  expect(screen.getByText(/Interrupted · 2 tool calls/)).toBeTruthy();
  expect(document.querySelector("script")).toBeNull();
  expect(screen.getByText("+<script>unsafe()</script>")).toBeTruthy();
  fireEvent.change(screen.getByLabelText("Activity filter"), {
    target: { value: "Commands" },
  });
  expect(screen.queryByText("Created file · outline.md")).toBeNull();
  expect(screen.getByText("Command · echo outline")).toBeTruthy();
  fireEvent.change(screen.getByLabelText("Search activity"), {
    target: { value: "not in result" },
  });
  expect(screen.getByText("No activity matches these filters.")).toBeTruthy();
});

test("unconfirmed calls and old sparse turns do not pretend to have succeeded", () => {
  const result = turns([
    { request_id: "x", event: "tool", text: "test", data: { phase: "start" } },
    { request_id: "x", event: "done" },
  ]);
  expect(result[0].steps[0]).toMatchObject({ status: "unconfirmed" });
  render(
    <Activity
      events={[
        { request_id: "x", event: "user", text: "Old turn" },
        { request_id: "x", event: "done" },
      ]}
    />,
  );
  expect(
    screen.getByText("No detailed steps were recorded for this turn."),
  ).toBeTruthy();
});

test("background helpers remain running after the primary turn finishes", () => {
  const events: ActivityEvent[] = [
    {
      request_id: "a",
      event: "helper",
      data: { id: "helper-1", status: "running" },
    },
    {
      request_id: "a",
      event: "tool",
      text: "read_file",
      data: { call_id: "c", phase: "start", helper_id: "helper-1" },
    },
    { request_id: "a", event: "done", data: { outcome: "completed" } },
  ];
  expect(turns(events)[0]).toMatchObject({ status: "Helpers working" });
  expect(turns(events)[0].steps[1]).toMatchObject({ status: "running" });
  events.push({
    request_id: "a",
    event: "tool",
    text: "read_file",
    data: { call_id: "c", phase: "result", result: { text: "Verified" } },
  });
  events.push({
    request_id: "a",
    event: "helper",
    data: { id: "helper-1", status: "completed" },
  });
  expect(turns(events)[0]).toMatchObject({ status: "Finished" });
  expect(turns(events)[0].steps[1]).toMatchObject({ status: "completed" });
});
