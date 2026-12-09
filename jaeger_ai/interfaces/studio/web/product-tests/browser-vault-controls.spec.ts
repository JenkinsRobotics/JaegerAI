import { expect, inventoryControls, openSettings, test } from './audit-fixture';

for (const route of ['ai-settings', 'ai-settings-settings']) for (const width of [390, 565, 1440]) {
  test(`Browser access confirms, cancels and retries one session action on ${route} at ${width}px`, async ({ page }, info) => {
    const requests: Array<{ endpoint: string; body: unknown }> = [];
    let rejectGrant = true;
    let releaseGrant!: () => void;
    const grantPending = new Promise<void>(resolve => { releaseGrant = resolve; });
    let releaseHistory!: () => void;
    const historyPending = new Promise<void>(resolve => { releaseHistory = resolve; });
    let opens = 0;
    await page.route(url => url.pathname.endsWith('/v1/chat/session'), request => {
      if (request.request().method() !== 'POST') return request.fallback();
      const session_id = ++opens === 1 ? 'fixture-browser-first' : 'fixture-browser-current';
      return request.fulfill({ json: { ok: true, session: { session_id } } });
    });
    await page.route(url => /\/v1\/sessions\/fixture-browser-(first|current)\/messages$/.test(url.pathname), async request => {
      if (new URL(request.request().url()).pathname.includes('/fixture-browser-first/')) {
        await historyPending;
        return request.fulfill({ status: 404, json: { error: 'Fixture session replaced.' } });
      }
      return request.fulfill({ json: { messages: [], after_seq: 0, has_older: false } });
    });
    await page.route(url => /\/v1\/sessions\/[^/]+\/browser\/(grant|stop)$/.test(url.pathname), async request => {
      const endpoint = new URL(request.request().url()).pathname.split('/v1/sessions/')[1];
      requests.push({ endpoint, body: request.request().postDataJSON() });
      if (endpoint.endsWith('/grant') && rejectGrant) {
        return request.fulfill({ status: 409, json: { ok: false, error: 'Fixture grant unavailable.' } });
      }
      if (endpoint.endsWith('/grant')) await grantPending;
      return request.fulfill({ json: { ok: true } });
    });
    const panel = await openSettings(page, route, width, 'Browser & Vault');
    const frame = await panel.evaluate(() => location.pathname + location.search);
    const report = [];
    const snapshot = async (state: string) => report.push({ route, frame, state, controls: await inventoryControls(panel) });
    const grant = panel.getByRole('button', { name: 'Grant URL Access', exact: true });
    const stop = panel.getByRole('button', { name: 'Stop Access', exact: true });
    const url = panel.getByRole('textbox', { name: 'Approved URL' });
    const cancel = panel.getByRole('button', { name: 'Cancel', exact: true });
    const confirmGrant = panel.getByRole('button', { name: 'Grant this URL', exact: true });
    await expect(grant).toBeEnabled();
    const approvedURL = 'https://fixture.invalid/approved';
    await snapshot('Browser controls available for one session');
    try {
      await grant.click();
      await url.fill(approvedURL);
    } finally {
      releaseHistory();
    }
    await expect(panel.getByText(/Grant or stop supervised URL access for session fixture-browser-current/)).toBeVisible();
    await expect(confirmGrant).toBeDisabled();
    await expect(panel.getByRole('status').filter({ hasText: 'The conversation changed.' })).toBeVisible();
    await snapshot('Browser grant requires review after session replacement');
    await cancel.click();
    await grant.click();
    await url.fill('https://fixture.invalid/cancelled');
    await cancel.click();
    await expect(confirmGrant).toHaveCount(0);
    await grant.click();
    await expect(url).toHaveValue('');
    await url.fill('invalid URL');
    await confirmGrant.click();
    expect(requests).toHaveLength(0);
    await url.fill(approvedURL);
    await snapshot('Browser grant confirmation');
    await confirmGrant.click();
    await expect(panel.getByRole('status').filter({ hasText: 'Fixture grant unavailable.' })).toBeVisible();
    await expect(url).toHaveValue(approvedURL);
    rejectGrant = false;
    try {
      await confirmGrant.click();
      await expect.poll(() => requests.length).toBe(2);
      await expect(url).toBeDisabled();
      await expect(stop).toBeDisabled();
      await expect(cancel).toBeDisabled();
      await snapshot('Browser grant in flight');
    } finally {
      releaseGrant();
    }
    await expect(panel.getByRole('status').filter({ hasText: approvedURL })).toBeVisible();
    await stop.click();
    await snapshot('Browser stop confirmation');
    await cancel.click();
    expect(requests).toHaveLength(2);
    await stop.click();
    await panel.getByRole('button', { name: 'Stop for this conversation' }).click();
    await expect(panel.getByRole('status').filter({ hasText: 'Supervised browser access stopped' })).toBeVisible();
    expect(requests).toEqual([
      { endpoint: 'fixture-browser-current/browser/grant', body: { url: approvedURL } },
      { endpoint: 'fixture-browser-current/browser/grant', body: { url: approvedURL } },
      { endpoint: 'fixture-browser-current/browser/stop', body: {} },
    ]);
    await info.attach('state-control-inventory', { body: JSON.stringify({ width, report }), contentType: 'application/json' });
  });

  test(`Password vault creates, locks, reopens and edits a disposable encrypted record on ${route} at ${width}px`, async ({ page }, info) => {
    let entered = false;
    let hold = false;
    let release!: () => void;
    const gate = new Promise<void>(resolve => { release = resolve; });
    await page.exposeFunction('auditHoldVaultCiphertext', async () => {
      if (!hold) return;
      entered = true;
      await gate;
    });
    await page.addInitScript(() => {
      const encrypt = crypto.subtle.encrypt.bind(crypto.subtle);
      crypto.subtle.encrypt = async (algorithm, key, bytes) => {
        await (window as unknown as { auditHoldVaultCiphertext: () => Promise<void> }).auditHoldVaultCiphertext();
        return encrypt(algorithm, key, bytes);
      };
    });
    const panel = await openSettings(page, route, width, 'Browser & Vault');
    const vault = panel.locator('.jg-vault');
    const frame = await vault.evaluate(() => location.pathname + location.search);
    const report = [];
    const snapshot = async (state: string) => report.push({ route, frame, state, controls: await inventoryControls(vault) });
    const pass = vault.getByLabel('Vault passphrase', { exact: true });
    const confirm = vault.getByLabel('Confirm passphrase', { exact: true });
    const create = vault.getByRole('button', { name: 'Create vault', exact: true });
    const unlock = vault.getByRole('button', { name: 'Unlock', exact: true });
    const lock = vault.getByRole('button', { name: 'Lock vault', exact: true });
    const save = vault.getByRole('button', { name: 'Save login', exact: true });
    const remove = vault.getByRole('button', { name: 'Delete login', exact: true });
    const site = vault.getByRole('textbox', { name: 'Site', exact: true });
    const username = vault.getByRole('textbox', { name: 'Username', exact: true });
    const password = vault.getByLabel('Password', { exact: true });
    const edit = vault.getByRole('button', { name: 'Edit login for fixture.invalid (fixture-user)', exact: true });
    const passphrase = 'disposable audit passphrase';
    const secret = 'fixture-only-secret';
    await expect(create).toBeEnabled();
    await snapshot('Vault creation form');
    await pass.fill(passphrase);
    await confirm.fill('does not match');
    await create.click();
    await expect(vault.getByRole('alert')).toContainText('matching passphrase');
    await confirm.fill(passphrase);
    await create.click();
    await expect(lock).toBeVisible();
    await site.fill('fixture.invalid');
    await username.fill('fixture-user');
    await password.fill(secret);
    await snapshot('Vault new login ready to save');
    hold = true;
    try {
      await save.click();
      await expect.poll(() => entered).toBe(true);
      await expect(site).toBeDisabled();
      await expect(password).toBeDisabled();
      await expect(lock).toBeEnabled();
    } finally {
      release();
    }
    await expect(edit).toBeVisible();
    hold = false;
    expect(await vault.evaluate(async (fixture) => {
      const opened = indexedDB.open('jaeger-private-services', 1);
      const db = await new Promise<IDBDatabase>((resolve, reject) => {
        opened.onsuccess = () => resolve(opened.result);
        opened.onerror = () => reject(opened.error);
      });
      const read = db.transaction('vault').objectStore('vault').get(1);
      const stored = await new Promise((resolve, reject) => {
        read.onsuccess = () => resolve(read.result);
        read.onerror = () => reject(read.error);
      }) as { revision: number; ciphertext: ArrayBuffer };
      db.close();
      return { revision: stored.revision, encrypted: stored.ciphertext.byteLength > 0,
        plaintext: new TextDecoder().decode(stored.ciphertext).includes(fixture) };
    }, secret)).toEqual({ revision: 2, encrypted: true, plaintext: false });
    await lock.click();
    await expect(edit).toHaveCount(0);
    await expect(pass).toHaveValue('');
    await snapshot('Vault locked with an existing encrypted record');
    await pass.fill('wrong fixture passphrase');
    await unlock.click();
    await expect(vault.getByRole('alert')).toContainText('Could not unlock the vault.');
    await pass.fill(passphrase);
    await unlock.click();
    await expect(edit).toBeVisible();
    await snapshot('Vault saved login available to edit');
    await edit.click();
    await expect(password).toHaveValue(secret);
    await password.fill('updated-fixture-secret');
    await snapshot('Vault edit and delete confirmation entry point');
    await save.click();
    await expect(password).toHaveValue('');
    await edit.click();
    await expect(password).toHaveValue('updated-fixture-secret');
    page.once('dialog', dialog => dialog.dismiss());
    await remove.click();
    await expect(edit).toBeVisible();
    page.once('dialog', dialog => dialog.accept());
    await remove.click();
    await expect(edit).toHaveCount(0);
    await vault.evaluate(() => {
      Object.defineProperty(document, 'hidden', { configurable: true, value: true });
      document.dispatchEvent(new Event('visibilitychange'));
      Reflect.deleteProperty(document, 'hidden');
    });
    await expect(unlock).toBeVisible();
    await info.attach('state-control-inventory', { body: JSON.stringify({ width, report }), contentType: 'application/json' });
  });
}
