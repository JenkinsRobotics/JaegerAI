import { expect, test } from "vitest";
import { turns, type ActivityEvent } from "../activity/model";
import { bodyActivity } from "./activity";

test("body activity retains legacy tool receipts and separates sequential turns", () => {
  const adapt = bodyActivity();
  const events = [
    { event: "user", text: "Wave" },
    { event: "user", text: "Wave" },
    { event: "state", text: "Thinking" },
    {
      event: "tool",
      text: "avatar cue",
      data: { value: "wave", result: { ok: true } },
    },
    { event: "assistant", text: "Hello" },
    { event: "done" },
    { event: "user", text: "Next task" },
  ]
    .map(adapt)
    .filter((e): e is ActivityEvent => e !== null);
  expect(events.filter((e) => e.event === "user")).toHaveLength(2);
  const groups = turns(events);
  expect(groups.map((g) => g.title)).toEqual(["Next task", "Wave"]);
  expect(groups[1].status).toBe("Finished");
  expect(groups[1].steps).toContainEqual(
    expect.objectContaining({
      name: "avatar cue",
      status: "completed",
      result: { ok: true },
    }),
  );
  expect(adapt({ event: "mic" })).toBeNull();
});
