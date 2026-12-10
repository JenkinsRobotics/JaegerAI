import type { Locator, Page } from '@playwright/test';
import { expect, inventoryControls as controls, nativeFeature, selectAuditedOption, test } from './audit-fixture';
import { writeFile } from 'node:fs/promises';
import { sections } from '../src/navigation';
import { enginePages, productTitles } from '../src/product/registry';
import { SCHEMA_PAGES, SETTINGS_ALIASES } from '../src/settings/catalog';

const navigation = sections(() => null);
const routes = [...new Set([...navigation.flatMap(section => section.items.map(item => item.id)), ...Object.keys(productTitles)])];

for (const width of [390, 565, 1440]) {
  test(`every capability link has a distinct name and opens its destination at ${width}px`, async ({ page }, info) => {
    const route = 'capabilities';
    await page.setViewportSize({ width, height: 900 });
    await page.addInitScript(openedWorkspace);
    await page.goto(`/#${route}`);
    const search = page.getByRole('searchbox', { name: 'Search capabilities' });
    const links = page.getByRole('link', { name: /^Open controls for / });
    await expect(links).toHaveCount(19);
    const report = [{ route, frame: '/', state: 'page: Capability map', controls: await controls(page.mainFrame()) }];
    const results: { label: string; expected: string; observed: string | null }[] = [];
    try {
      const targets = await links.evaluateAll(nodes => nodes.map(node => ({
        label: node.getAttribute('aria-label')!,
        expected: (node as HTMLAnchorElement).hash.slice(1),
      })));
      expect(new Set(targets.map(target => target.label)).size).toBe(targets.length);
      await search.fill('no matching capability audit search');
      await expect(page.getByText('No matching capabilities.')).toBeVisible();
      await expect(links).toHaveCount(0);
      await search.clear();
      await expect(links).toHaveCount(targets.length);
      const active = page.locator('[data-studio-route]');
      for (const target of targets) {
        const result = { ...target, observed: null as string | null };
        results.push(result);
        await page.getByRole('link', { name: target.label, exact: true }).click();
        await expect(active).toHaveAttribute('data-studio-route', target.expected);
        result.observed = await active.getAttribute('data-studio-route');
        await page.goBack();
        await expect(active).toHaveAttribute('data-studio-route', route);
      }
    } finally {
      await info.attach('state-control-inventory', { body: JSON.stringify({ width, report }), contentType: 'application/json' });
      await info.attach('capability-link-results', { body: JSON.stringify({ route, width, results }), contentType: 'application/json' });
    }
  });
}

const embodimentLinks = [
  ['primary model', 'models'],
  ['runtime and resource limits', 'runtime-settings'],
  ['voice and hearing', 'voice'],
  ['perception', 'audio-settings'],
  ['avatar packs', 'config-avatars'],
  ['avatar output', 'avatar-settings'],
  ['robot and devices', 'config-device'],
  ['stream deck cockpit', 'stream-deck'],
  ['display channels', 'config-outputs'],
  ['connected worlds', 'config-integrations'],
] as const;

for (const width of [390, 565, 1440]) {
  test(`every Models & embodiment link opens the intended controls at ${width}px`, async ({ page }, info) => {
    const route = 'embodiment';
    await page.setViewportSize({ width, height: 900 });
    await page.addInitScript(openedWorkspace);
    await page.goto(`/#${route}`);
    const active = page.locator('[data-studio-route]');
    const settings = page.locator('.settings-page');
    await expect(page.getByRole('heading', { name: 'Models & embodiment', exact: true, level: 1 })).toBeVisible();
    await expect(settings.getByRole('link')).toHaveCount(embodimentLinks.length);
    const report = [{ route, frame: '/', state: 'page: Models & embodiment', controls: await controls(settings) }];
    const results = [];
    for (const [name, target] of embodimentLinks) {
      const link = settings.getByRole('link', { name: `Open ${name} →`, exact: true });
      await expect(link).toHaveAttribute('href', `#${target}`);
      await link.click();
      await expect(active).toHaveAttribute('data-studio-route', target);
      await waitForRouteControls(page, target);
      results.push({ label: `Open ${name} →`, expected: target, observed: await active.getAttribute('data-studio-route') });
      await page.goBack();
      await expect(active).toHaveAttribute('data-studio-route', route);
    }
    await info.attach('state-control-inventory', { body: JSON.stringify({ width, report }), contentType: 'application/json' });
    await info.attach('embodiment-link-results', { body: JSON.stringify({ route, width, results }), contentType: 'application/json' });
  });
}

function openedWorkspace() {
  localStorage.setItem('jaeger.office.motion', 'off');
  localStorage.setItem('jaeger.onboarding.dismissed', '1');
}

async function waitForRouteControls(page: Page, id: string) {
  const route = SETTINGS_ALIASES[id] ?? id;
  if (route in productTitles || route in enginePages) {
    await expect(page.locator('.ai-feature iframe'), `${id} renders natively without iframes`).toHaveCount(0);
    const feature = nativeFeature(page);
    await expect(feature, `${id} mounts its feature`).toBeVisible({ timeout: 20000 });
    await expect(page.locator('.ai-feature .ai-loading'), `${id} feature loads`).toHaveCount(0, { timeout: 20000 });
    if (route === 'ai-tools') {
      await expect(feature.getByRole('region', { name: /^Registered tools/ }).locator('summary').first()).toBeVisible();
    }
  } else if (route in SCHEMA_PAGES) {
    await expect(page.locator('.settings-fields'), `${id} loads its settings schema`).toBeVisible();
  } else if (route === 'tools') {
    await expect(page.locator('.tools-list > li').first(), `${id} loads the tool registry`).toBeVisible();
  } else if (route === 'integrations') {
    await expect(page.getByRole('table', { name: 'Integrations', exact: true }).locator('tbody tr').first(),
      `${id} loads the integration catalogue`).toBeVisible();
  } else if (route === 'display-settings') {
    await expect(page.getByRole('spinbutton', { name: 'Width of hardware panel' }),
      'Display settings render the saved hardware configuration').toBeVisible();
  }
}

for (const width of [390, 565, 1440]) {
  test(`inventory rendered controls and exercise the section rail at ${width}px`, async ({ page, baseURL }, info) => {
    test.setTimeout(240_000);
    await page.setViewportSize({ width, height: 900 });
    await page.addInitScript(openedWorkspace);
    const origin = new URL(baseURL!).origin;
    // This discovery pass must never send credentials or requests to a third-party service.
    await page.route(url => /^https?:$/.test(url.protocol) && url.origin !== origin, route => route.abort());
    const errors: { route: string; message: string }[] = [];
    const report: object[] = [];
    let current = 'chat';
    page.on('pageerror', error => errors.push({ route: current, message: error.message }));
    try {
      await page.goto('/#chat', { waitUntil: 'domcontentloaded' });
      await expect(page.getByRole('navigation', { name: 'Sections', exact: true })).toBeVisible();
      const panel = page.getByLabel('Section pages').filter({ visible: true });
      const more = page.getByRole('button', { name: 'More sections', exact: true });
      for (const section of navigation) {
        const toggle = page.getByRole('button', { name: `${section.title} section`, exact: true });
        let expanded: string | null = null;
        if (await toggle.isVisible()) {
          await toggle.click({ timeout: 5000 });
          await expect.soft(toggle, `section rail opens ${section.title}`).toHaveAttribute('aria-expanded', 'true', { timeout: 1500 });
          expanded = await toggle.getAttribute('aria-expanded');
        } else {
          await more.click({ timeout: 5000 });
          const overflow = page.getByRole('dialog', { name: 'All sections and controls' });
          await expect(overflow).toBeVisible({ timeout: 2000 });
          await overflow.getByRole('button', { name: section.title, exact: true }).click({ timeout: 5000 });
          await expect.soft(panel, `compact overflow opens ${section.title}`).toBeVisible({ timeout: 1500 });
          expanded = 'true';
        }
        current = await page.locator('[data-studio-route]').getAttribute('data-studio-route') ?? 'chat';
        report.push({ surface: 'rail', id: current, section: section.id, action: 'click',
          expanded, panelVisible: await panel.isVisible(),
          frames: [{ path: '/', controls: await controls(panel) }] });
      }
      await page.keyboard.press('Escape');
      for (const id of routes) {
        current = id;
        const started = performance.now();
        await page.goto(`/?ui-audit=${encodeURIComponent(id)}#${id}`, { waitUntil: 'domcontentloaded', timeout: 15000 });
        await expect.soft(page.locator('[data-studio-route]'), id).toHaveAttribute('data-studio-route', id, { timeout: 4000 });
        await waitForRouteControls(page, id);
        const overflow = await page.evaluate(() => document.documentElement.scrollWidth > innerWidth + 2);
        expect.soft(overflow, `${id} page overflows at ${width}px`).toBe(false);
        const frames = await Promise.all(page.frames().filter(frame => frame.url().startsWith(origin)).map(async frame => {
          const url = new URL(frame.url());
          const path = frame === page.mainFrame() ? url.pathname : url.pathname + url.search;
          const rendered = await controls(frame);
          expect.soft(rendered.filter(control => !control.label && control.naturallyFocusable).map(control => control.className),
            `${id}: focusable controls in ${path} have names`).toEqual([]);
          return { path, controls: rendered };
        }));
        report.push({ surface: 'route', id, overflow, inventoryMs: Math.round(performance.now() - started), frames });
      }
      expect.soft(errors, 'uncaught browser errors').toEqual([]);
    } finally {
      const path = info.outputPath('control-inventory.json');
      await writeFile(path, JSON.stringify({ width, routes, errors, report }, null, 2));
      await info.attach('control-inventory', { path, contentType: 'application/json' });
    }
  });
}

for (const width of [390, 565, 1440]) test(`exercise search fields and native disclosures on every route at ${width}px`, async ({ page, baseURL }, info) => {
  test.setTimeout(300_000);
  await page.setViewportSize({ width, height: 900 });
  const origin = new URL(baseURL!).origin;
  const report: object[] = [];
  await page.addInitScript(openedWorkspace);
  await page.route(url => /^https?:$/.test(url.protocol) && url.origin !== origin, route => route.abort());
  try {
    for (const id of routes) {
      await page.goto(`/?ui-disclosures=${encodeURIComponent(id)}#${id}`, { waitUntil: 'domcontentloaded', timeout: 15000 });
      await expect(page.locator('[data-studio-route]')).toHaveAttribute('data-studio-route', id);
      await waitForRouteControls(page, id);
      for (const frame of page.frames().filter(frame => frame.url().startsWith(origin))) {
        const searches = await frame.getByRole('searchbox').all();
        for (const search of searches) {
          if (!await search.isVisible() || !await search.isEditable()) continue;
          const label = await search.getAttribute('aria-label') ?? await search.getAttribute('placeholder');
          const original = await search.inputValue();
          const probe = 'UI audit search';
          await search.fill(probe, { timeout: 25000 });
          await expect.soft(search, `${id}: ${label} accepts input`).toHaveValue(probe);
          await search.fill(original, { timeout: 25000 });
          await expect.soft(search, `${id}: ${label} restores its original value`).toHaveValue(original);
          report.push({ route: id, frame: frame.url().slice(origin.length), label, kind: 'search', restored: await search.inputValue() === original });
        }
        const disclosures = frame.locator('details > summary:first-of-type');
        const count = await disclosures.count();
        const openedParents: Locator[] = [];
        for (let index = 0; index < count; index++) {
          const summary = disclosures.nth(index);
          if (!await summary.isVisible()) continue;
          const label = (await summary.innerText()).trim().replace(/\s+/g, ' ');
          const details = summary.locator('..');
          const initial = await details.evaluate(element => (element as HTMLDetailsElement).open);
          const initialControls = initial ? await controls(details, true) : [];
          // Enter activates the disclosure itself even when it contains other controls.
          const action = await summary.press('Enter', { timeout: 1500 }).then(() => null, error => String(error.message));
          const opened = await details.evaluate(element => (element as HTMLDetailsElement).open).catch(() => null);
          const childControls = initial ? initialControls : opened ? await controls(details, true) : [];
          report.push({ route: id, frame: frame.url().slice(origin.length), label, index, kind: 'disclosure', initial, opened, action,
            controls: childControls });
          expect.soft(action, `${id}: ${label} can receive keyboard input`).toBeNull();
          expect.soft(opened, `${id}: ${label} toggles`).toBe(!initial);
          if (opened !== initial) {
            if (initial || await details.locator('details').count() === 0) {
              await summary.press('Enter', { timeout: 1500 });
            } else {
              openedParents.push(summary);
            }
          }
        }
        for (const summary of openedParents.reverse()) await summary.press('Enter', { timeout: 1500 });
      }
    }
  } finally {
    const path = info.outputPath('interaction-inventory.json');
    await writeFile(path, JSON.stringify({ width, report }, null, 2));
    await info.attach('interaction-inventory', { path, contentType: 'application/json' });
  }
});

for (const width of [390, 565, 1440]) {
  test(`all six sections and every sidebar page open at ${width}px`, async ({ page, baseURL }, info) => {
    test.setTimeout(180_000);
    await page.setViewportSize({ width, height: 900 });
    const origin = new URL(baseURL!).origin;
    await page.route(/^https?:\/\//, route => {
      const request = route.request();
      return new URL(request.url()).origin === origin && request.method() === 'GET' ? route.continue() : route.abort();
    });
    await page.addInitScript(() => {
      localStorage.setItem('jaeger.onboarding.dismissed', '1');
      localStorage.setItem('jaeger.office.motion', 'off');
      localStorage.setItem('nx-shell-jaeger-agent-dock', '1');
    });
    await page.goto('/#chat');
    await expect(page.getByRole('navigation', { name: 'Sections', exact: true })).toBeVisible();
    await expect(page.locator('.nx-tray nav .nx-cat')).toHaveCount(6);
    const panel = page.getByLabel('Section pages').filter({ visible: true });
    const more = page.getByRole('button', { name: 'More sections', exact: true });
    const openSection = async (title: string) => {
      const sectionButton = page.getByRole('button', { name: `${title} section`, exact: true });
      if (await sectionButton.isVisible()) {
        if (await sectionButton.getAttribute('aria-expanded') !== 'true') {
          await sectionButton.click();
        }
        await expect(sectionButton).toHaveAttribute('aria-expanded', 'true');
        return sectionButton.getAttribute('aria-expanded');
      }
      await more.click();
      const overflow = page.getByRole('dialog', { name: 'All sections and controls' });
      await expect(overflow).toBeVisible();
      await overflow.getByRole('button', { name: title, exact: true }).click();
      await expect(panel).toBeVisible();
      return 'true';
    };
    const results: { section: string; label: string; kind: 'section' | 'caption' | 'row'; route?: string; expected: string; observed: string | null }[] = [];
    try {
      for (const section of navigation) {
        const opener = { section: section.title, label: `${section.title} section`, kind: 'section' as const, expected: 'true', observed: null as string | null };
        results.push(opener);
        opener.observed = await openSection(section.title);
        for (const group of new Set(section.items.flatMap(item => item.group ? [item.group] : []))) {
          const caption = panel.getByRole('button', { name: group, exact: true });
          for (const expected of ['false', 'true']) {
            const result = { section: section.title, label: group, kind: 'caption' as const, expected, observed: null as string | null };
            results.push(result);
            await caption.click();
            result.observed = await caption.getAttribute('aria-expanded');
            expect(result.observed).toBe(expected);
          }
        }
        for (const item of section.items.filter(item => !item.hidden && !item.disabled && !item.href)) {
          await test.step(`${section.title} → ${item.label}`, async () => {
            const result = { section: section.title, label: item.label, kind: 'row' as const, route: item.id, expected: item.id, observed: null as string | null };
            results.push(result);
            const sectionButton = page.getByRole('button', { name: `${section.title} section`, exact: true });
            const sectionOpen = await sectionButton.isVisible()
              ? await sectionButton.getAttribute('aria-expanded') === 'true'
              : await panel.isVisible();
            if (!sectionOpen) await openSection(section.title);
            const row = panel.getByRole('button', { name: item.label, exact: true });
            await row.click({ timeout: 15000 });
            const active = page.locator('[data-studio-route]');
            result.observed = await active.getAttribute('data-studio-route');
            await expect(active).toHaveAttribute('data-studio-route', item.id, { timeout: 10000 });
            await expect.soft(active.locator('.page-body > :visible').first(), `${item.id} renders its page`).toBeVisible({ timeout: 4000 });
            await expect.soft(page.locator('.nx-app')).toHaveCount(1);
            await expect.soft(active.locator('.studio-error-boundary')).toHaveCount(0);
            result.observed = item.id;
          });
        }
      }
    } finally {
      await info.attach('sidebar-navigation-results', { body: JSON.stringify({ width, results }), contentType: 'application/json' });
    }
  });
}

for (const width of [390, 565, 1440]) {
  test(`inventory controls revealed by chat and Integration UI at ${width}px`, async ({ page, baseURL }, info) => {
    const reports: { route: string; frame: string; state: string; controls: Awaited<ReturnType<typeof controls>> }[] = [];
    const capture = async (route: string, state: string, scope: Locator) => {
      await expect(scope).toBeVisible();
      reports.push({ route, frame: '/', state, controls: await controls(scope) });
    };
    await page.setViewportSize({ width, height: 900 });
    await page.addInitScript(openedWorkspace);
    const origin = new URL(baseURL!).origin;
    // Every interaction here is read-only or a browser preference.
    await page.route(/^https?:\/\//, route => {
      const request = route.request();
      return new URL(request.url()).origin === origin && request.method() === 'GET' ? route.continue() : route.abort();
    });

    try {
      await page.goto('/#chat');
      await expect(page.getByRole('navigation', { name: 'Sections', exact: true })).toBeVisible();
      const more = page.getByRole('button', { name: 'More sections', exact: true });
      for (const menu of ['New chat or view', 'Context', 'Jaeger']) {
        const opener = page.getByRole('button', { name: menu, exact: true });
        const dialog = page.getByRole('dialog', { name: menu, exact: true });
        const directVisible = await opener.isVisible();
        if (directVisible) {
          await opener.click();
        } else {
          await more.click();
          const overflow = page.getByRole('dialog', { name: 'All sections and controls' });
          await expect(overflow).toBeVisible();
          await overflow.getByRole('button', { name: menu, exact: true }).click();
        }
        if (menu === 'New chat or view') {
          await expect(dialog.getByRole('button', { name: 'New focus chat' })).toBeVisible();
        } else {
          await expect(dialog.getByRole('button').first()).toBeVisible();
        }
        await capture('chat', `dialog: ${menu}`, dialog);
        await page.keyboard.press('Escape');
        await expect(dialog).toBeHidden();
        await expect(directVisible ? opener : more).toBeFocused();
      }

      const activity = page.getByRole('region', { name: 'Activity', exact: true });
      await page.getByRole('button', { name: 'Show activity' }).click();
      await capture('chat', 'pane: Activity', activity);
      await page.getByRole('button', { name: 'Hide activity' }).click();
      await expect(activity).toBeHidden();

      const addView = page.getByRole('button', { name: 'New chat or view' });
      const newMenu = page.getByRole('dialog', { name: 'New chat or view' });
      const workspaceToggle = newMenu.getByRole('button', { name: 'Workspace', exact: true });
      const workspace = page.getByRole('region', { name: 'Workspace', exact: true });
      await addView.click();
      await workspaceToggle.click();
      await page.keyboard.press('Escape');
      await capture('chat', 'pane: Workspace', workspace);
      await addView.click();
      await workspaceToggle.click();
      await page.keyboard.press('Escape');
      await expect(workspace).toBeHidden();

      const bottom = page.getByRole('region', { name: 'Bottom tray' });
      await page.getByRole('button', { name: 'Show the bottom tray' }).click();
      await capture('chat', 'pane: Bottom tray', bottom);
      await page.getByRole('button', { name: 'Hide the bottom tray' }).click();
      await expect(bottom).toBeHidden();

      await page.goto('/#integrations');
      const addons = page.getByRole('region', { name: 'Gateway MCP Add-ons' });
      await addons.getByRole('button', { name: /Add custom MCP/ }).click();
      const custom = addons.locator('form');
      const transport = custom.getByLabel('MCP transport');
      for (const value of ['streamable_http', 'stdio', 'sse']) {
        await selectAuditedOption(transport, value);
        await capture('integrations', `form: Custom MCP (${value})`, custom);
      }
      await addons.getByRole('button', { name: 'Close custom form' }).click();
      await expect(custom).toBeHidden();
      await page.getByRole('button', { name: 'Integration view' }).click();
      const viewMenu = page.getByRole('menu').filter({ has: page.getByRole('menuitemradio', { name: 'Card view' }) });
      await capture('integrations', 'menu: Integration view', viewMenu);
      await viewMenu.getByRole('menuitemradio', { name: 'Card view' }).click();
      await expect(viewMenu).toBeHidden();
      await expect(page.getByRole('table', { name: 'Integrations', exact: true })).toBeHidden();
    } finally {
      await info.attach('state-control-inventory', { body: JSON.stringify({ width, report: reports }), contentType: 'application/json' });
    }
  });
}
