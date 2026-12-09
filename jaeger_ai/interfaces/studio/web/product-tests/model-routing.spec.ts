import { confirmAuditedSelection, expect, inventoryControls, nativeFeature, openSettings, selectAuditedOption, test } from './audit-fixture';

for (const route of ['models', 'ai-models', 'ai-models-settings', 'ai-settings-settings']) for (const width of [390, 565, 1440]) {
  test(`model roles and routing save on ${route} at ${width}px`, async ({ page }, info) => {
    await page.setViewportSize({ width, height: 900 });
    await page.addInitScript(() => localStorage.setItem('jaeger.onboarding.dismissed', '1'));
    const local = 'local/fixture-a';
    const backup = 'ollama/fixture-b';
    const cloud = 'cloud/fixture-c';
    const models = [
      { id: local, provider: 'local_mlx', label: 'Fixture A' },
      { id: backup, provider: 'ollama', label: 'Fixture B' },
      { id: cloud, provider: 'openai', label: 'Fixture C', is_cloud: true },
    ];
    let routing: Record<string, string | boolean | number> = { primary: local, routing_mode: 'primary_fallback', jev_sensitive_local_only: true };
    let engine = { engine_ready: false };
    const writes: Record<string, unknown>[] = [];
    let releaseTelemetry!: () => void;
    let releasePrimary!: () => void;
    let releaseStaleCatalogue!: () => void;
    let releaseOnboarding!: () => void;
    let releaseSensitivity!: () => void;
    const telemetry = new Promise<void>(resolve => { releaseTelemetry = resolve; });
    const primary = new Promise<void>(resolve => { releasePrimary = resolve; });
    const staleCatalogue = new Promise<void>(resolve => { releaseStaleCatalogue = resolve; });
    const staleOnboarding = new Promise<void>(resolve => { releaseOnboarding = resolve; });
    const sensitivityWrite = new Promise<void>(resolve => { releaseSensitivity = resolve; });
    let telemetryStarted = false;
    let primaryPending = false;
    let holdPrimary = true;
    let failVision = true;
    let omitRouting = true;
    let holdCatalogue = false;
    let staleCataloguePending = false;
    let holdOnboarding = false;
    await page.route('**/v1/onboarding/status', async route => {
      if (holdOnboarding) await staleOnboarding;
      await route.fulfill({ json: { completed: true, model_routing: { primary: local, routing_mode: 'primary_fallback' } } });
    });
    await page.route('**/v1/models', async route => {
      const snapshot = { models, routing, active: routing.primary, jev_engine: engine };
      if (holdCatalogue && !staleCataloguePending) {
        staleCataloguePending = true;
        await staleCatalogue;
      }
      await route.fulfill({ json: snapshot });
    });
    await page.route('**/v1/models/providers', route => route.fulfill({ json: { providers: [], cloud_catalog: [] } }));
    await page.route('**/v1/models/telemetry?*', async route => {
      telemetryStarted = true;
      await telemetry;
      await route.fulfill({ json: {} });
    });
    await page.route('**/v1/routing', async route => {
      const patch = route.request().postDataJSON();
      if (route.request().method() !== 'PUT') return route.fulfill({ json: { ok: true, routing } });
      writes.push(patch);
      if (primaryPending) return route.fulfill({ status: 409, json: { error: 'Fixture routing writes overlapped' } });
      if (patch.primary === cloud && holdPrimary) {
        holdPrimary = false;
        primaryPending = true;
        await primary;
        primaryPending = false;
      }
      if (patch.vision && failVision) {
        failVision = false;
        return route.fulfill({ status: 403, json: { ok: false, error: 'Fixture vision model declined' } });
      }
      if (patch.background && omitRouting) {
        omitRouting = false;
        return route.fulfill({ json: { ok: true } });
      }
      if (typeof patch.jev_min_confidence === 'number') await sensitivityWrite;
      routing = { ...routing, ...patch };
      await route.fulfill({ json: { ok: true, routing, active: routing.primary, jev_active: routing.routing_mode === 'jev' } });
    });
    let routerInstalls = 0;
    await page.route('**/v1/models/jev/install', route => {
      expect(route.request().postDataJSON()).toEqual({ variant: 'q4_k_m' });
      const attempt = ++routerInstalls;
      if (attempt === 1) return route.fulfill({ json: { ok: true } });
      if (attempt === 2) return route.fulfill({ json: {
        ok: true, variant: 'q8_0', sha256: 'a'.repeat(64), filename: 'wrong.gguf', status: { engine_ready: true },
      } });
      engine = { engine_ready: attempt === 4 };
      return route.fulfill({ json: {
        ok: true, status: engine, filename: 'fixture.gguf', variant: 'q4_k_m', sha256: 'a'.repeat(64), warmed: attempt === 4,
      } });
    });

    const nested = route === 'ai-settings-settings';
    const settingsPanel = nested ? await openSettings(page, route, width, 'Models & JEV') : null;
    if (!nested) await page.goto(`/#${route}`);
    await expect(page.locator('.ai-feature iframe')).toHaveCount(0);
    const frame = nativeFeature(page);
    if (settingsPanel) {
      for (const name of ['Library', 'Connections', 'Compare', 'Overview']) {
        const tab = settingsPanel.getByRole('tab', { name, exact: true });
        await tab.click();
        await expect(tab).toHaveAttribute('aria-selected', 'true');
        await expect(settingsPanel.getByRole('tabpanel', { name, exact: true })).toBeVisible();
      }
    }
    const overview = frame.getByRole('tabpanel', { name: 'Overview' });
    const main = overview.getByLabel('Main Model', { exact: true });
    const fallback = overview.getByLabel('Offline Backup Model', { exact: true });
    const status = frame.locator('.jg-mh-toast');
    const framePath = await overview.evaluate(() => location.pathname + location.search);
    const report = [];
    const capture = async (state: string) => {
      report.push({ route, frame: framePath, state, controls: await inventoryControls(overview) });
    };
    try {
      await expect.poll(() => telemetryStarted).toBe(true);
      await expect(main.getByRole('option', { name: /Fixture C/ })).toHaveCount(1, { timeout: 2500 });
      await expect(main).toHaveValue(local);
      await capture('form: Primary and backup routing');
      await main.selectOption(cloud);
      await expect.poll(() => primaryPending).toBe(true);
      await fallback.selectOption(backup);
      await expect(status).toContainText('Saving model settings');
      expect(writes).toEqual([{ primary: cloud }]);
    } finally {
      releasePrimary();
      releaseTelemetry();
    }
    await confirmAuditedSelection(main, cloud);
    await confirmAuditedSelection(fallback, backup);
    await expect(status).toContainText('Offline backup set');
    expect(writes.slice(0, 2)).toEqual([{ primary: cloud }, { fallback: backup }]);
    holdCatalogue = true;
    const refreshing = frame.getByRole('button', { name: 'Refresh models', exact: true });
    const delayedRead = page.waitForResponse(response => response.url().endsWith('/v1/models'));
    try {
      await refreshing.click();
      await expect.poll(() => staleCataloguePending).toBe(true);
      await selectAuditedOption(overview.getByLabel('Coding and Debugging Model'), local);
    } finally {
      releaseStaleCatalogue();
    }
    expect((await delayedRead).ok()).toBe(true);
    await expect(refreshing).toBeEnabled();
    await expect(overview.getByLabel('Coding and Debugging Model')).toHaveValue(local);

    const vision = overview.getByLabel('Vision and Camera Model');
    const background = overview.getByLabel('Background and Automation Model');
    await vision.selectOption(local);
    await expect(status).toContainText('Fixture vision model declined');
    await expect(vision).toHaveValue('');
    await background.selectOption(backup);
    await expect(status).toContainText('Gateway could not confirm the routing settings');
    await expect(background).toHaveValue('');
    for (const [label, value, key] of [
      ['Research and Deep Analysis Model', cloud, 'research_model'],
      ['Background and Automation Model', backup, 'background'],
      ['Vision and Camera Model', local, 'vision'],
    ] as const) {
      await selectAuditedOption(overview.getByLabel(label), value);
      expect(writes.at(-1)).toEqual({ [key]: value });
    }
    const adaptive = overview.getByRole('button', { name: /^Adaptive Auto-Routing/ });
    const primaryMode = overview.getByRole('button', { name: /^Primary \+ Offline Backup/ });
    await adaptive.click();
    await expect(adaptive).toHaveAttribute('aria-pressed', 'true');
    await expect(main).toBeHidden();
    await capture('form: Adaptive routing');
    await selectAuditedOption(overview.getByLabel('Everyday On-Device Model'), local);
    await selectAuditedOption(overview.getByLabel('Deep Thinking Cloud Model'), cloud);
    const privateOnly = overview.getByRole('checkbox', { name: /Keep private/ });
    await privateOnly.press('Space');
    await expect(privateOnly).not.toBeChecked();
    await overview.getByText('Keep private & sensitive chats on this Mac', { exact: true }).click();
    await expect(privateOnly).toBeChecked();
    await overview.getByRole('button', { name: 'Advanced', exact: true }).click();
    await selectAuditedOption(overview.getByLabel('Adaptive Router Classifier'), 'builtin:jevos');
    const sensitivity = overview.getByRole('slider', { name: /^Cloud Escalation Sensitivity/ });
    const beforeSensitivity = writes.length;
    try {
      await sensitivity.focus();
      for (let change = 0; change < 3; change++) await page.keyboard.press('ArrowRight');
      await expect(sensitivity).toHaveValue('0.65', { timeout: 2000 });
      await expect.poll(() => writes.slice(beforeSensitivity)).toEqual([{ jev_min_confidence: 0.65 }]);
    } finally {
      releaseSensitivity();
    }
    await expect(sensitivity).toHaveAccessibleName('Cloud Escalation Sensitivity');
    await expect(sensitivity).toHaveAttribute('aria-valuetext', '65%');
    await expect(status).toContainText('Sensitivity updated to 65%');
    expect(writes.slice(beforeSensitivity)).toEqual([{ jev_min_confidence: 0.65 }]);
    await capture('disclosure: Advanced model routing');
    await selectAuditedOption(overview.getByLabel('Background Model', { exact: true }), local);
    await selectAuditedOption(overview.getByLabel('Vision Model', { exact: true }), backup);
    const install = overview.getByRole('button', { name: 'Install Built-in Router', exact: true });
    for (const response of [1, 2]) {
      await install.click();
      await expect.poll(() => routerInstalls).toBe(response);
      await expect(status).toContainText('Gateway did not confirm installation of the requested router.');
      await expect(install).toBeEnabled();
    }
    await install.click();
    await expect(status).toContainText('Installed fixture.gguf (SHA256 verified). The built-in router is unavailable.');
    await expect(install).toBeEnabled();
    await install.click();
    await expect(overview.getByText('Built-in Adaptive Router Ready')).toBeVisible();
    await expect(status).toContainText('Installed fixture.gguf (SHA256 verified).');
    await primaryMode.click();
    await expect(primaryMode).toHaveAttribute('aria-pressed', 'true');
    await expect(main).toHaveValue(cloud);
    expect(routing).toMatchObject({ primary: cloud, fallback: backup, vision: backup });
    holdOnboarding = true;
    const reloadedCatalogue = page.waitForResponse(response => response.url().endsWith('/v1/models') && response.ok());
    const reloadedOnboarding = page.waitForResponse(response => response.url().endsWith('/v1/onboarding/status') && response.ok());
    try {
      await page.reload();
      if (settingsPanel) {
        const nav = frame.getByRole('navigation', { name: 'Settings categories' });
        const menu = nav.locator('.jg-category-toggle');
        await expect(nav).toBeVisible();
        if (await menu.isVisible() && await menu.getAttribute('aria-expanded') !== 'true') await menu.click();
        await nav.getByRole('button', { name: 'Models & JEV', exact: true }).click();
      }
      expect(await (await reloadedCatalogue).json()).toMatchObject({ models, routing });
      await expect(main).toHaveValue(cloud);
      await expect(fallback).toHaveValue(backup);
    } finally {
      releaseOnboarding();
    }
    expect((await reloadedOnboarding).ok()).toBe(true);
    await expect(frame.getByRole('button', { name: 'Refresh models' })).toBeEnabled();
    await expect(main).toHaveValue(cloud);
    await expect(fallback).toHaveValue(backup);
    await expect(vision).toHaveValue(backup);
    await info.attach('state-control-inventory', { body: JSON.stringify({ width, report }), contentType: 'application/json' });
  });
}
