import { type CDPSession, type Page } from '@playwright/test';
import { expect, test } from './audit-fixture';

type PointerKind = 'coarse' | 'fine';

type SafeAreaInsets = {
  top: number;
  right: number;
  bottom: number;
  left: number;
};

type FoldConfig = {
  orientation: 'vertical' | 'horizontal';
  segmentMode: 'horizontal' | 'vertical';
  offset: number;
  maskLength: number;
};

type AppleProfile = {
  id: string;
  width: number;
  height: number;
  pointer: PointerKind;
  safeArea?: SafeAreaInsets;
  fold?: FoldConfig;
};

// 14 Apple verification profiles expanded to 17 named viewport/orientation/window-mode configs (SPEC.md Section 2.2.5).
const APPLE_PROFILES: readonly AppleProfile[] = [
  { id: 'iphone-se-portrait', width: 375, height: 667, pointer: 'coarse' },
  { id: 'iphone-se-landscape', width: 667, height: 375, pointer: 'coarse' },
  { id: 'iphone-pro-portrait', width: 402, height: 874, pointer: 'coarse', safeArea: { top: 59, right: 0, bottom: 34, left: 0 } },
  { id: 'iphone-pro-landscape', width: 874, height: 402, pointer: 'coarse', safeArea: { top: 0, right: 59, bottom: 21, left: 59 } },
  { id: 'iphone-promax-portrait', width: 440, height: 956, pointer: 'coarse', safeArea: { top: 59, right: 0, bottom: 34, left: 0 } },
  { id: 'iphone-promax-landscape', width: 956, height: 440, pointer: 'coarse', safeArea: { top: 0, right: 59, bottom: 21, left: 59 } },
  { id: 'iphone-duo-folded', width: 380, height: 840, pointer: 'coarse' },
  {
    id: 'iphone-duo-unfolded-book',
    width: 760,
    height: 840,
    pointer: 'coarse',
    fold: { orientation: 'vertical', segmentMode: 'horizontal', offset: 368, maskLength: 24 },
  },
  {
    id: 'iphone-duo-tabletop',
    width: 840,
    height: 760,
    pointer: 'coarse',
    fold: { orientation: 'horizontal', segmentMode: 'vertical', offset: 368, maskLength: 24 },
  },
  { id: 'ipad-slide-over', width: 320, height: 834, pointer: 'coarse' },
  { id: 'ipad-mini-portrait', width: 744, height: 1133, pointer: 'coarse' },
  { id: 'ipad-mini-landscape', width: 1133, height: 744, pointer: 'coarse' },
  { id: 'ipad-pro-11-split', width: 500, height: 834, pointer: 'coarse' },
  { id: 'ipad-pro-13-stage-manager', width: 920, height: 780, pointer: 'coarse' },
  { id: 'ipad-pro-13-landscape', width: 1376, height: 1032, pointer: 'coarse' },
  { id: 'macbook-14', width: 1512, height: 982, pointer: 'fine' },
  { id: 'studio-display-5k', width: 2560, height: 1440, pointer: 'fine' },
];

async function applyAppleProfile(page: Page, cdp: CDPSession, profile: AppleProfile) {
  const isCoarse = profile.pointer === 'coarse';
  await page.setViewportSize({ width: profile.width, height: profile.height });
  await cdp.send('Emulation.setDeviceMetricsOverride', {
    width: profile.width,
    height: profile.height,
    deviceScaleFactor: isCoarse ? 2 : 1,
    mobile: isCoarse,
    ...(profile.fold
      ? {
          displayFeature: {
            orientation: profile.fold.orientation,
            offset: profile.fold.offset,
            maskLength: profile.fold.maskLength,
          },
        }
      : {}),
  });
  await cdp.send('Emulation.setTouchEmulationEnabled', {
    enabled: isCoarse,
    ...(isCoarse ? { maxTouchPoints: 5 } : {}),
  });

  await page.evaluate(p => {
    const root = document.documentElement;
    const safe = p.safeArea ?? { top: 0, right: 0, bottom: 0, left: 0 };
    root.style.setProperty('--jg-safe-top', `${safe.top}px`);
    root.style.setProperty('--jg-safe-right', `${safe.right}px`);
    root.style.setProperty('--jg-safe-bottom', `${safe.bottom}px`);
    root.style.setProperty('--jg-safe-left', `${safe.left}px`);

    if (p.fold) {
      root.setAttribute('data-viewport-segments', p.fold.segmentMode);
      root.style.setProperty('--jg-hinge-gap', `${p.fold.maskLength}px`);
      if (p.fold.segmentMode === 'horizontal') {
        const seg1Left = p.fold.offset + p.fold.maskLength;
        root.style.setProperty('--jg-seg0-width', `${p.fold.offset}px`);
        root.style.setProperty('--jg-seg1-left', `${seg1Left}px`);
        root.style.setProperty('--jg-seg1-width', `${p.width - seg1Left}px`);
      } else {
        const seg1Top = p.fold.offset + p.fold.maskLength;
        root.style.setProperty('--jg-seg0-height', `${p.fold.offset}px`);
        root.style.setProperty('--jg-seg1-top', `${seg1Top}px`);
        root.style.setProperty('--jg-seg1-height', `${p.height - seg1Top}px`);
      }
    } else {
      root.removeAttribute('data-viewport-segments');
      for (const prop of ['--jg-hinge-gap', '--jg-seg0-width', '--jg-seg1-left', '--jg-seg1-width', '--jg-seg0-height', '--jg-seg1-top', '--jg-seg1-height']) {
        root.style.removeProperty(prop);
      }
    }
  }, profile);
}

function countOccurrences(haystack: string, needle: string): number {
  if (!needle) return 0;
  let count = 0;
  let idx = 0;
  while ((idx = haystack.indexOf(needle, idx)) !== -1) {
    count++;
    idx += needle.length;
  }
  return count;
}

test.beforeEach(async ({ page }) => {
  await expect.poll(async () => {
    const res = await page.request.get('/api/state').catch(() => null);
    if (!res || !res.ok()) return '';
    const json = await res.json().catch(() => ({}));
    return json.status || '';
  }, { timeout: 15000 }).toBe('ready');
  await page.request.post('/api/settings/patch', {
    data: { changes: { app: { theme: 'dark' } } },
    headers: { 'X-Jaeger-Request': '1' },
  }).catch(() => undefined);
});

test.afterEach(async ({ page }) => {
  await page.request.post('/api/stop', { data: {}, headers: { 'X-Jaeger-Request': '1' } }).catch(() => undefined);
});

for (const profile of APPLE_PROFILES) {
  test(`Apple profile [${profile.id}] (${profile.width}x${profile.height}, ${profile.pointer}) passes adaptive layout, safe-area, hinge, coarse targets, dark boot, reduced-transparency/motion, and 200% font scale`, async ({ page }) => {
    const consoleErrors: string[] = [];
    const pageErrors: string[] = [];
    page.on('console', msg => {
      if (msg.type() === 'error') consoleErrors.push(msg.text());
    });
    page.on('pageerror', err => pageErrors.push(err.message));

    await page.emulateMedia({ colorScheme: 'dark', reducedMotion: 'no-preference' });
    await page.addInitScript(() => {
      localStorage.setItem('jaeger.onboarding.dismissed', '1');
      localStorage.setItem('jaeger.theme', 'dark');
    });

    const cdp = await page.context().newCDPSession(page);
    await applyAppleProfile(page, cdp, profile);
    await page.goto('/#chat');
    await applyAppleProfile(page, cdp, profile);

    const current = page.locator('[data-chat-session]');
    await expect(current).toBeVisible({ timeout: 30000 });
    await expect(current.getByRole('combobox', { name: 'Message the agent' })).toBeEditable({ timeout: 20000 });
    await page.waitForTimeout(120);

    // 1. Horizontal overflow + dark-mode light-flash check + safe-area / hinge / coarse touch targets.
    const audit = await page.evaluate(p => {
      const vw = window.innerWidth;
      const vh = window.innerHeight;
      const overflow = document.documentElement.scrollWidth > vw + 2;
      const lightBgHits: string[] = [];
      for (const el of [document.documentElement, document.body, document.querySelector('.nx-app')]) {
        if (!el) continue;
        const bg = getComputedStyle(el).backgroundColor;
        const m = bg.match(/rgba?\((\d+),\s*(\d+),\s*(\d+)(?:,\s*([\d.]+))?/);
        if (m && (m[4] === undefined || Number(m[4]) > 0.1) && Number(m[1]) > 200 && Number(m[2]) > 200 && Number(m[3]) > 200) {
          lightBgHits.push(`${el.tagName}:${bg}`);
        }
      }

      const safe = p.safeArea ?? { top: 0, right: 0, bottom: 0, left: 0 };
      const fold = p.fold;
      const hingeStart = fold ? fold.offset : 0;
      const hingeEnd = fold ? fold.offset + fold.maskLength : 0;

      const selector = 'button, a[href], input:not([type=hidden]), textarea, select, [role=tab], [role=button]';
      const clippedControls: string[] = [];
      const safeAreaCollisions: string[] = [];
      const hingeCollisions: string[] = [];
      const smallCoarseTargets: string[] = [];

      for (const raw of Array.from(document.querySelectorAll(selector))) {
        const el = raw as HTMLElement;
        if (el.closest('.sr-only, [aria-hidden=true], [inert]')) continue;
        const style = getComputedStyle(el);
        if (style.display === 'none' || style.visibility === 'hidden' || style.opacity === '0') continue;
        const rect = el.getBoundingClientRect();
        if (rect.width <= 0 || rect.height <= 0) continue;

        const label = (el.getAttribute('aria-label') || el.textContent || el.tagName).trim().replace(/\s+/g, ' ').slice(0, 60);

        if (rect.left < -1 || rect.right > vw + 1 || rect.top < -1 || rect.bottom > vh + 1) {
          clippedControls.push(`${label} (${Math.round(rect.left)},${Math.round(rect.top)},${Math.round(rect.right)},${Math.round(rect.bottom)})`);
        }

        if (safe.top > 0 && rect.top < safe.top - 1) safeAreaCollisions.push(`top:${label}@${Math.round(rect.top)}<${safe.top}`);
        if (safe.bottom > 0 && rect.bottom > vh - safe.bottom + 1) safeAreaCollisions.push(`bottom:${label}@${Math.round(rect.bottom)}>${vh - safe.bottom}`);
        if (safe.left > 0 && rect.left < safe.left - 1) safeAreaCollisions.push(`left:${label}@${Math.round(rect.left)}<${safe.left}`);
        if (safe.right > 0 && rect.right > vw - safe.right + 1) safeAreaCollisions.push(`right:${label}@${Math.round(rect.right)}>${vw - safe.right}`);

        if (fold) {
          const crossesHinge =
            fold.segmentMode === 'horizontal'
              ? rect.right > hingeStart + 1 && rect.left < hingeEnd - 1
              : rect.bottom > hingeStart + 1 && rect.top < hingeEnd - 1;
          if (crossesHinge) {
            hingeCollisions.push(`${label} (${Math.round(rect.left)}..${Math.round(rect.right)} x ${Math.round(rect.top)}..${Math.round(rect.bottom)})`);
          }
        }

        if (p.pointer === 'coarse' && (rect.width < 43.5 || rect.height < 43.5)) {
          smallCoarseTargets.push(`${label} (${Math.round(rect.width)}x${Math.round(rect.height)})`);
        }
      }

      if (fold) {
        for (const raw of Array.from(document.querySelectorAll('.messages .exchange, .messages p, .messages pre, .composer'))) {
          const el = raw as HTMLElement;
          const rect = el.getBoundingClientRect();
          if (rect.width <= 0 || rect.height <= 0) continue;
          const crossesHinge =
            fold.segmentMode === 'horizontal'
              ? rect.right > hingeStart + 1 && rect.left < hingeEnd - 1
              : rect.bottom > hingeStart + 1 && rect.top < hingeEnd - 1;
          if (crossesHinge) {
            hingeCollisions.push(`content:${el.className || el.tagName}`);
          }
        }
      }

      return { overflow, lightBgHits, clippedControls, safeAreaCollisions, hingeCollisions, smallCoarseTargets };
    }, profile);

    expect(audit.overflow, `[${profile.id}] horizontal overflow`).toBe(false);
    expect(audit.lightBgHits, `[${profile.id}] dark-mode light flash`).toEqual([]);
    expect(audit.clippedControls, `[${profile.id}] clipped controls`).toEqual([]);
    expect(audit.safeAreaCollisions, `[${profile.id}] safe-area collisions`).toEqual([]);
    expect(audit.hingeCollisions, `[${profile.id}] foldable hinge collisions`).toEqual([]);
    if (profile.pointer === 'coarse') {
      expect(audit.smallCoarseTargets, `[${profile.id}] coarse touch targets < 44x44`).toEqual([]);
    }

    // 2. Reduced-transparency & reduced-motion accessibility overrides.
    await page.emulateMedia({ colorScheme: 'dark', reducedMotion: 'reduce' });
    await cdp.send('Emulation.setEmulatedMedia', {
      features: [{ name: 'prefers-reduced-transparency', value: 'reduce' }],
    });
    await page.waitForTimeout(40);
    const a11yMedia = await page.evaluate(() => {
      const glassEls = Array.from(document.querySelectorAll('.jg-glass-chrome, .nx-fly, .nx-pop, .avatar-float'));
      const translucentGlass = glassEls
        .map(el => {
          const cs = getComputedStyle(el);
          const bf = (cs.backdropFilter || cs.getPropertyValue('-webkit-backdrop-filter') || 'none').trim();
          return bf !== 'none' ? `${el.className}:${bf}` : null;
        })
        .filter((x): x is string => Boolean(x));
      const motionNonZero = Array.from(document.querySelectorAll('.nx-cat, .nx-row, .composer-send'))
        .map(el => getComputedStyle(el).transitionDuration)
        .filter(d => d && d !== '0s' && d !== '0.01ms' && parseFloat(d) > 0.02);
      return { translucentGlass, motionNonZeroCount: motionNonZero.length };
    });
    expect(a11yMedia.translucentGlass, `[${profile.id}] backdrop-filter active under prefers-reduced-transparency: reduce`).toEqual([]);
    expect(a11yMedia.motionNonZeroCount, `[${profile.id}] non-zero transitions under prefers-reduced-motion: reduce`).toBe(0);

    // 3. 200% Dynamic Type root font scaling (zero horizontal overflow & zero overlapping/clipped header/composer buttons).
    await page.evaluate(() => {
      document.documentElement.style.fontSize = '200%';
    });
    await page.waitForTimeout(40);
    const fontScaleAudit = await page.evaluate(() => {
      const overflow200 = document.documentElement.scrollWidth > window.innerWidth + 2;
      const clippedText = Array.from(document.querySelectorAll('.composer button, .nx-header button, .chat-tab > [role=tab]'))
        .filter(el => {
          const he = el as HTMLElement;
          return he.offsetWidth > 0 && he.offsetHeight > 0 && he.scrollHeight > he.clientHeight + 4;
        })
        .map(el => (el.textContent || el.getAttribute('aria-label') || el.tagName).trim().slice(0, 40));
      return { overflow200, clippedText };
    });
    expect(fontScaleAudit.overflow200, `[${profile.id}] 200% font-scale horizontal overflow`).toBe(false);
    expect(fontScaleAudit.clippedText, `[${profile.id}] 200% font-scale clipped controls`).toEqual([]);

    expect(consoleErrors, `[${profile.id}] console errors`).toEqual([]);
    expect(pageErrors, `[${profile.id}] page errors`).toEqual([]);
  });
}

test('live multi-token streaming across viewport resize, rotation, and fold/unfold preserves draft, scroll anchor, tokens, and CLS < 0.05', async ({ page }) => {
  const consoleErrors: string[] = [];
  const pageErrors: string[] = [];
  page.on('console', msg => {
    if (msg.type() === 'error') consoleErrors.push(msg.text());
  });
  page.on('pageerror', err => pageErrors.push(err.message));

  await page.emulateMedia({ colorScheme: 'dark' });
  await page.addInitScript(() => {
    localStorage.setItem('jaeger.onboarding.dismissed', '1');
    localStorage.setItem('jaeger.theme', 'dark');
  });

  const cdp = await page.context().newCDPSession(page);
  const folded = APPLE_PROFILES.find(p => p.id === 'iphone-duo-folded')!;
  const book = APPLE_PROFILES.find(p => p.id === 'iphone-duo-unfolded-book')!;
  const tabletop = APPLE_PROFILES.find(p => p.id === 'iphone-duo-tabletop')!;
  const mac = APPLE_PROFILES.find(p => p.id === 'macbook-14')!;

  await applyAppleProfile(page, cdp, folded);
  await page.goto('/#chat');
  await applyAppleProfile(page, cdp, folded);

  const current = page.locator('[data-chat-session]');
  const editor = current.getByRole('combobox', { name: 'Message the agent' });
  await expect(editor).toBeEditable({ timeout: 30000 });

  // Open two tabs: leave an unsent draft in Tab B, stream in Tab A.
  await page.locator('.chat-tabs').getByRole('button', { name: 'New chat tab', exact: true }).click();
  await expect(current).not.toHaveAttribute('data-chat-session', 'gateway-sess_jaeger_chat');
  await expect(page.getByRole('status').filter({ hasText: 'Ready' })).toBeVisible({ timeout: 20000 });
  await page.waitForTimeout(200);
  const tabASession = (await current.getAttribute('data-chat-session'))!;
  await editor.fill('UI audit: quick history turn matrix-prep');
  await expect(editor).toHaveValue('UI audit: quick history turn matrix-prep');
  await current.getByRole('button', { name: 'Send message', exact: true }).click();
  await expect(page.locator('.messages .exchange .msg.assistant', { hasText: 'Paragraph 1 for UI audit: quick history turn matrix-prep' })).toBeVisible({ timeout: 20000 });
  await expect(page.getByRole('status').filter({ hasText: 'Ready' })).toBeVisible({ timeout: 20000 });

  await page.locator('.chat-tabs').getByRole('button', { name: 'New chat tab', exact: true }).click();
  await expect(current).not.toHaveAttribute('data-chat-session', tabASession);
  await expect(page.getByRole('status').filter({ hasText: 'Ready' })).toBeVisible({ timeout: 20000 });
  await page.waitForTimeout(200);
  const tabBSession = (await current.getAttribute('data-chat-session'))!;
  const tabBLabel = (await page.locator('.chat-tabs').getByRole('tab', { selected: true }).getAttribute('aria-label')) || 'New chat';
  const tabBDraft = 'Draft preserved across fold/unfold/rotation';
  await editor.fill(tabBDraft);

  // Switch back to Tab A and start slow stream while tracking CLS.
  await page.locator('.chat-tabs').getByRole('tab', { name: /matrix-prep/ }).first().click();
  await expect(current).toHaveAttribute('data-chat-session', tabASession);

  await page.evaluate(() => {
    let cls = 0;
    const obs = new PerformanceObserver(list => {
      for (const entry of list.getEntries() as Array<PerformanceEntry & { value?: number; hadRecentInput?: boolean }>) {
        if (!entry.hadRecentInput) cls += entry.value || 0;
      }
      Reflect.set(window, '__matrixCls', cls);
    });
    obs.observe({ type: 'layout-shift', buffered: true });
    Reflect.set(window, '__matrixCls', 0);
  });

  await editor.fill('UI audit: slow stream [delay_ms=65] [chunks=50] [tag=matrix]');
  await expect(editor).toHaveValue('UI audit: slow stream [delay_ms=65] [chunks=50] [tag=matrix]');
  await current.getByRole('button', { name: 'Send message', exact: true }).click();
  await expect(page.locator('.messages .exchange .msg.assistant', { hasText: 'Slow Stream Verification (matrix)' })).toBeVisible({ timeout: 20000 });

  // Unfold -> Rotate -> Resize mid-stream.
  for (const nextProfile of [book, tabletop, mac]) {
    await applyAppleProfile(page, cdp, nextProfile);
    await page.waitForTimeout(220);
    const ovf = await page.evaluate(() => document.documentElement.scrollWidth > window.innerWidth + 2);
    expect(ovf, `horizontal overflow during mid-stream transition to ${nextProfile.id}`).toBe(false);
  }

  const completed = page.locator('.messages .exchange .msg.assistant', { hasText: 'SLOW_STREAM_END_MARKER (matrix)' });
  await expect(completed).toBeVisible({ timeout: 30000 });
  await expect(page.getByRole('status').filter({ hasText: 'Ready' })).toBeVisible({ timeout: 20000 });

  const fullText = (await completed.innerText()) || '';
  expect(countOccurrences(fullText, 'Slow Stream Verification (matrix)')).toBe(1);
  expect(countOccurrences(fullText, 'SLOW_STREAM_END_MARKER (matrix)')).toBe(1);
  expect(fullText).toContain('Slow stream section 8 (matrix)');
  expect(fullText).toContain("return 'matrix'");

  // Verify scroll stayed pinned at bottom on completion.
  const atBottom = await page.locator('.messages').evaluate(el => (el.scrollHeight - el.clientHeight) - el.scrollTop <= 8);
  expect(atBottom).toBe(true);

  // Verify Tab B's draft survived fold/unfold/rotation + streaming.
  await page.locator('.chat-tabs').getByRole('tab', { name: tabBLabel, exact: true }).last().click();
  await expect(current).toHaveAttribute('data-chat-session', tabBSession);
  await expect(editor).toHaveValue(tabBDraft);

  const cls = await page.evaluate(() => Number(Reflect.get(window, '__matrixCls') ?? 0));
  expect(cls).toBeLessThan(0.05);
  expect(consoleErrors).toEqual([]);
  expect(pageErrors).toEqual([]);
});
