import { expect, nativeFeature, test } from './audit-fixture';

test('responsive sweep across [390, 768, 900, 1024, 1440] keeps activity visible at 900px, zero overflow, aligned messages/composer, and CLS < 0.05', async ({ page }) => {
  await page.addInitScript(() => {
    localStorage.setItem('jaeger.onboarding.dismissed', '1');
    localStorage.setItem('agent-activity-visible', '1');
  });
  const consoleErrors: string[] = [];
  const pageErrors: string[] = [];
  page.on('console', msg => {
    if (msg.type() === 'error') consoleErrors.push(msg.text());
  });
  page.on('pageerror', err => pageErrors.push(err.message));

  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto('/#chat');

  const current = page.locator('[data-chat-session]');
  const editor = current.getByRole('combobox', { name: 'Message the agent' });
  await expect(editor).toBeEditable({ timeout: 30000 });

  // Measure CLS during a 50-token stream.
  await page.evaluate(() => {
    let cls = 0;
    const observer = new PerformanceObserver(list => {
      for (const entry of list.getEntries() as Array<PerformanceEntry & { value?: number; hadRecentInput?: boolean }>) {
        if (!entry.hadRecentInput) cls += entry.value || 0;
      }
      Reflect.set(window, '__jaegerCls', cls);
    });
    observer.observe({ type: 'layout-shift', buffered: true });
    Reflect.set(window, '__jaegerCls', 0);
  });

  await editor.fill('UI audit: stream 50 tokens');
  await editor.press('Enter');
  await expect(page.locator('.messages .exchange .msg.assistant', { hasText: 'STREAM_50_END_MARKER' })).toBeVisible({ timeout: 30000 });
  await expect(page.getByRole('status').filter({ hasText: 'Ready' })).toBeVisible({ timeout: 20000 });

  const cls = await page.evaluate(() => Number(Reflect.get(window, '__jaegerCls') ?? 0));
  expect(cls).toBeLessThan(0.05);

  for (const width of [390, 768, 900, 1024, 1440]) {
    await page.setViewportSize({ width, height: 900 });
    await page.waitForTimeout(120);

    const overflow = await page.evaluate(() => document.documentElement.scrollWidth > window.innerWidth + 2);
    expect(overflow, `horizontal overflow at ${width}px`).toBe(false);

    if (width >= 900) {
      const activity = page.locator('.activity');
      await expect(activity, `.activity should be visible at ${width}px`).toBeVisible();
      const actBox = await activity.boundingBox();
      expect(actBox, `.activity boundingBox missing at ${width}px`).not.toBeNull();
      expect(actBox!.width, `.activity width collapsed at ${width}px`).toBeGreaterThan(100);
      expect(actBox!.height, `.activity height collapsed at ${width}px`).toBeGreaterThan(100);
    }

    if (width >= 768) {
      const alignment = await page.evaluate(() => {
        const composer = document.querySelector('.composer');
        const exchange = document.querySelector('.messages .exchange');
        if (!composer || !exchange) return null;
        const cRect = composer.getBoundingClientRect();
        const eRect = exchange.getBoundingClientRect();
        return {
          leftDelta: Math.abs(cRect.left - eRect.left),
          rightDelta: Math.abs(cRect.right - eRect.right),
          composerWidth: cRect.width,
          exchangeWidth: eRect.width,
        };
      });
      expect(alignment).not.toBeNull();
      expect(alignment!.leftDelta, `.messages/.exchange left misaligned with .composer at ${width}px`).toBeLessThanOrEqual(28);
      expect(alignment!.rightDelta, `.messages/.exchange right misaligned with .composer at ${width}px`).toBeLessThanOrEqual(28);
    }
  }

  expect(consoleErrors).toEqual([]);
  expect(pageErrors).toEqual([]);
});

test('dark-mode tab switching has zero #f6f6f6 light background flash', async ({ page }) => {
  await page.emulateMedia({ colorScheme: 'dark' });
  await page.addInitScript(() => {
    localStorage.setItem('jaeger.onboarding.dismissed', '1');
    localStorage.setItem('jaeger.theme', 'dark');
    const flashes: Array<{ href: string; bg: string; tag: string }> = [];
    const checkEls = (tag: string) => {
      for (const el of [
        document.documentElement,
        document.body,
        document.querySelector('.jg-ushell'),
        document.querySelector('main'),
      ]) {
        if (!el) continue;
        const bg = getComputedStyle(el).backgroundColor;
        const m = bg.match(/rgba?\((\d+),\s*(\d+),\s*(\d+)(?:,\s*([\d.]+))?/);
        if (m) {
          const alpha = m[4] === undefined ? 1 : Number(m[4]);
          const r = Number(m[1]);
          const g = Number(m[2]);
          const b = Number(m[3]);
          if (alpha > 0.1 && r > 200 && g > 200 && b > 200) {
            flashes.push({ href: location.href, bg, tag });
          }
        }
      }
    };
    checkEls('init');
    document.addEventListener('DOMContentLoaded', () => checkEls('domcontentloaded'));
    if (document.documentElement) {
      const obs = new MutationObserver(() => checkEls('mutation'));
      obs.observe(document.documentElement, { childList: true, subtree: true, attributes: true });
    }
    let frames = 0;
    const step = () => {
      checkEls(`raf-${frames}`);
      if (++frames < 20) requestAnimationFrame(step);
    };
    requestAnimationFrame(step);
    Reflect.set(window, '__jaegerLightFlashes', flashes);
  });

  // Ensure server settings specify dark mode before navigation.
  await page.request.post('/api/settings/patch', {
    data: { changes: { app: { theme: 'dark' } } },
    headers: { 'X-Jaeger-Request': '1' },
  }).catch(() => undefined);

  await page.setViewportSize({ width: 1280, height: 860 });
  await page.goto('/#chat');
  await expect(page.locator('[data-chat-session]')).toBeVisible({ timeout: 30000 });

  for (const route of ['ai-office', 'ai-assignments', 'ai-logs', 'ai-settings', 'chat']) {
    await page.goto(`/#${route}`);
    if (route !== 'chat') {
      await expect(page.locator('.ai-feature iframe')).toHaveCount(0);
      const feature = nativeFeature(page);
      await expect(feature.locator('.lo-shell, .work-view, .jg-ushell, .jg-ushell__main, main').first()).toBeVisible({ timeout: 20000 });
    } else {
      await expect(page.locator('[data-chat-session]')).toBeVisible({ timeout: 20000 });
    }
    const frameFlashes = await Promise.all(
      page.frames().map(async frame => {
        try {
          return await frame.evaluate(() => {
            const existing = (Reflect.get(window, '__jaegerLightFlashes') as Array<{ href: string; bg: string; tag: string }>) || [];
            const extra: Array<{ href: string; bg: string; tag: string }> = [];
            for (const el of [document.documentElement, document.body, document.querySelector('.jg-ushell')]) {
              if (!el) continue;
              const bg = getComputedStyle(el).backgroundColor;
              const m = bg.match(/rgba?\((\d+),\s*(\d+),\s*(\d+)(?:,\s*([\d.]+))?/);
              if (m && (m[4] === undefined || Number(m[4]) > 0.1) && Number(m[1]) > 200 && Number(m[2]) > 200 && Number(m[3]) > 200) {
                extra.push({ href: location.href, bg, tag: 'settled' });
              }
            }
            return [...existing, ...extra];
          });
        } catch {
          return [];
        }
      }),
    );
    expect(frameFlashes.flat(), `Light background flash observed on #${route}`).toEqual([]);
  }
});
