import { describe, expect, it, vi } from "vitest";
import { act, fireEvent, render, screen } from "@testing-library/react";
import { useState } from "react";
import {
  ErrorBoundary,
  StreamingMarkdown,
  parseSafeHref,
  parseSafeJson,
  parseSafeUrl,
  useStickToBottom,
} from "./index";

describe("@jaeger/ui-kit M1.2 StreamingMarkdown, useStickToBottom & ErrorBoundary", () => {
  it("persists PatchmarkStream across tokens, preserves settled DOM nodes, and holds empty open fences", () => {
    const { container, rerender } = render(
      <StreamingMarkdown messageKey="msg-1" text={"First paragraph.\n\n```python"} streaming={true} />,
    );
    // Empty open fence without newline or body must NOT emit an empty <pre>
    expect(container.querySelector("pre")).toBeNull();

    const firstPara = container.querySelector("p");
    expect(firstPara?.textContent).toBe("First paragraph.");

    // Open fence with newline and 0 body chars yet must still be held
    rerender(<StreamingMarkdown messageKey="msg-1" text={"First paragraph.\n\n```python\n"} streaming={true} />);
    expect(container.querySelector("pre")).toBeNull();
    expect(container.querySelector("p")).toBe(firstPara);

    // First body char arrives -> code block renders, settled paragraph DOM node identity is preserved!
    rerender(<StreamingMarkdown messageKey="msg-1" text={"First paragraph.\n\n```python\nx = 1"} streaming={true} />);
    const pre = container.querySelector("pre");
    expect(pre).not.toBeNull();
    expect(pre?.querySelector("code.language-python")?.textContent).toContain("x = 1");
    expect(container.querySelector("p")).toBe(firstPara);
  });

  it("blocks unsafe javascript: links and renders clean React elements without dangerouslySetInnerHTML", () => {
    const { container } = render(
      <StreamingMarkdown
        text={"[bad](javascript:alert(1)) and [good](https://example.com)"}
        streaming={false}
      />,
    );
    const links = container.querySelectorAll("a");
    expect(links).toHaveLength(1);
    expect(links[0]!.getAttribute("href")).toBe("https://example.com/");
    expect(container.textContent).toContain("bad");
  });

  it("ErrorBoundary catches render errors, allows Retry view, and provides safe URL/JSON parsers", () => {
    expect(parseSafeUrl("https://example.com/a")?.hostname).toBe("example.com");
    expect(parseSafeUrl("javascript:alert(1)")).toBeNull();
    expect(parseSafeUrl("not a url")).toBeNull();
    expect(parseSafeHref("/v1/library/img.png", { allowRelative: true })).toBe("/v1/library/img.png");
    expect(parseSafeHref("/../etc/passwd", { allowRelative: true })).toBeNull();
    expect(parseSafeJson<{ a: number }>('{"a":1}')).toEqual({ a: 1 });
    expect(parseSafeJson("{bad")).toBeNull();

    const spy = vi.spyOn(console, "error").mockImplementation(() => {});
    let shouldThrow = true;
    function Bomb() {
      if (shouldThrow) throw new Error("Boom in widget");
      return <div>Recovered content</div>;
    }

    render(
      <ErrorBoundary label="Chat pane">
        <Bomb />
      </ErrorBoundary>,
    );
    expect(screen.getByRole("alert")).toHaveTextContent("Boom in widget");
    expect(screen.getByRole("button", { name: "Copy error details" })).toBeTruthy();

    shouldThrow = false;
    fireEvent.click(screen.getByRole("button", { name: "Retry view" }));
    expect(screen.getByText("Recovered content")).toBeTruthy();
    spy.mockRestore();
  });

  it("useStickToBottom tracks user scroll-up intent without detaching on content growth", () => {
    function Harness() {
      const stick = useStickToBottom({ thresholdPx: 24 });
      const [lines, setLines] = useState(1);
      return (
        <div>
          <div data-testid="state">{stick.scrollState}</div>
          <div data-testid="pinned">{String(stick.isPinnedToBottom)}</div>
          <div data-testid="below">{String(stick.isNewContentBelow)}</div>
          <button type="button" onClick={() => setLines((n) => n + 1)}>
            Append
          </button>
          <button type="button" onClick={() => stick.notifyContentAppended()}>
            NotifyAppend
          </button>
          <button type="button" onClick={() => stick.scrollToBottom("auto")}>
            Jump
          </button>
          <div ref={stick.scrollRef} data-testid="viewport" style={{ height: 100, overflowY: "auto" }}>
            <div ref={stick.contentRef}>{lines}</div>
          </div>
        </div>
      );
    }

    render(<Harness />);
    const vp = screen.getByTestId("viewport");
    Object.defineProperty(vp, "clientHeight", { value: 100, configurable: true });
    Object.defineProperty(vp, "scrollHeight", { value: 1000, configurable: true });
    let scrollTopVal = 900;
    Object.defineProperty(vp, "scrollTop", {
      get: () => scrollTopVal,
      set: (v: number) => {
        scrollTopVal = v;
      },
      configurable: true,
    });

    // Content growth while pinned keeps pinned = true
    fireEvent.click(screen.getByText("NotifyAppend"));
    expect(screen.getByTestId("pinned").textContent).toBe("true");

    // Explicit wheel up + scroll decreases scrollTop -> USER_PAUSED
    fireEvent.wheel(vp, { deltaY: -120 });
    scrollTopVal = 500;
    fireEvent.scroll(vp);
    expect(screen.getByTestId("pinned").textContent).toBe("false");
    expect(screen.getByTestId("state").textContent).toBe("USER_PAUSED");

    // New content arriving while unpinned -> NEW_CONTENT_BELOW
    fireEvent.click(screen.getByText("NotifyAppend"));
    expect(screen.getByTestId("below").textContent).toBe("true");
    expect(screen.getByTestId("state").textContent).toBe("NEW_CONTENT_BELOW");

    // Clicking Jump re-pins
    act(() => {
      fireEvent.click(screen.getByText("Jump"));
    });
    expect(screen.getByTestId("pinned").textContent).toBe("true");
    expect(screen.getByTestId("below").textContent).toBe("false");
  });
});
