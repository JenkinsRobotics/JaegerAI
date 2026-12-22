import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { createNativeMailStewardProxy } from '../gateway/mail-steward-auth.ts';
import { GatewayHttpError, RestClient } from '../gateway/rest.ts';
import type {
  MailStewardDiscoveryResult,
  MailStewardSettings,
  MailStewardStatusSnapshot,
} from '../gateway/types.ts';
import {
  OWNER_AUTH_UNAVAILABLE_REASON,
  UNSUPPORTED_CONTROLS,
  buildSettingsDraft,
  deriveAccountSelectionState,
  deriveExecutionModeControl,
  deriveMarketAddonState,
  draftToSettingsPatch,
  formatMailStewardError,
  toggleAccountSelection,
  validateMailStewardDraft,
} from './mail-steward-model.ts';

function makeSettings(overrides: Partial<MailStewardSettings> = {}): MailStewardSettings {
  return {
    enabled: false,
    execution_mode: 'read_only',
    cadence_seconds: 300,
    max_messages_per_run: 25,
    max_actions_per_run: 0,
    filing_opt_in: false,
    marketing_trash_opt_in: false,
    vip_plist_path: '',
    account_selection_mode: 'all_connected',
    excluded_accounts: [],
    accounts: {},
    rules: [],
    live_gates: {
      live_tcc_verified: false,
      live_mail_verified: false,
      pilot_approved: false,
      live_filing_allowed: false,
      blocking_reasons: [
        'live TCC/Mail.app read-only verification under installed Jaeger identity not completed',
        'separate two-message post-sync pilot approval not granted',
      ],
    },
    ...overrides,
  };
}

function makeSnapshot(enabled = false): MailStewardStatusSnapshot {
  const s = makeSettings({ enabled });
  return {
    settings: {
      enabled: s.enabled,
      execution_mode: s.execution_mode,
      cadence_seconds: s.cadence_seconds,
      max_messages_per_run: s.max_messages_per_run,
      max_actions_per_run: s.max_actions_per_run,
      filing_opt_in: s.filing_opt_in,
      marketing_trash_opt_in: s.marketing_trash_opt_in,
      account_selection_mode: s.account_selection_mode,
      excluded_account_count: s.excluded_accounts.length,
      account_count: Object.keys(s.accounts).length,
      rule_count: s.rules.length,
      live_gates: s.live_gates,
    },
    state: {
      running: false,
      enabled,
      execution_mode: 'read_only',
      run_count: 0,
      last_run_at: null,
      last_run_status: enabled ? 'idle' : 'disabled',
      last_error: null,
      last_summary: {
        evaluated: 0,
        planned_read_only: 0,
        held: 0,
        held_prior_unknown: 0,
        verified_moved: 0,
        unknown: 0,
        aborted: 0,
      },
      vip_available: false,
      unresolved_unknown_count: 0,
      live_gates: s.live_gates,
    },
  };
}

function makeDiscovery(overrides: Partial<MailStewardDiscoveryResult> = {}): MailStewardDiscoveryResult {
  return {
    ok: true,
    available: true,
    error: null,
    account_selection_mode: 'all_connected',
    excluded_accounts: [],
    accounts: [
      {
        account_id: 'iCloud',
        account_uid: 'UID-ICLOUD-1',
        account_identity: 'a'.repeat(64),
        enabled: true,
        excluded: false,
        mailboxes: ['INBOX', 'Deleted Messages', 'Newsletters'],
        detected_source_mailboxes: ['INBOX'],
        detected_trash_mailbox: 'Deleted Messages',
      },
      {
        account_id: 'Google',
        account_uid: 'UID-GOOGLE-2',
        account_identity: 'b'.repeat(64),
        enabled: true,
        excluded: false,
        mailboxes: ['INBOX', '[Gmail]/Trash', 'Receipts'],
        detected_source_mailboxes: ['INBOX'],
        detected_trash_mailbox: '[Gmail]/Trash',
      },
    ],
    ...overrides,
  };
}

test('Market add-on state shows Configure button only when enabled and keeps control unavailable on missing owner bearer', () => {
  const disabledState = deriveMarketAddonState(makeSnapshot(false), false, '');
  assert.equal(disabledState.enabled, false);
  assert.equal(disabledState.showConfigure, false);
  assert.equal(disabledState.toggleLabel, 'Enable');
  assert.match(disabledState.statusLabel, /Disabled/i);

  const enabledState = deriveMarketAddonState(makeSnapshot(true), false, '');
  assert.equal(enabledState.enabled, true);
  assert.equal(enabledState.showConfigure, true);
  assert.equal(enabledState.toggleLabel, 'Disable');
  assert.match(enabledState.statusLabel, /Enabled/i);
  assert.match(enabledState.statusLabel, /Preview|Read-only/i);

  const authMsg = formatMailStewardError(new GatewayHttpError('Explicit owner bearer token required', 401), 'Unavailable');
  assert.match(authMsg, /Explicit owner bearer token required/);
  assert.match(authMsg, /never invented or read from URLs/);
  assert.ok(authMsg.includes(OWNER_AUTH_UNAVAILABLE_REASON));

  const unauthState = deriveMarketAddonState(null, false, authMsg);
  assert.equal(unauthState.available, false);
  assert.equal(unauthState.showConfigure, false);
  assert.match(unauthState.error, /bearer token/i);
});

test('Real Apple Mail discovery selects all connected accounts by default with per-account exclusions and preserves account_uid', () => {
  const settings = makeSettings();
  const discovery = makeDiscovery();

  const view = deriveAccountSelectionState(settings, discovery);
  assert.equal(view.clientName, 'Apple Mail');
  assert.equal(view.discoveryAvailable, true);
  assert.equal(view.selectionMode, 'all_connected');
  assert.equal(view.accounts.length, 2);
  assert.equal(view.includedCount, 2);
  assert.equal(view.excludedCount, 0);
  assert.deepEqual(
    view.accounts.map((a) => [a.account_id, a.account_uid, a.enabled]),
    [
      ['Google', 'UID-GOOGLE-2', true],
      ['iCloud', 'UID-ICLOUD-1', true],
    ],
  );

  const draft = buildSettingsDraft(settings, discovery);
  assert.equal(draft.accountSelectionMode, 'all_connected');
  assert.deepEqual(draft.excludedAccounts, []);
  assert.equal(draft.accounts.length, 2);
  assert.equal(draft.accounts.every((a) => a.discovered && !a.excluded && a.enabled), true);

  const afterExclude = toggleAccountSelection(draft, 'Google', false);
  assert.deepEqual(afterExclude.excludedAccounts, ['Google']);
  assert.equal(afterExclude.accounts.find((a) => a.accountId === 'Google')?.excluded, true);
  assert.equal(afterExclude.accounts.find((a) => a.accountId === 'iCloud')?.excluded, false);

  const patch = draftToSettingsPatch(afterExclude);
  assert.equal(patch.account_selection_mode, 'all_connected');
  assert.deepEqual(patch.excluded_accounts, ['Google']);
  assert.equal(patch.accounts?.iCloud?.account_uid, 'UID-ICLOUD-1');
  assert.equal(patch.accounts?.iCloud?.enabled, true);
  assert.equal(patch.accounts?.Google?.account_uid, 'UID-GOOGLE-2');
  assert.equal(patch.accounts?.Google?.enabled, false);
  assert.equal('live_gates' in patch, false);
});

test('Discovery permission and TCC errors are surfaced honestly with zero fabricated accounts', () => {
  const tccClosed = makeDiscovery({
    ok: false,
    available: false,
    accounts: [],
    error: 'live_tcc_unverified',
  });
  const tccView = deriveAccountSelectionState(makeSettings(), tccClosed);
  assert.equal(tccView.discoveryAvailable, false);
  assert.deepEqual(tccView.accounts, []);
  assert.match(tccView.discoveryReason, /live_tcc_unverified/);

  const permDenied = makeDiscovery({
    ok: false,
    available: false,
    accounts: [],
    error: 'Not authorized to send Apple events to Mail (-1743)',
  });
  const permView = deriveAccountSelectionState(makeSettings(), permDenied);
  assert.equal(permView.discoveryAvailable, false);
  assert.deepEqual(permView.accounts, []);
  assert.match(permView.discoveryReason, /permission denied/i);
  assert.match(permView.discoveryReason, /-1743/);
});

test('Save -> reload -> selected accounts and account_uid persist through RestClient', async () => {
  let persisted = makeSettings({ enabled: true });
  const snap = makeSnapshot(true);

  const fakeFetch: typeof fetch = async (input, init) => {
    const url = typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url;
    const method = init?.method ?? 'GET';
    const headers = new Headers(init?.headers);
    if (headers.get('Authorization') !== 'Bearer owner-test-token') {
      return new Response(JSON.stringify({ ok: false, error: 'Explicit owner bearer token required' }), { status: 401 });
    }
    const body = typeof init?.body === 'string' ? JSON.parse(init.body) : undefined;

    if (method === 'GET' && url.endsWith('/v1/addons/mail-steward/settings')) {
      return new Response(JSON.stringify({ ok: true, settings: persisted }), { status: 200 });
    }
    if (method === 'GET' && url.endsWith('/v1/addons/mail-steward/accounts/discover')) {
      const excludedSet = new Set(persisted.excluded_accounts);
      const disc = makeDiscovery({
        account_selection_mode: persisted.account_selection_mode,
        excluded_accounts: [...persisted.excluded_accounts],
        accounts: makeDiscovery().accounts.map((a) => ({
          ...a,
          excluded: excludedSet.has(a.account_id),
        })),
      });
      return new Response(JSON.stringify(disc), { status: 200 });
    }
    if (method === 'PUT' && url.endsWith('/v1/addons/mail-steward/settings')) {
      persisted = {
        ...persisted,
        ...(body as Partial<MailStewardSettings>),
        live_gates: persisted.live_gates,
      };
      return new Response(JSON.stringify({ ok: true, settings: persisted, state: snap.state }), { status: 200 });
    }
    return new Response(JSON.stringify({ ok: false, error: 'Not found' }), { status: 404 });
  };

  const client = new RestClient({ baseUrl: 'http://127.0.0.1:8790', fetchImpl: fakeFetch, authToken: 'owner-test-token' });

  // 1. Initial load: all connected selected by default
  const initialSettings = await client.getMailStewardSettings();
  const initialDiscovery = await client.discoverMailStewardAccounts();
  let draft = buildSettingsDraft(initialSettings, initialDiscovery);
  assert.deepEqual(draft.excludedAccounts, []);
  assert.equal(draft.accounts.filter((a) => !a.excluded).length, 2);

  // 2. Exclude Google and save
  draft = toggleAccountSelection(draft, 'Google', false);
  assert.equal(validateMailStewardDraft(draft), null);
  await client.updateMailStewardSettings(draftToSettingsPatch(draft));

  // 3. Reload from gateway: Google stays excluded, iCloud stays included, account_uid preserved
  const reloadedSettings = await client.getMailStewardSettings();
  const reloadedDiscovery = await client.discoverMailStewardAccounts();
  const reloadedDraft = buildSettingsDraft(reloadedSettings, reloadedDiscovery);
  assert.equal(reloadedSettings.account_selection_mode, 'all_connected');
  assert.deepEqual(reloadedSettings.excluded_accounts, ['Google']);
  assert.equal(reloadedDraft.accounts.find((a) => a.accountId === 'Google')?.excluded, true);
  assert.equal(reloadedDraft.accounts.find((a) => a.accountId === 'iCloud')?.excluded, false);
  assert.equal(reloadedDraft.accounts.find((a) => a.accountId === 'iCloud')?.accountUid, 'UID-ICLOUD-1');
  assert.equal(reloadedDraft.accounts.find((a) => a.accountId === 'Google')?.accountUid, 'UID-GOOGLE-2');
});

test('RestClient discoverMailStewardAccounts returns structured unavailable state and never invents bearer tokens', async () => {
  const seenAuth: Array<string | null> = [];
  const fakeFetch: typeof fetch = async (input, init) => {
    const url = typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url;
    const auth = new Headers(init?.headers).get('Authorization');
    seenAuth.push(auth);
    if (!auth) {
      return new Response(JSON.stringify({ ok: false, error: 'Explicit owner bearer token required' }), { status: 401 });
    }
    if (url.endsWith('/v1/addons/mail-steward/accounts/discover')) {
      return new Response(JSON.stringify({
        ok: false,
        available: false,
        accounts: [],
        error: 'live_tcc_unverified',
        account_selection_mode: 'all_connected',
        excluded_accounts: [],
      }), { status: 200 });
    }
    return new Response(JSON.stringify({ ok: false, error: 'Not found' }), { status: 404 });
  };

  // Without authToken: no Authorization header invented, 401 propagated cleanly
  const unauthClient = new RestClient({ baseUrl: 'http://127.0.0.1:8790', fetchImpl: fakeFetch });
  await assert.rejects(
    () => unauthClient.discoverMailStewardAccounts(),
    (err: unknown) => err instanceof GatewayHttpError && err.status === 401 && /bearer token/i.test(err.message),
  );
  assert.equal(seenAuth[0], null);

  // With authToken: HTTP 200 ok:false returns structured unavailable result instead of throwing
  const authClient = new RestClient({ baseUrl: 'http://127.0.0.1:8790', fetchImpl: fakeFetch, authToken: 'owner-secret' });
  const res = await authClient.discoverMailStewardAccounts();
  assert.equal(res.ok, false);
  assert.equal(res.available, false);
  assert.equal(res.error, 'live_tcc_unverified');
  assert.deepEqual(res.accounts, []);
  assert.equal(seenAuth[1], 'Bearer owner-secret');
});

test('Execution mode locks execute when live gates are closed and exposes server blocking reasons', () => {
  const locked = deriveExecutionModeControl(makeSettings());
  assert.equal(locked.canExecute, false);
  assert.equal(locked.currentMode, 'read_only');
  assert.equal(locked.blockingReasons.length, 2);

  const unlocked = deriveExecutionModeControl(makeSettings({
    live_gates: {
      live_tcc_verified: true,
      live_mail_verified: true,
      pilot_approved: true,
      live_filing_allowed: true,
      blocking_reasons: [],
    },
  }));
  assert.equal(unlocked.canExecute, true);
  assert.deepEqual(unlocked.blockingReasons, []);
});

test('Unsupported controls (unsubscribe, local model budget) declare exact disabled reason and follow-up', () => {
  assert.equal(UNSUPPORTED_CONTROLS.unsubscribe.disabled, true);
  assert.match(UNSUPPORTED_CONTROLS.unsubscribe.reason, /unsubscribe/i);
  assert.match(UNSUPPORTED_CONTROLS.unsubscribe.followUp, /Slice/i);

  assert.equal(UNSUPPORTED_CONTROLS.localModelBudget.disabled, true);
  assert.match(UNSUPPORTED_CONTROLS.localModelBudget.reason, /gateway/i);
});

test('RestClient typed Mail Steward methods hit all /v1/addons/mail-steward/* routes with bearer auth', async () => {
  const calls: Array<{ method: string; url: string; auth: string | null; body: unknown }> = [];
  const sample = makeSettings({ enabled: true });
  const snap = makeSnapshot(true);

  const fakeFetch: typeof fetch = async (input, init) => {
    const url = typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url;
    const method = init?.method ?? 'GET';
    const headers = new Headers(init?.headers);
    const body = typeof init?.body === 'string' ? JSON.parse(init.body) : undefined;
    calls.push({ method, url, auth: headers.get('Authorization'), body });

    if (method === 'GET' && url.endsWith('/v1/addons/mail-steward/status')) {
      return new Response(JSON.stringify({ ok: true, ...snap }), { status: 200 });
    }
    if (method === 'GET' && url.endsWith('/v1/addons/mail-steward/settings')) {
      return new Response(JSON.stringify({ ok: true, settings: sample }), { status: 200 });
    }
    if (method === 'GET' && url.endsWith('/v1/addons/mail-steward/accounts/discover')) {
      return new Response(JSON.stringify(makeDiscovery()), { status: 200 });
    }
    if (method === 'PUT' && url.endsWith('/v1/addons/mail-steward/settings')) {
      return new Response(JSON.stringify({ ok: true, settings: { ...sample, ...(body as object) }, state: snap.state }), { status: 200 });
    }
    if (method === 'POST' && url.endsWith('/v1/addons/mail-steward/disable')) {
      return new Response(JSON.stringify({ ok: true, settings: { ...sample, enabled: false }, state: { ...snap.state, enabled: false, last_run_status: 'disabled' } }), { status: 200 });
    }
    if (method === 'POST' && url.endsWith('/v1/addons/mail-steward/run')) {
      return new Response(JSON.stringify({ ok: true, run: { ok: true, mode: 'read_only', status: 'held', reason: 'live_mail_transport_unverified' }, state: { ...snap.state, run_count: 1, last_run_status: 'held' } }), { status: 200 });
    }
    if (method === 'GET' && url.includes('/v1/addons/mail-steward/ledger?limit=10')) {
      return new Response(JSON.stringify({ ok: true, records: [], total_count: 0, unresolved_unknown_count: 0 }), { status: 200 });
    }
    return new Response(JSON.stringify({ ok: false, error: 'Not found' }), { status: 404 });
  };

  const client = new RestClient({ baseUrl: 'http://127.0.0.1:8790', fetchImpl: fakeFetch, authToken: 'owner-test-token' });
  assert.equal((await client.getMailStewardStatus()).settings.enabled, true);
  assert.equal((await client.getMailStewardSettings()).cadence_seconds, 300);
  assert.equal((await client.discoverMailStewardAccounts()).accounts.length, 2);
  assert.equal((await client.updateMailStewardSettings({ cadence_seconds: 600 })).settings.cadence_seconds, 600);
  assert.equal((await client.disableMailSteward()).settings.enabled, false);
  assert.equal((await client.runMailSteward()).state.run_count, 1);
  assert.equal((await client.listMailStewardLedger(10)).total_count, 0);

  assert.equal(calls.length, 7);
  assert.ok(calls.every((c) => c.auth === 'Bearer owner-test-token'));
});

test('Market and Mail Steward Configure components use real discovery, no fabricated Account-1, and true disable switch separate from pin', () => {
  const marketSrc = readFileSync(new URL('../destinations/market.tsx', import.meta.url), 'utf8');
  const settingsHomeSrc = readFileSync(new URL('./SettingsHome.tsx', import.meta.url), 'utf8');
  const mailStewardSrc = readFileSync(new URL('./mail-steward.tsx', import.meta.url), 'utf8');

  // Market: Automated Email Management uses true switch separate from sidebar pin, routes to settings:mail-steward, no direct fetch
  assert.match(marketSrc, /Automated Email Management/);
  assert.match(marketSrc, /settings:mail-steward/);
  assert.match(marketSrc, /role="switch"/);
  assert.match(marketSrc, /aria-checked=\{view\.enabled\}/);
  assert.match(marketSrc, /disableMailSteward/);
  assert.equal(/(?<![\w.])fetch\s*\(/.test(marketSrc), false);

  // SettingsHome wires mail-steward tab
  assert.match(settingsHomeSrc, /'mail-steward':\s*MailSteward/);

  // Configure screen: real discovery, refresh button, true disable switch, ZERO fabricated Account-1 / addAccount
  assert.match(mailStewardSrc, /discoverMailStewardAccounts/);
  assert.match(mailStewardSrc, /Refresh accounts/);
  assert.match(mailStewardSrc, /role="switch"/);
  assert.match(mailStewardSrc, /aria-checked=\{settings\.enabled\}/);
  assert.equal(/Account-\$\{/.test(mailStewardSrc), false);
  assert.equal(/Account-1/.test(mailStewardSrc), false);
  assert.equal(/function addAccount/.test(mailStewardSrc), false);
  assert.equal(/(?<![\w.])fetch\s*\(/.test(mailStewardSrc), false);
});

test('Native WKWebView Mail Steward AF_UNIX proxy completes status/save/reload/disable with zero JS bearer tokens and isolates non-Mail routes', async () => {
  let persisted = makeSettings({ enabled: false });
  const snap = makeSnapshot(false);
  const proxiedPaths: string[] = [];
  const httpPaths: Array<{ url: string; auth: string | null }> = [];

  const proxy = createNativeMailStewardProxy({
    postMessage: async (req) => {
      proxiedPaths.push(`${req.method} ${req.path}`);
      if (req.method === 'GET' && req.path === '/v1/addons/mail-steward/status') {
        return { status: 200, data: { ok: true, ...makeSnapshot(persisted.enabled) } };
      }
      if (req.method === 'GET' && req.path === '/v1/addons/mail-steward/settings') {
        return { status: 200, data: { ok: true, settings: persisted } };
      }
      if (req.method === 'PUT' && req.path === '/v1/addons/mail-steward/settings') {
        persisted = { ...persisted, ...(req.body as Partial<MailStewardSettings>), live_gates: persisted.live_gates };
        return { status: 200, data: { ok: true, settings: persisted, state: { ...snap.state, enabled: persisted.enabled } } };
      }
      if (req.method === 'POST' && req.path === '/v1/addons/mail-steward/disable') {
        persisted = { ...persisted, enabled: false };
        return { status: 200, data: { ok: true, settings: persisted, state: { ...snap.state, enabled: false, last_run_status: 'disabled' } } };
      }
      if (req.method === 'GET' && req.path.startsWith('/v1/addons/mail-steward/ledger')) {
        return { status: 200, data: { ok: true, records: [], total_count: 0, unresolved_unknown_count: 0 } };
      }
      if (req.method === 'GET' && req.path === '/v1/addons/mail-steward/accounts/discover') {
        return { status: 200, data: makeDiscovery() };
      }
      return { status: 403, data: { ok: false, error: 'Route not allowed' } };
    },
  });

  const fakeFetch: typeof fetch = async (input, init) => {
    const url = typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url;
    const auth = new Headers(init?.headers).get('Authorization');
    httpPaths.push({ url, auth });
    if (url.includes('/v1/sessions')) {
      return new Response(JSON.stringify({ ok: true, sessions: [] }), { status: 200 });
    }
    return new Response(JSON.stringify({ ok: false, error: 'Unexpected HTTP call for Mail Steward' }), { status: 500 });
  };

  const client = new RestClient({
    baseUrl: 'http://127.0.0.1:8790',
    fetchImpl: fakeFetch,
    mailStewardNativeProxy: proxy,
  });

  // 1. Concurrent mount load routes strictly through native WKWebView proxy (zero HTTP calls, zero bearer tokens)
  const [st, cfg, ledger, disc] = await Promise.all([
    client.getMailStewardStatus(),
    client.getMailStewardSettings(),
    client.listMailStewardLedger(20),
    client.discoverMailStewardAccounts(),
  ]);
  assert.equal(st.settings.enabled, false);
  assert.equal(cfg.enabled, false);
  assert.equal(ledger.total_count, 0);
  assert.equal(disc.accounts.length, 2);
  assert.equal(httpPaths.length, 0);

  // 2. Non-Mail-Steward routes NEVER use the native Mail Steward proxy
  await client.listSessions();
  assert.equal(httpPaths.length, 1);
  assert.match(httpPaths[0].url, /\/v1\/sessions/);
  assert.equal(httpPaths[0].auth, null);

  // 3. Save -> reload -> disable over native proxy
  const saved = await client.updateMailStewardSettings({ enabled: true, cadence_seconds: 480 });
  assert.equal(saved.settings.enabled, true);
  assert.equal(saved.settings.cadence_seconds, 480);

  const reloaded = await client.getMailStewardSettings();
  assert.equal(reloaded.enabled, true);
  assert.equal(reloaded.cadence_seconds, 480);

  const disabled = await client.disableMailSteward();
  assert.equal(disabled.settings.enabled, false);
  assert.equal((await client.getMailStewardSettings()).enabled, false);
  assert.equal(proxiedPaths.length, 8);
});

test('Arbitrary browser session (no jaegerMailSteward handler), malformed replies, and disallowed paths fail closed with zero storage', async () => {
  const noBridgeProxy = createNativeMailStewardProxy({ postMessage: null });
  assert.equal(noBridgeProxy.isAvailable(), false);
  assert.equal(await noBridgeProxy.request({ method: 'GET', path: '/v1/addons/mail-steward/status' }), null);

  // Legacy bearer-token shaped reply is rejected (fails closed)
  const malformedProxy = createNativeMailStewardProxy({
    postMessage: async () => ({ token: 'ms_wrong', scope: 'mail-steward', expiresIn: 300 }),
  });
  assert.equal(await malformedProxy.request({ method: 'GET', path: '/v1/addons/mail-steward/status' }), null);
  assert.equal(await malformedProxy.request({ method: 'GET', path: '/v1/sessions' }), null);

  // Unavailable AF_UNIX socket rejection surfaces 503 cleanly
  const disabledProxy = createNativeMailStewardProxy({
    postMessage: async () => {
      throw new Error('Mail Steward native AF_UNIX proxy is unavailable');
    },
  });
  const errResp = await disabledProxy.request({ method: 'GET', path: '/v1/addons/mail-steward/status' });
  assert.equal(errResp?.status, 503);
  assert.match(String(errResp?.data.error ?? ''), /AF_UNIX proxy is unavailable/);

  const authSrc = readFileSync(new URL('../gateway/mail-steward-auth.ts', import.meta.url), 'utf8');
  const authCodeOnly = authSrc.replace(/\/\/.*$/gm, '');
  assert.equal(/localStorage|sessionStorage|location\.hash|location\.search|jaegerMailAuth|cachedToken/.test(authCodeOnly), false);
});
