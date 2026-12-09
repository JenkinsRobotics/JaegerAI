import { expect, inventoryControls, nativeFeature, test } from './audit-fixture';

for (const width of [390, 565, 1440]) {
  test(`Personal Feed filters, sources, article actions and Research Briefs work at ${width}px`, async ({ page }, info) => {
    await page.setViewportSize({ width, height: 900 });
    await page.addInitScript(() => localStorage.setItem('jaeger.onboarding.dismissed', '1'));
    const source = { source_id: 'fixture', title: 'Fixture channel', url: 'https://source.example.test/', feed_url: 'https://source.example.test/feed', kind: 'youtube', filter_shorts: true };
    const unread = { item_id: 'unread', source_id: source.source_id, title: 'Fixture unread video', url: 'https://www.youtube.com/watch?v=abcdefghijk', kind: 'youtube', source_title: source.title, seen: false, saved: false };
    const saved = { item_id: 'saved', source_id: source.source_id, title: 'Fixture saved article', url: 'https://source.example.test/article', kind: 'rss', source_title: source.title, seen: true, saved: true };
    let sources = [source];
    let items = [unread, saved];
    let holdUnread = false;
    let releaseUnread!: () => void;
    const delayedUnread = new Promise<void>(resolve => { releaseUnread = resolve; });
    let holdFollow = false;
    let releaseFollow!: () => void;
    const delayedFollow = new Promise<void>(resolve => { releaseFollow = resolve; });
    let refreshes = 0;
    const writes: { path: string; data: unknown }[] = [];
    await page.route('https://www.youtube-nocookie.com/**', request => request.fulfill({ body: '<p>Fixture video preview</p>', contentType: 'text/html' }));
    await page.route('https://source.example.test/**', request => request.fulfill({ body: '<p>Fixture source preview</p>', contentType: 'text/html' }));
    await page.route('https://another.example.test/**', request => request.fulfill({ body: '<p>New fixture source preview</p>', contentType: 'text/html' }));
    await page.route('**/v1/feed?*', async request => {
      const view = new URL(request.request().url()).searchParams.get('view');
      if (view === 'unread' && holdUnread) await delayedUnread;
      return request.fulfill({ json: {
        ok: true, sources, items: items.filter(item => view === 'unread' ? !item.seen : view === 'saved' ? item.saved : true),
        unread_count: items.filter(item => !item.seen).length, saved_count: items.filter(item => item.saved).length,
      } });
    });
    await page.route('**/v1/feed/**', async request => {
      const path = new URL(request.request().url()).pathname;
      const data = request.request().postData() ? request.request().postDataJSON() : null;
      writes.push({ path, data });
      if (path.endsWith('/refresh')) {
        refreshes++;
        return request.fulfill({ json: refreshes === 1 ? { ok: false, error: 'Fixture refresh failed' } : { ok: true, refreshed: 1, added: 0, results: [{ ok: true }] } });
      }
      if (path.endsWith('/caught-up')) items.forEach(item => { item.seen = true; });
      if (path.endsWith('/sources')) {
        if (holdFollow) await delayedFollow;
        const followed = { ...source, source_id: 'new-fixture', title: 'New fixture source', url: data.url, filter_shorts: data.filter_shorts };
        sources.push(followed);
        return request.fulfill({ json: { ok: true, source: followed, added: 0 } });
      }
      if (path.includes('/sources/') && request.request().method() === 'DELETE') {
        const id = path.split('/').at(-1);
        sources = sources.filter(source => source.source_id !== id);
        items = items.filter(item => item.source_id !== id);
      }
      if (path.endsWith('/promote')) return request.fulfill({ json: { ok: true, episode: { id: 'fixture-idea' } } });
      if (path.includes('/items/') && data) Object.assign(items.find(item => path.endsWith('/' + item.item_id))!, data);
      return request.fulfill({ json: { ok: true } });
    });
    await page.route('**/v1/youtube/research/plan', request => request.fulfill({ json: { plan: {
      phases: [{ phase: 1, name: 'Fixture phase', steps: ['Fixture step'], heavy_model: null, estimated_ram_gb: 0 }],
    } } }));

    try {
      await page.goto('/#ai-feed');
      await expect(page.locator('.ai-feature iframe')).toHaveCount(0);
      const frame = nativeFeature(page);
      const feed = frame.locator('.jg-content').filter({ has: page.getByRole('heading', { name: 'Feed & Research', exact: true }) }).last();
      const button = (name: string | RegExp) => feed.getByRole('button', { name, exact: typeof name === 'string' });
      const article = (name: string) => feed.locator('.jg-list-row').filter({ has: page.getByText(name, { exact: true }) });
      await expect(article(unread.title)).toBeVisible();
      const framePath = await feed.evaluate(() => location.pathname + location.search);
      const report = [{ route: 'ai-feed', frame: framePath, state: 'page: Populated Personal Feed', controls: await inventoryControls(feed) }];
      await button('Research Briefs').click();
      await expect(feed.getByRole('textbox', { name: 'YouTube video or playlist URL' })).toBeVisible();
      await button('Personal Feed (1)').click();
      await expect(article(unread.title)).toBeVisible();
      await button(/^Saved \(/).click();
      await expect(article(saved.title)).toBeVisible();
      holdUnread = true;
      const [request] = await Promise.all([
        page.waitForRequest(request => request.url().includes('/v1/feed?view=unread')),
        button(/^Unread \(/).click(),
      ]);
      await button(/^Saved \(/).click();
      await expect(article(saved.title)).toBeVisible();
      releaseUnread();
      await (await request.response())?.finished();
      await feed.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))));
      await expect.soft(article(unread.title)).toBeHidden({ timeout: 1800 });
      await expect.soft(article(saved.title)).toBeVisible({ timeout: 1800 });
      await button('Refresh Feed').click();
      await expect.soft(feed.getByText('Fixture refresh failed', { exact: true })).toBeVisible({ timeout: 3000 });
      await button('Refresh Feed').click();
      await expect(feed.getByText(/Checked 1 sources/)).toBeVisible();
      await button('All').click();
      await expect(article(unread.title)).toBeVisible();
      await article(unread.title).getByRole('button', { name: 'Save', exact: true }).click();
      await expect(article(unread.title).getByRole('button', { name: 'Saved', exact: true })).toBeVisible();
      await article(unread.title).getByRole('button', { name: 'Saved', exact: true }).click();
      await expect(article(unread.title).getByRole('button', { name: 'Save', exact: true })).toBeVisible();
      await article(unread.title).getByRole('button', { name: 'Play in Sidebar', exact: true }).click();
      const browser = page.getByRole('complementary', { name: 'Agent browser' });
      await expect(browser.frameLocator('iframe').getByText('Fixture video preview')).toBeVisible();
      await browser.getByRole('button', { name: 'Close agent browser' }).click();
      await expect(browser).toBeHidden();
      await expect(article(unread.title).getByRole('button', { name: 'Mark Unread', exact: true })).toBeVisible();
      await article(unread.title).getByRole('button', { name: 'Mark Unread', exact: true }).click();
      await article(unread.title).getByRole('button', { name: 'Done', exact: true }).click();
      await article(saved.title).getByRole('button', { name: 'Mark Unread', exact: true }).click();
      await button('Mark Caught Up').click();
      await expect(feed.getByText(/All caught up/)).toBeVisible();
      await article(saved.title).getByRole('button', { name: 'To Creator Idea', exact: true }).click();
      await expect(feed.getByText(/to Creator Pipeline/)).toBeVisible();

      await button(/^Sources \(/).click();
      const input = feed.getByPlaceholder(/^e\.g\. @mkbhd/);
      await input.fill('https://another.example.test/feed');
      await feed.getByRole('checkbox', { name: 'Hide Shorts' }).uncheck();
      report.push({ route: 'ai-feed', frame: framePath, state: 'page: Feed source ready to follow', controls: await inventoryControls(feed) });
      holdFollow = true;
      const followed = page.waitForRequest(request => request.method() === 'POST' && request.url().endsWith('/v1/feed/sources'));
      await button('Follow').click();
      expect((await followed).postDataJSON()).toEqual({ url: 'https://another.example.test/feed', filter_shorts: false, fetch_now: true });
      await input.fill('https://unsent.example.test/feed');
      releaseFollow();
      await expect(article('New fixture source')).toBeVisible();
      await expect(input).toHaveValue('https://unsent.example.test/feed');
      report.push({ route: 'ai-feed', frame: framePath, state: 'page: Followed Sources', controls: await inventoryControls(feed) });
      await article(source.title).getByRole('button', { name: `Open ${source.title}`, exact: true }).click();
      await expect(browser.frameLocator('iframe').getByText('Fixture source preview')).toBeVisible();
      await browser.getByRole('button', { name: 'Close agent browser' }).click();
      await article('New fixture source').getByRole('button', { name: 'Open New fixture source', exact: true }).click();
      await expect(browser.frameLocator('iframe').getByText('New fixture source preview')).toBeVisible();
      await browser.getByRole('button', { name: 'Close agent browser' }).click();
      await article('New fixture source').getByRole('button', { name: 'Unfollow New fixture source', exact: true }).click();
      await expect(article('New fixture source')).toBeHidden();
      await article(source.title).getByRole('button', { name: `Unfollow ${source.title}`, exact: true }).click();
      await expect(feed.getByText('No sources followed yet')).toBeVisible();
      await button('Personal Feed').click();
      await expect(feed.getByText('Build your calm personal feed')).toBeVisible();
      report.push({ route: 'ai-feed', frame: framePath, state: 'page: Empty Personal Feed', controls: await inventoryControls(feed) });
      await button('Sources (0)').click();
      await expect(feed.getByText('No sources followed yet')).toBeVisible();
      await button('Personal Feed').click();
      for (const name of ['Unread (0)', 'Saved (0)', 'All']) {
        await button(name).click();
        await expect(button(name)).toHaveAttribute('aria-pressed', 'true');
      }
      await button('Research Briefs').click();
      const research = feed.getByRole('textbox', { name: 'YouTube video or playlist URL' });
      await research.fill('https://www.youtube.com/watch?v=abcdefghijk');
      report.push({ route: 'ai-feed', frame: framePath, state: 'page: Research Briefs', controls: await inventoryControls(feed) });
      await button('Build Research Plan').click();
      await expect(feed.getByRole('heading', { name: 'Fixture phase' })).toBeVisible();
      expect(writes.filter(write => write.path.endsWith('/promote'))).toEqual([{ path: '/workspace-api/v1/feed/items/saved/promote', data: {} }]);
      await info.attach('state-control-inventory', { body: JSON.stringify({ width, report }), contentType: 'application/json' });
    } finally {
      releaseUnread();
      releaseFollow();
    }
  });

  test(`Same-title Feed sources identify the destination and selected removal at ${width}px`, async ({ page }, info) => {
    await page.setViewportSize({ width, height: 900 });
    await page.addInitScript(() => localStorage.setItem('jaeger.onboarding.dismissed', '1'));
    const sources = ['first', 'second'].map(source_id => ({
      source_id, title: 'Shared fixture title', url: `https://${source_id}.example.test/`,
      feed_url: `https://${source_id}.example.test/feed`, kind: 'rss', filter_shorts: false,
    }));
    const removed: string[] = [];
    await page.route('**/v1/feed?*', request => request.fulfill({ json: {
      ok: true, sources: sources.filter(source => !removed.includes(source.source_id)),
      items: [], unread_count: 0, saved_count: 0,
    } }));
    await page.route('**/v1/feed/sources/*', request => {
      expect(request.request().method()).toBe('DELETE');
      removed.push(new URL(request.request().url()).pathname.split('/').at(-1)!);
      return request.fulfill({ json: { ok: true } });
    });
    for (const source of sources) {
      await page.route(`${source.url}**`, request => request.fulfill({
        body: `<p>Preview for ${source.source_id}</p>`, contentType: 'text/html',
      }));
    }
    await page.goto('/#ai-feed');
    await expect(page.locator('.ai-feature iframe')).toHaveCount(0);
    const frame = nativeFeature(page);
    const feed = frame.locator('.jg-content').filter({ has: page.getByRole('heading', { name: 'Feed & Research', exact: true }) }).last();
    const button = (name: string) => feed.getByRole('button', { name, exact: true });
    await button('Sources (2)').click();
    const browser = page.getByRole('complementary', { name: 'Agent browser' });
    const report = [{ route: 'ai-feed', frame: await feed.evaluate(() => location.pathname + location.search),
      state: 'page: Followed Sources with identical titles', controls: await inventoryControls(feed) }];
    for (const source of sources) {
      const open = button(`Open ${source.title} (${source.feed_url})`);
      await expect(open).toHaveCount(1, { timeout: 3000 });
      await open.click();
      await expect(browser.frameLocator('iframe').getByText(`Preview for ${source.source_id}`)).toBeVisible();
      await browser.getByRole('button', { name: 'Close agent browser' }).click();
    }
    await button(`Unfollow ${sources[1].title} (${sources[1].feed_url})`).click();
    await expect(button('Sources (1)')).toBeVisible();
    await expect(button(`Open ${sources[0].title}`)).toBeVisible();
    expect(removed).toEqual(['second']);
    removed.length = 0;
    await page.reload();
    await button('Sources (2)').click();
    await button(`Unfollow ${sources[0].title} (${sources[0].feed_url})`).click();
    await expect(button('Sources (1)')).toBeVisible();
    await expect(button(`Open ${sources[1].title}`)).toBeVisible();
    expect(removed).toEqual(['first']);
    await info.attach('state-control-inventory', { body: JSON.stringify({ width, report }), contentType: 'application/json' });
  });
}
