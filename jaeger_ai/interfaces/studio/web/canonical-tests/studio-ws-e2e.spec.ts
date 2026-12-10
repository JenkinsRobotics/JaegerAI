import { expect, test, type Page } from "@playwright/test";

async function currentStudioSession(page: Page): Promise<{ studioId: string; gwId: string }> {
  const section = page.locator("section.card.conversation");
  await expect(section).toHaveAttribute("data-chat-session", /^gateway-sess_/);
  const studioId = (await section.getAttribute("data-chat-session"))!;
  return { studioId, gwId: studioId.slice("gateway-".length) };
}

async function openFreshStudioSession(page: Page): Promise<{ studioId: string; gwId: string }> {
  await page.goto("/?ws_chat=1");
  const initial = await currentStudioSession(page);
  await page.locator("button.chat-tab-new").click();
  await expect(page.locator("section.card.conversation")).not.toHaveAttribute("data-chat-session", initial.studioId);
  return currentStudioSession(page);
}

test.describe("Real Studio canonical /v1/rpc/ws chat (Stage 2 + Stage 3)", () => {
  test("file send + lost ACK + mid-stream reconnect + ordinary Refresh (zero legacy host calls)", async ({
    page,
    request,
  }) => {
    const pageErrors: string[] = [];
    page.on("pageerror", (err) => pageErrors.push(err.message));

    const healthBody = (await (await request.get("/health")).json()) as {
      ok: boolean;
      worker_fault_mode?: string;
      subsystems?: Array<{ name: string; healthy: boolean; isolated: boolean; detail: string }>;
    };
    expect(healthBody.ok).toBe(true);
    if (healthBody.worker_fault_mode === "stopped" || healthBody.worker_fault_mode === "hung") {
      await expect
        .poll(async () => {
          const h = (await (await request.get("/health")).json()) as {
            subsystems?: Array<{ name: string; healthy: boolean; isolated: boolean; detail: string }>;
          };
          const subs = h.subsystems ?? [];
          if (subs.length !== 3) return false;
          if (healthBody.worker_fault_mode === "hung") {
            return subs.every((s) => s.isolated && !s.healthy && s.detail.includes("startup_timeout"));
          }
          return subs.every((s) => s.isolated && !s.healthy && s.detail.includes("disabled"));
        })
        .toBe(true);
    }

    expect((await request.post("/__proof/reset")).ok()).toBe(true);
    const { studioId, gwId } = await openFreshStudioSession(page);

    // Arm fault proxy to sever the WS connection mid-stream before prompt.submit ACK reaches Studio
    expect((await request.post("/__proof/arm-drop-next-ack")).ok()).toBe(true);

    // Attach a real file in normal Studio Composer and send
    await page.getByTestId("studio-file-input").setInputFiles({
      name: "studio-proof.txt",
      mimeType: "text/plain",
      buffer: Buffer.from("token=STUDIO_REAL_WS_TOKEN\n", "utf-8"),
    });
    await expect(page.getByTestId("studio-attached-file")).toContainText("studio-proof.txt");

    await page.getByLabel("Message the agent").fill("Check attached studio proof file");
    await page.locator("button.composer-send").click();

    // Chunk 1 streams in after automatic reconnect + replay BEFORE releasing turn
    const assistantMsg = page.locator(".exchange .msg.assistant").last();
    await expect(assistantMsg).toContainText("Part 1: STUDIO_REAL_WS_TOKEN |");

    // Release backend turn -> Part 2 + message.complete arrive on live socket
    expect((await request.post("/__proof/release-turn")).ok()).toBe(true);
    await expect(assistantMsg).toContainText("Part 1: STUDIO_REAL_WS_TOKEN | Part 2: recovered-mid-stream");

    // Verify Gateway ground truth: 1 upload, 1 execution, 1 dropped ACK, 1 replayed ACK, 0 legacy HTTP calls
    const statusRes = await request.get(`/__proof/status?session_id=${encodeURIComponent(gwId)}`);
    expect(statusRes.ok()).toBe(true);
    const truth = (await statusRes.json()) as {
      execution_count: number;
      dropped_ack_count: number;
      replayed_ack_observed: number;
      legacy_http_calls: string[];
      upload_files: string[];
      upload_contents: string[];
      db_messages: Array<{ role: string; content: string }>;
    };
    expect(truth.dropped_ack_count).toBe(1);
    expect(truth.replayed_ack_observed).toBe(1);
    expect(truth.execution_count).toBe(1);
    expect(truth.legacy_http_calls).toEqual([]);
    expect(truth.upload_files).toHaveLength(1);
    expect(truth.upload_files[0]).toContain("studio-proof.txt");
    expect(truth.upload_contents).toEqual(["token=STUDIO_REAL_WS_TOKEN\n"]);
    expect(truth.db_messages.map((m) => m.role)).toEqual(["user", "assistant"]);

    // Ordinary browser Refresh on the exact same URL restores the same Studio session and history
    await page.reload();
    await expect(page.locator("section.card.conversation")).toHaveAttribute("data-chat-session", studioId);
    await expect(page.locator(".exchange .msg.user").last()).toContainText("Check attached studio proof file");
    await expect(page.locator(".exchange .msg.assistant").last()).toContainText(
      "Part 1: STUDIO_REAL_WS_TOKEN | Part 2: recovered-mid-stream",
    );
    expect(pageErrors).toEqual([]);
  });

  test("tab switching mid-stream keeps Tab A streaming in background without hijacking Tab B", async ({
    page,
    request,
  }) => {
    const pageErrors: string[] = [];
    page.on("pageerror", (err) => pageErrors.push(err.message));

    expect((await request.post("/__proof/reset")).ok()).toBe(true);
    const tabA = await openFreshStudioSession(page);

    // Start held turn in Tab A
    await page.getByLabel("Message the agent").fill("[HOLD] token=TAB_A_STREAM");
    await page.locator("button.composer-send").click();
    await expect(page.locator(".exchange .msg.assistant").last()).toContainText("Part 1: TAB_A_STREAM |");

    // Open Tab B via Studio's real '+' tab button mid-stream (pure WS session.create)
    await page.locator("button.chat-tab-new").click();
    await expect(page.locator("section.card.conversation")).not.toHaveAttribute("data-chat-session", tabA.studioId);
    const tabB = await currentStudioSession(page);

    // Tab B is immediately ready and independent of Tab A's active stream
    await page.getByLabel("Message the agent").fill("token=TAB_B_FAST");
    await page.locator("button.composer-send").click();
    await expect(page.locator(".exchange .msg.assistant").last()).toContainText(
      "Part 1: TAB_B_FAST | Part 2: recovered-mid-stream",
    );

    // Release Tab A while viewing Tab B: Tab B must remain active (no focus hijack!)
    expect((await request.post(`/__proof/release-session?session_id=${encodeURIComponent(tabA.gwId)}`)).ok()).toBe(true);
    await page.waitForTimeout(250);
    await expect(page.locator("section.card.conversation")).toHaveAttribute("data-chat-session", tabB.studioId);
    await expect(page.locator(".exchange .msg.assistant").last()).toContainText("TAB_B_FAST");

    // Switch back to Tab A via real tab bar -> Tab A's completed reply is present
    const tabButtons = page.locator('.chat-tabs [role="tab"]');
    const tabCount = await tabButtons.count();
    expect(tabCount).toBeGreaterThanOrEqual(2);
    await tabButtons.nth(tabCount - 2).click();
    await expect(page.locator("section.card.conversation")).toHaveAttribute("data-chat-session", tabA.studioId);
    await expect(page.locator(".exchange .msg.assistant").last()).toContainText(
      "Part 1: TAB_A_STREAM | Part 2: recovered-mid-stream",
    );

    const truth = (await (await request.get("/__proof/status")).json()) as { legacy_http_calls: string[] };
    expect(truth.legacy_http_calls).toEqual([]);
    expect(pageErrors).toEqual([]);
  });

  test("Stop targets only the active tab via prompt.stop with zero /api/stop fallback", async ({ page, request }) => {
    const pageErrors: string[] = [];
    page.on("pageerror", (err) => pageErrors.push(err.message));

    expect((await request.post("/__proof/reset")).ok()).toBe(true);
    const tabA = await openFreshStudioSession(page);

    // Start held turn in Tab A
    await page.getByLabel("Message the agent").fill("[HOLD] token=KEEP_TAB_A_ALIVE");
    await page.locator("button.composer-send").click();
    await expect(page.locator(".exchange .msg.assistant").last()).toContainText("Part 1: KEEP_TAB_A_ALIVE |");

    // Open Tab B and start held turn in Tab B
    await page.locator("button.chat-tab-new").click();
    await expect(page.locator("section.card.conversation")).not.toHaveAttribute("data-chat-session", tabA.studioId);
    const tabB = await currentStudioSession(page);

    await page.getByLabel("Message the agent").fill("[HOLD] token=STOP_ONLY_TAB_B");
    await page.locator("button.composer-send").click();
    await expect(page.locator(".exchange .msg.assistant").last()).toContainText("Part 1: STOP_ONLY_TAB_B |");

    // Click Stop in Tab B -> must send prompt.stop ONLY for Tab B, ZERO /api/stop
    const stopBtn = page.locator("button.composer-stop");
    await expect(stopBtn).toBeVisible();
    await stopBtn.click();

    await expect(page.locator(".exchange .msg.assistant").last()).toContainText(`Stopped: ${tabB.gwId}`);

    const truthAfterStop = (await (await request.get("/__proof/status")).json()) as {
      legacy_http_calls: string[];
      prompt_stop_calls: Array<{ session_id: string; execution_generation: number }>;
    };
    expect(truthAfterStop.legacy_http_calls).toEqual([]);
    expect(truthAfterStop.prompt_stop_calls).toHaveLength(1);
    expect(truthAfterStop.prompt_stop_calls[0]?.session_id).toBe(tabB.gwId);
    expect(truthAfterStop.prompt_stop_calls[0]?.execution_generation).toBeGreaterThanOrEqual(1);

    // Tab A must still complete normally once released
    expect((await request.post(`/__proof/release-session?session_id=${encodeURIComponent(tabA.gwId)}`)).ok()).toBe(true);
    const tabButtons = page.locator('.chat-tabs [role="tab"]');
    const tabCount = await tabButtons.count();
    expect(tabCount).toBeGreaterThanOrEqual(2);
    await tabButtons.nth(tabCount - 2).click();
    await expect(page.locator("section.card.conversation")).toHaveAttribute("data-chat-session", tabA.studioId);
    await expect(page.locator(".exchange .msg.assistant").last()).toContainText(
      "Part 1: KEEP_TAB_A_ALIVE | Part 2: recovered-mid-stream",
    );
    expect(pageErrors).toEqual([]);
  });

  test("approval request recovers across browser reload and resolves via WS request.respond", async ({
    page,
    request,
  }) => {
    const pageErrors: string[] = [];
    page.on("pageerror", (err) => pageErrors.push(err.message));

    expect((await request.post("/__proof/reset")).ok()).toBe(true);
    const { studioId, gwId } = await openFreshStudioSession(page);

    // Trigger a turn that opens a real Gateway approval request
    await page.getByLabel("Message the agent").fill("[APPROVE] run deployment check");
    await page.locator("button.composer-send").click();

    const dialog = page.getByTestId("studio-approval-dialog");
    await expect(dialog).toBeVisible();
    await expect(dialog).toContainText("shell");
    await expect(dialog).toContainText("Run release deploy check");
    const promptId = (await dialog.getAttribute("data-prompt-id"))!;
    expect(promptId.length).toBeGreaterThan(3);

    // Reload browser mid-approval -> Studio restores the same session AND recovers the open approval dialog
    await page.reload();
    await expect(page.locator("section.card.conversation")).toHaveAttribute("data-chat-session", studioId);
    const recoveredDialog = page.getByTestId("studio-approval-dialog");
    await expect(recoveredDialog).toBeVisible();
    await expect(recoveredDialog).toHaveAttribute("data-prompt-id", promptId);
    await expect(recoveredDialog).toContainText("Run release deploy check");

    // Approve via WS request.respond
    await recoveredDialog.getByRole("button", { name: "Approve once" }).click();
    await expect(recoveredDialog).toHaveCount(0);
    await expect(page.locator(".exchange .msg.assistant").last()).toContainText("Approved via WS: approved");

    const truth = (await (await request.get("/__proof/status")).json()) as {
      legacy_http_calls: string[];
      request_respond_calls: Array<{
        prompt_id: string;
        session_id: string;
        execution_generation: number;
        decision: string;
      }>;
    };
    expect(truth.legacy_http_calls).toEqual([]);
    expect(truth.request_respond_calls).toEqual([
      {
        prompt_id: promptId,
        session_id: gwId,
        execution_generation: 1,
        decision: "approve",
      },
    ]);
    expect(pageErrors).toEqual([]);
  });
});
