import { expect, test } from "@playwright/test";

test.describe("Canonical /v1/rpc/ws browser proof", () => {
  test("sends a file, loses ACK, reconnects mid-stream, and recovers once", async ({ page, request }) => {
    const pageErrors: string[] = [];
    page.on("pageerror", (err) => pageErrors.push(err.message));

    expect((await request.post("/__proof/reset")).ok()).toBe(true);

    const storageKey = `canonical_proof_lost_ack_${Date.now()}`;
    await page.goto(`/?surface=canonical-chat&model=gpt-5.4-mini&storageKey=${storageKey}`);

    await expect(page.getByTestId("canonical-connection-state")).toHaveText("connected");
    const sessionEl = page.getByTestId("canonical-session-id");
    await expect(sessionEl).not.toHaveText("initializing…");
    const sessionId = (await sessionEl.textContent())!.trim();
    expect(sessionId.length).toBeGreaterThan(3);

    // Arm the fault proxy to drop the next prompt.submit ACK right after chunk 1 is emitted mid-stream
    const armRes = await request.post("/__proof/arm-drop-next-ack");
    expect(armRes.ok()).toBe(true);

    // Attach a real file via the browser file input and send the message
    await page.getByTestId("canonical-file-input").setInputFiles({
      name: "proof-doc.txt",
      mimeType: "text/plain",
      buffer: Buffer.from("token=PROOF_TOKEN_8798_ISOLATED\n", "utf-8"),
    });
    await expect(page.getByTestId("canonical-attached-file")).toContainText("proof-doc.txt");

    await page.getByTestId("canonical-prompt-input").fill("Verify attached proof file");
    await page.getByTestId("canonical-send-btn").click();

    // Wait for real socket drop, automatic reconnect, chunk-1 replay, AND replayed ACK from journal retry
    await expect(page.getByTestId("canonical-reconnect-count")).toHaveText("reconnects: 1");
    await expect(page.getByTestId("canonical-replayed-count")).toHaveText("replayed: 1");
    await expect(page.getByTestId("canonical-pending-count")).toHaveText("pending: 0");

    // Confirm chunk 1 is already streaming in the DOM BEFORE releasing the turn
    const assistantBubble = page.locator('[data-testid="canonical-message"][data-role="assistant"]');
    await expect(assistantBubble).toHaveCount(1);
    await expect(assistantBubble).toContainText("Part 1: PROOF_TOKEN_8798_ISOLATED |");

    // Release the backend turn -> Part 2 + message.complete arrive over the live reconnected pump
    const releaseRes = await request.post("/__proof/release-turn");
    expect(releaseRes.ok()).toBe(true);

    await expect(assistantBubble).toHaveAttribute("data-status", "complete");
    await expect(assistantBubble).toContainText("Part 1: PROOF_TOKEN_8798_ISOLATED | Part 2: recovered-mid-stream");

    // Exactly 2 DOM messages: 1 user + 1 assistant, zero errors, durable journal empty
    await expect(page.getByTestId("canonical-message")).toHaveCount(2);
    await expect(page.locator('[data-testid="canonical-message"][data-role="user"]')).toHaveCount(1);
    await expect(page.getByTestId("canonical-error")).toHaveCount(0);
    const remainingJournal = await page.evaluate((k) => window.localStorage.getItem(k), storageKey);
    expect(remainingJournal).toBeNull();
    expect(pageErrors).toEqual([]);

    // Verify real Gateway ground truth on disk + SQLite: 1 upload, 1 execution, 1 complete reply
    const statusRes = await request.get(`/__proof/status?session_id=${encodeURIComponent(sessionId)}`);
    expect(statusRes.ok()).toBe(true);
    const truth = (await statusRes.json()) as {
      execution_count: number;
      dropped_ack_count: number;
      replayed_ack_observed: number;
      model_received: string | null;
      upload_files: string[];
      upload_contents: string[];
      db_messages: Array<{ role: string; content: string }>;
    };

    expect(truth.dropped_ack_count).toBe(1);
    expect(truth.replayed_ack_observed).toBe(1);
    expect(truth.execution_count).toBe(1);
    expect(truth.model_received).toBe("gpt-5.4-mini");
    expect(truth.upload_files).toHaveLength(1);
    expect(truth.upload_files[0]).toContain("proof-doc.txt");
    expect(truth.upload_contents).toEqual(["token=PROOF_TOKEN_8798_ISOLATED\n"]);
    expect(truth.db_messages.map((m) => m.role)).toEqual(["user", "assistant"]);
    expect(truth.db_messages[1]?.content).toBe("Part 1: PROOF_TOKEN_8798_ISOLATED | Part 2: recovered-mid-stream");
  });

  test("ordinary browser Refresh on the same URL restores the active session and completed conversation", async ({
    page,
    request,
  }) => {
    const pageErrors: string[] = [];
    page.on("pageerror", (err) => pageErrors.push(err.message));

    expect((await request.post("/__proof/reset")).ok()).toBe(true);

    // Open the exact default URL WITHOUT ?session=... or ?storageKey=... before pressing Refresh
    await page.goto("/?surface=canonical-chat");

    await expect(page.getByTestId("canonical-connection-state")).toHaveText("connected");
    const sessionEl = page.getByTestId("canonical-session-id");
    await expect(sessionEl).not.toHaveText("initializing…");
    const originalSessionId = (await sessionEl.textContent())!.trim();
    expect(originalSessionId.length).toBeGreaterThan(3);

    await page.getByTestId("canonical-file-input").setInputFiles({
      name: "refresh-doc.txt",
      mimeType: "text/plain",
      buffer: Buffer.from("token=REFRESH_PERSIST_OK\n", "utf-8"),
    });
    await page.getByTestId("canonical-prompt-input").fill("Persist across ordinary refresh");
    await page.getByTestId("canonical-send-btn").click();

    const assistantBubble = page.locator('[data-testid="canonical-message"][data-role="assistant"]');
    await expect(assistantBubble).toHaveAttribute("data-status", "complete");
    await expect(assistantBubble).toContainText("Part 1: REFRESH_PERSIST_OK | Part 2: recovered-mid-stream");
    await expect(page.getByTestId("canonical-message")).toHaveCount(2);

    // Press ordinary Refresh (same URL, NO ?session=... added!)
    await page.reload();

    await expect(page.getByTestId("canonical-connection-state")).toHaveText("connected");
    await expect(page.getByTestId("canonical-session-id")).toHaveText(originalSessionId);
    await expect(page.getByTestId("canonical-message")).toHaveCount(2);
    await expect(page.locator('[data-testid="canonical-message"][data-role="user"]')).toContainText(
      "Persist across ordinary refresh",
    );
    await expect(page.locator('[data-testid="canonical-message"][data-role="assistant"]')).toContainText(
      "Part 1: REFRESH_PERSIST_OK | Part 2: recovered-mid-stream",
    );
    expect(page.url()).not.toContain("session=");
    expect(pageErrors).toEqual([]);
  });
});
