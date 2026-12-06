import { createRef } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { StudioTopicRail } from "./StudioTopicRail";
import type { Turn } from "../types";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

const sampleHistory: Turn[] = [
  { id: 1, user: "Check Thunderbolt Bridge setup", answer: "Checked.", outcome: "completed", user_message_ids: [101] },
  { id: 2, user: "Split 1.3B drafts across two Macs", answer: "Here is the split.", outcome: "completed", user_message_ids: [102] },
];

describe("StudioTopicRail", () => {
  it("renders tick marks for smart checkpoints, previews details, pins, refreshes, and scrolls on jump", () => {
    const listRef = createRef<HTMLDivElement>();
    const onTogglePin = vi.fn();
    const onRefresh = vi.fn();
    const scrollIntoView = vi.fn();

    render(
      <div>
        <StudioTopicRail
          history={sampleHistory}
          hiddenBefore={0}
          checkpoints={[
            { id: "cp-1", message_id: 101, title: "Thunderbolt Bridge", summary: "Network check", pinned: false, project: "Hardware" },
            { id: "cp-2", message_id: 102, title: "Dual Mac Drafts", summary: "Split workload", pinned: true, project: "Render" },
          ]}
          list={listRef}
          onTogglePin={onTogglePin}
          onRefresh={onRefresh}
        />
        <div ref={listRef}>
          <div id="studio-turn-1">Turn 1</div>
          <div id="studio-turn-2">Turn 2</div>
        </div>
      </div>,
    );

    const turn2 = document.getElementById("studio-turn-2")!;
    turn2.scrollIntoView = scrollIntoView;

    const slider = screen.getByRole("slider", { name: "Smart checkpoints" });
    expect(slider.getAttribute("aria-valuemax")).toBe("2");
    expect(slider.querySelectorAll("span").length).toBe(2);
    expect(slider.querySelectorAll("span.pinned").length).toBe(1);

    // Navigate with keyboard to the second checkpoint so the preview popover opens
    fireEvent.keyDown(slider, { key: "ArrowDown" });
    expect(screen.getByText("Render")).toBeTruthy();
    expect(screen.getByText("Dual Mac Drafts")).toBeTruthy();
    expect(screen.getByText("Split workload")).toBeTruthy();
    expect(screen.getByText("★ Kept")).toBeTruthy();

    fireEvent.click(screen.getByText("★ Kept"));
    expect(onTogglePin).toHaveBeenCalledWith(102);

    fireEvent.click(screen.getByText("↻ Sync AI"));
    expect(onRefresh).toHaveBeenCalledTimes(1);

    fireEvent.click(screen.getByText("Dual Mac Drafts"));
    expect(scrollIntoView).toHaveBeenCalledWith({ behavior: "smooth", block: "start" });
  });

  it("falls back to visible turn ticks when smart checkpoints are empty", () => {
    const listRef = createRef<HTMLDivElement>();
    render(
      <div>
        <StudioTopicRail
          history={sampleHistory}
          hiddenBefore={0}
          checkpoints={[]}
          list={listRef}
        />
        <div ref={listRef} />
      </div>,
    );

    const slider = screen.getByRole("slider", { name: "Smart checkpoints" });
    expect(slider.getAttribute("aria-valuemax")).toBe("2");
    expect(slider.getAttribute("aria-valuetext")).toContain("Split 1.3B drafts across two Macs");
    fireEvent.keyDown(slider, { key: "Home" });
    expect(slider.getAttribute("aria-valuetext")).toContain("Check Thunderbolt Bridge setup");
  });
});
