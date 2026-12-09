import { expect, inventoryControls, test } from './audit-fixture';

for (const width of [390, 565, 1440]) {
  test(`About scrolls feature cards and opens the configured source reference at ${width}px`, async ({ page }, info) => {
    await page.setViewportSize({ width, height: 900 });
    await page.addInitScript(() => localStorage.setItem('jaeger.onboarding.dismissed', '1'));
    const repository = 'https://github.com/JenkinsRobotics/JaegerAI';
    await page.context().route(repository, route => route.fulfill({
      contentType: 'text/html', body: '<title>Fixture source reference</title><p>Fixture repository link</p>',
    }));
    await page.route('**/api/updates', route => route.fulfill({ json: { version: '1.2.3-fixture', repository, releases: repository + '/releases' } }));
    await page.goto('/#about');
    const details = page.locator('.settings-page');
    await expect(details.getByText('1.2.3-fixture', { exact: true })).toBeVisible();
    const features = details.getByRole('region', { name: 'Key features' });
    const cards = features.locator('.about-cards');
    const readPosition = () => cards.evaluate(element => element.scrollLeft);
    const report = [{ route: 'about', frame: '/', state: 'Build information and key features', controls: await inventoryControls(details) }];
    await expect.poll(readPosition).toBe(0);
    await features.getByRole('button', { name: 'More features', exact: true }).click();
    await expect.poll(readPosition).toBeGreaterThan(0);
    await features.getByRole('button', { name: 'Earlier features', exact: true }).click();
    await expect.poll(readPosition).toBe(0);
    const popupReady = page.waitForEvent('popup');
    await details.getByRole('link', { name: 'github.com/JenkinsRobotics/JaegerAI', exact: true }).click();
    const popup = await popupReady;
    await expect(popup).toHaveURL(repository);
    await expect(popup.getByText('Fixture repository link')).toBeVisible();
    await popup.close();
    await info.attach('state-control-inventory', { body: JSON.stringify({ width, report }), contentType: 'application/json' });
  });
}
