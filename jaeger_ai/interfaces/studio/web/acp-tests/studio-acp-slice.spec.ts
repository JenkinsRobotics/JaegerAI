import { expect, test, type APIRequestContext, type Page } from "@playwright/test";

async function proveAcpAgentVerticalSlice(
  page: Page,
  request: APIRequestContext,
  agentId: "gemini" | "codex",
) {
  const pageErrors: string[] = [];
  page.on("pageerror", (err) => pageErrors.push(err.message));

  expect((await request.post("/__proof/reset")).ok()).toBe(true);
  const gwSid = `sess_bot_${agentId}`;
  const studioSid = `gateway-${gwSid}`;

  // Open isolated Studio directly on the ACP specialist bot session via default canonical WS (no ?ws_chat=1 flag needed)
  await page.goto(`/?session=${encodeURIComponent(gwSid)}`);
  await expect(page.locator("section.card.conversation")).toHaveAttribute("data-chat-session", studioSid);

  // 1) Send a coding task -> live streaming + approval dialog + reload recovery + preserved worktree
  await page.getByLabel("Message the agent").fill(`Write ${agentId} isolated worktree file`);
  await page.locator("button.composer-send").click();

  const dialog = page.getByTestId("studio-approval-dialog");
  await expect(dialog).toBeVisible();
  await expect(dialog).toContainText(`acp:${agentId}`);
  await expect(dialog).toContainText(`Write ${agentId}_slice.txt inside isolated worktree`);
  const promptId = (await dialog.getAttribute("data-prompt-id"))!;
  expect(promptId.length).toBeGreaterThan(3);

  // Reload browser mid-approval -> Studio restores the exact bot session AND open approval card
  await page.reload();
  await expect(page.locator("section.card.conversation")).toHaveAttribute("data-chat-session", studioSid);
  const recovered = page.getByTestId("studio-approval-dialog");
  await expect(recovered).toBeVisible();
  await expect(recovered).toHaveAttribute("data-prompt-id", promptId);

  // Approve once via canonical WS request.respond
  await recovered.getByRole("button", { name: "Approve once" }).click();
  await expect(recovered).toHaveCount(0);

  // Answer completes cleanly and NEVER includes synthetic thought text
  const assistantMsg = page.locator(".exchange .msg.assistant").last();
  await expect(assistantMsg).toContainText(`ACP ${agentId}: awaiting approval... Saved ${agentId}_slice.txt in isolated worktree.`);
  await expect(assistantMsg).not.toContainText(`HIDDEN_THOUGHT_${agentId.toUpperCase()}`);

  // Verify ground truth: preserved isolated worktree with file, original git repo clean, ZERO legacy HTTP calls
  const statusRes = await request.get(`/__proof/status?session_id=${encodeURIComponent(gwSid)}`);
  expect(statusRes.ok()).toBe(true);
  const truth = (await statusRes.json()) as {
    legacy_http_calls: string[];
    request_respond_calls: Array<{ prompt_id: string; session_id: string; decision: string }>;
    repo_dirty_files: string[];
    worktrees: Array<{ thread_id: string; dirty: boolean }>;
    worktree_files: Record<string, Record<string, string>>;
  };
  expect(truth.legacy_http_calls).toEqual([]);
  expect(truth.repo_dirty_files).toEqual([]);
  expect(truth.request_respond_calls).toHaveLength(1);
  expect(truth.request_respond_calls[0]).toMatchObject({
    prompt_id: promptId,
    session_id: gwSid,
    decision: "approve",
  });
  const wt = truth.worktrees.find((item) => item.thread_id === gwSid);
  expect(wt).toBeTruthy();
  expect(wt?.dirty).toBe(true);
  expect(truth.worktree_files[gwSid]?.[`${agentId}_slice.txt`]).toBe(`verified-${agentId}-worktree`);

  // 2) Send a held turn -> click Stop -> prompt.stop delivers ACP session/cancel to the exact child turn
  await page.getByLabel("Message the agent").fill("[HOLD] run long check");
  await page.locator("button.composer-send").click();
  await expect(page.locator(".exchange .msg.assistant").last()).toContainText(`ACP ${agentId}: streaming active turn...`);

  const stopBtn = page.locator("button.composer-stop");
  await expect(stopBtn).toBeVisible();
  await stopBtn.click();

  await expect
    .poll(async () => {
      const s = (await (await request.get(`/__proof/status?session_id=${encodeURIComponent(gwSid)}`)).json()) as {
        cancel_markers: Record<string, string>;
        prompt_stop_calls: Array<{ session_id: string; execution_generation: number }>;
        legacy_http_calls: string[];
      };
      return {
        marker: s.cancel_markers[agentId] || "",
        stops: s.prompt_stop_calls.length,
        legacy: s.legacy_http_calls.length,
      };
    })
    .toEqual({
      marker: `CANCELLED:${agentId}:acp_${agentId}_turn`,
      stops: 1,
      legacy: 0,
    });

  expect(pageErrors).toEqual([]);
}

test.describe("Isolated Studio ACP Vertical Slice (Gemini & Pinned Codex Adapter)", () => {
  test("Gemini ACP vertical slice: streaming, approval recovery, preserved worktree, Stop", async ({
    page,
    request,
  }) => {
    await proveAcpAgentVerticalSlice(page, request, "gemini");
  });

  test("Codex pinned-adapter ACP vertical slice: streaming, approval recovery, preserved worktree, Stop", async ({
    page,
    request,
  }) => {
    await proveAcpAgentVerticalSlice(page, request, "codex");
  });
});
