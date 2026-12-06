import { test, expect } from '@playwright/test';

test('the full foundation drives Gateway tool work and retains inline activity after reload', async ({page}) => {
  await page.route('**/api/chat/suggest', route => route.fulfill({
    json: { responses: [{ ok: true, content: 'Show me the file you created.' }] },
  }));
  await page.goto('/#chat');
  await expect(page.getByRole('status').filter({hasText:'Ready'})).toBeVisible({timeout: 30000});
  await page.getByLabel('Message the agent').fill('Create release-evidence.txt with the release check result');
  await page.getByLabel('Message the agent').press('Enter');
  await expect(page.locator('.msg.assistant').filter({hasText: 'Created release-evidence.txt'})).toBeVisible({timeout: 30000});
  await expect(page.locator('.inline-activity')).toContainText('1 tool call');
  await page.reload();
  await expect(page.locator('.inline-activity')).toContainText('1 tool call');
  const pin = page.getByRole('button', { name: 'Pin checkpoint' }).last();
  await pin.click();
  await expect(pin).toHaveAttribute('aria-pressed', 'true');
  await page.getByRole('button', { name: 'Use suggestion: Show me the file you created.' }).click();
  await expect(page.getByLabel('Message the agent')).toHaveValue('Show me the file you created.');
  await page.reload();
  await expect(pin).toHaveAttribute('aria-pressed', 'true');
  const state = await (await page.request.get('/api/state')).json();
  expect(state.foundation_version).toBe('1.6.1');
  expect(state.product_version).toBe('1.0.8');
});

for (const [name, width, height] of [['desktop',1440,980],['tablet',820,1180],['phone',390,844]] as const) {
  test(`${name}: Office, assignments, logs and the foundation controls stay usable`, async ({page}) => {
    await page.setViewportSize({width, height});
    // Keep responsive coverage independent of continuous software-GPU animation.
    await page.addInitScript(() => localStorage.setItem('jaeger.office.motion', 'off'));
    const errors: string[] = [];
    page.on('pageerror', e => errors.push(e.message));
    for (const [route, text] of [['ai-office','Live Office'],['ai-assignments','Assignments & autonomy'],['ai-logs','Agent logs']]) {
      await page.goto('/#' + route);
      const frame = page.frameLocator(`iframe[title="${text}"]`);
      await expect(frame.locator('.foundation-view')).toBeVisible();
      await expect(frame.locator('body')).not.toContainText('Opening');
      await expect.poll(async () => page.frames()[1]?.evaluate(() => document.body.innerText.length) || 0).toBeGreaterThan(100);
      const overflow = await frame.locator('body').evaluate(el => el.scrollWidth > innerWidth + 2);
      expect(overflow, route + ' overflows horizontally').toBe(false);
      if (route === 'ai-office') {
        const scene = frame.locator('.office-scene-canvas').first();
        await scene.scrollIntoViewIfNeeded();
        await expect(scene).toHaveAttribute('data-ready', 'true', { timeout: 30000 });
        const clippedControls = await frame.locator('.lo-topbar button,.lo-topbar select,.lo-topbar summary').evaluateAll(els =>
          els.flatMap(el => {
            const box = el.getBoundingClientRect();
            return box.width && (box.left < 0 || box.right > innerWidth + 1)
              ? [{ control: el.getAttribute('aria-label') || el.textContent?.trim(), right: box.right, width: innerWidth }]
              : [];
          }),
        );
        expect(clippedControls).toEqual([]);
        await frame.getByText('Settings', { exact: true }).click();
        await expect(frame.getByLabel('Office motion')).toBeVisible();
        const settingsFit = await frame.locator('.lo-settings-panel').evaluate(panel => {
          const r = panel.getBoundingClientRect();
          return r.left >= 0 && r.right <= innerWidth + 1;
        });
        expect(settingsFit).toBe(true);
        await frame.getByText('Settings', { exact: true }).click();
        await page.screenshot({path: `/tmp/jaeger-ai-animated-office-${name}.png`});
      }
    }
    for (const route of ['board','efficiency','integrations','preferences','permissions','avatars','character']) {
      await page.goto('/#' + route);
      await expect(page.locator('.nx-main')).toBeVisible();
      expect(await page.locator('body').evaluate(el => el.scrollWidth > innerWidth + 2), route).toBe(false);
    }
    expect(errors).toEqual([]);
  });
}
