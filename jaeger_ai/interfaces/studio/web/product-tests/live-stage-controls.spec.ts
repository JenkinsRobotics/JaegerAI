import { expect, inventoryControls, nativeFeature, selectAuditedOption, test } from './audit-fixture';

for (const width of [390, 565, 1440]) {
  test(`Live stage controls keep working after microphone denial at ${width}px`, async ({ page }, info) => {
    await page.setViewportSize({ width, height: 900 });
    await page.addInitScript(() => {
      localStorage.setItem('jaeger.onboarding.dismissed', '1');
      localStorage.setItem('nexus.avatar.position', 'hidden');
      localStorage.removeItem('jaeger.webui.spellcoach');
      Object.defineProperty(navigator.mediaDevices, 'getUserMedia', {
        configurable: true,
        value: () => Promise.reject(new DOMException('Fixture microphone denied', 'NotAllowedError')),
      });
    });
    const resets: string[] = [];
    const characters: string[] = [];
    await page.route('**/v1/sessions/*/reset', route => {
      const session = decodeURIComponent(new URL(route.request().url()).pathname.split('/').at(-2)!);
      expect(route.request().postDataJSON()).toEqual({ reason: 'ui_new_topic' });
      resets.push(session);
      return route.fulfill({ json: { ok: true, session_id: session, context_reset_after_id: 0 } });
    });
    await page.route('**/experience/agent/face', route => {
      const { id } = route.request().postDataJSON();
      characters.push(id);
      return route.fulfill({ json: { worn: id } });
    });
    await page.route('**/experience/composer/models', route => route.fulfill({ json: { models: [] } }));
    await page.route('**/experience/composer/permissions', route => route.fulfill({ json: {
      modes: [{ id: 'ask_on_write', label: 'Ask for approval' }],
    } }));
    const speechRequests: string[] = [];
    await page.route(/\/experience\/agent\/(audio|transcribe|turn-check)$/, route => {
      speechRequests.push(route.request().url());
      return route.abort();
    });

    await page.goto('/#ai-live');
    await expect(page.locator('.ai-feature iframe')).toHaveCount(0);
    const frame = nativeFeature(page);
    const voice = frame.getByRole('button', { name: 'Voice', exact: true });
    const panel = frame.locator('.nx-workspace');
    const framePath = await panel.evaluate(() => location.pathname + location.search);
    const report = [{ route: 'ai-live', frame: framePath, state: 'Live stage with microphone denied', controls: await inventoryControls(panel) }];
    const live = frame.getByRole('button', { name: 'Live', exact: true });
    const liveDock = frame.getByRole('region', { name: 'Live Vision and Gimbal Studio' });
    await live.click();
    await expect(live).toHaveAttribute('aria-pressed', 'true');
    await expect(liveDock).toBeVisible();
    await live.click();
    await expect(liveDock).toBeHidden();
    const browser = frame.getByRole('button', { name: 'Toggle browser pane' });
    const browserPane = frame.getByRole('complementary', { name: 'Browser beside chat' });
    await browser.click();
    await expect(browser).toHaveAttribute('aria-expanded', 'true');
    await expect(browserPane).toBeVisible();
    await browser.click();
    await expect(browserPane).toBeHidden();
    const position = frame.getByRole('combobox', { name: 'Avatar position' });
    for (const placement of ['above', 'beside', 'hidden']) {
      await selectAuditedOption(position, placement);
      await expect(frame.locator('.panes')).toHaveAttribute('data-stage', placement);
    }
    const character = frame.getByRole('combobox', { name: 'Active character' });
    const current = await character.inputValue();
    const other = await character.locator('option').evaluateAll((options, active) =>
      options.map(option => (option as HTMLOptionElement).value).find(value => value !== active), current);
    expect(other).toBeTruthy();
    await selectAuditedOption(character, other!);
    await selectAuditedOption(character, current);
    expect(characters).toEqual([other, current]);

    const editor = frame.getByRole('textbox', { name: 'Message Jaeger', exact: true });
    await editor.fill('Unsent Live stage fixture');
    const add = frame.getByRole('button', { name: 'Add attachment or choose capability' });
    await add.click();
    await expect(frame.getByRole('group', { name: 'Attachments and capabilities' })).toBeVisible();
    await add.press('Escape');
    await expect(add).toHaveAttribute('aria-expanded', 'false');
    const approval = frame.getByRole('button', { name: /^Approval settings/ });
    await approval.click();
    await expect(frame.getByRole('group', { name: 'Approval policy' }).getByRole('button', { name: 'Ask for approval' })).toBeVisible();
    await approval.press('Escape');
    await expect(approval).toHaveAttribute('aria-expanded', 'false');
    const model = frame.locator('.compose-model');
    await model.click();
    await expect(frame.getByRole('slider', { name: 'Thinking effort' })).toBeVisible();
    await model.press('Escape');
    await expect(model).toHaveAttribute('aria-expanded', 'false');
    const spelling = frame.getByRole('button', { name: 'Spelling Coach on' });
    await spelling.click();
    const resumeSpelling = frame.getByRole('button', { name: 'Spelling Coach off' });
    await expect(resumeSpelling).toBeVisible();
    await resumeSpelling.click();
    await expect(spelling).toBeVisible();

    const topic = frame.getByRole('button', { name: 'New topic', exact: true });
    await expect(topic).toBeEnabled();
    await topic.click();
    await expect.poll(() => resets).toHaveLength(1);
    await expect(topic).toBeEnabled();
    await expect(frame.getByRole('alert').filter({ hasText: 'The Gateway did not confirm the new topic.' })).toHaveCount(0);
    await editor.clear();
    await frame.getByRole('button', { name: 'Record voice message' }).click();
    await expect(frame.getByText(/no microphone.*Fixture microphone denied/i)).toBeVisible();
    for (let attempt = 0; attempt < 2; attempt++) {
      await voice.click();
      await expect(frame.getByRole('alert').filter({ hasText: 'Microphone unavailable: Fixture microphone denied' })).toBeVisible({ timeout: 2500 });
      await expect(voice).toHaveAttribute('aria-pressed', 'false');
      await expect(editor).toBeEditable();
      await frame.getByRole('button', { name: 'Dismiss microphone error' }).click();
      await expect(frame.getByRole('region', { name: 'Real-time voice conversation' })).toBeHidden();
    }
    expect(speechRequests).toEqual([]);
    await info.attach('state-control-inventory', { body: JSON.stringify({ width, report }), contentType: 'application/json' });
  });
}
