import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { dirname, join } from 'node:path';
import test from 'node:test';
import { fileURLToPath } from 'node:url';

const __dirname = dirname(fileURLToPath(import.meta.url));
const PKG_ROOT = dirname(__dirname);
const WORKER_SCRIPT = join(PKG_ROOT, 'standalone_worker.mjs');
const FAKE_PW = join(__dirname, 'fake_playwright.mjs');

async function startWorker(token = 'test-browser-token') {
  const child = spawn(process.execPath, [WORKER_SCRIPT], {
    env: {
      ...process.env,
      JAEGER_BROWSER_TOKEN: token,
      JAEGER_BROWSER_PORT: '0',
      JAEGER_PLAYWRIGHT_MODULE: FAKE_PW,
      JAEGER_BROWSER_HEADLESS: '1',
    },
    stdio: ['pipe', 'pipe', 'pipe'],
  });

  const ready = await new Promise((resolve, reject) => {
    let stdoutBuf = '';
    let stderrBuf = '';
    const timer = setTimeout(() => {
      reject(new Error('Worker ready timeout. stderr=' + stderrBuf));
    }, 10000);
    child.stdout.on('data', (chunk) => {
      stdoutBuf += chunk.toString('utf-8');
      const nl = stdoutBuf.indexOf('\n');
      if (nl !== -1) {
        clearTimeout(timer);
        try {
          resolve(JSON.parse(stdoutBuf.slice(0, nl)));
        } catch (err) {
          reject(err);
        }
      }
    });
    child.stderr.on('data', (chunk) => {
      stderrBuf += chunk.toString('utf-8');
    });
    child.once('exit', (code) => {
      clearTimeout(timer);
      reject(new Error('Worker exited early with code ' + code + ' stderr=' + stderrBuf));
    });
  });

  const baseUrl = 'http://127.0.0.1:' + ready.port;

  async function req(path, { method = 'GET', body, auth = 'Bearer ' + token } = {}) {
    const headers = {};
    if (auth) headers.Authorization = auth;
    if (body !== undefined) headers['Content-Type'] = 'application/json';
    const res = await fetch(baseUrl + path, {
      method,
      headers,
      body: body !== undefined ? JSON.stringify(body) : undefined,
    });
    const data = await res.json();
    return { status: res.status, data };
  }

  async function stop() {
    const exitPromise = new Promise((resolve) => {
      child.once('exit', (code, signal) => resolve({ code, signal }));
    });
    child.stdin.end();
    return await exitPromise;
  }

  return { child, ready, baseUrl, req, stop };
}

test('worker lifecycle: ready, auth enforcement, capabilities, and stdin-EOF shutdown', async () => {
  const w = await startWorker('secret-lifecycle-token');
  try {
    const unauth = await w.req('/jaeger/ready', { auth: null });
    assert.equal(unauth.status, 401);

    const ready = await w.req('/jaeger/ready');
    assert.equal(ready.status, 200);
    assert.equal(ready.data.ready, true);

    const caps = await w.req('/jaeger/action', {
      method: 'POST',
      body: { action: 'supervised-capabilities' },
    });
    assert.equal(caps.status, 200);
    assert.equal(caps.data.supervised_origin_guard, 1);
  } finally {
    const exit = await w.stop();
    assert.equal(exit.code, 0);
  }
});

test('session isolation and origin pinning across tabs', async () => {
  const w = await startWorker('secret-isolation-token');
  try {
    const tab1 = await w.req('/jaeger/action', {
      method: 'POST',
      body: { action: 'new-tab' },
    });
    assert.equal(tab1.status, 200);
    const id1 = tab1.data.active;

    const nav1 = await w.req('/jaeger/action', {
      method: 'POST',
      body: {
        action: 'navigate',
        page_id: id1,
        approved_origin: 'https://example.com',
        url: 'https://example.com/page1',
      },
    });
    assert.equal(nav1.status, 200);
    assert.equal(nav1.data.pages.find((p) => p.id === id1).url, 'https://example.com/page1');

    // Cross-origin navigation on pinned tab1 must fail closed
    const crossOrigin = await w.req('/jaeger/action', {
      method: 'POST',
      body: {
        action: 'navigate',
        page_id: id1,
        approved_origin: 'https://evil.example.net',
        url: 'https://evil.example.net/phish',
      },
    });
    assert.equal(crossOrigin.status, 400);
    assert.match(crossOrigin.data.error, /already pinned|different approved origin/i);

    // Second tab can independently pin to a separate approved origin
    const tab2 = await w.req('/jaeger/action', {
      method: 'POST',
      body: { action: 'new-tab' },
    });
    const id2 = tab2.data.active;
    assert.notEqual(id2, id1);

    const nav2 = await w.req('/jaeger/action', {
      method: 'POST',
      body: {
        action: 'navigate',
        page_id: id2,
        approved_origin: 'https://docs.example.org',
        url: 'https://docs.example.org/guide',
      },
    });
    assert.equal(nav2.status, 200);
    assert.equal(nav2.data.pages.find((p) => p.id === id2).url, 'https://docs.example.org/guide');
  } finally {
    const exit = await w.stop();
    assert.equal(exit.code, 0);
  }
});

test('disconnect recovery prunes closed tabs and allows new sessions', async () => {
  const w = await startWorker('secret-disconnect-token');
  try {
    const tab1 = await w.req('/jaeger/action', {
      method: 'POST',
      body: { action: 'new-tab' },
    });
    const id1 = tab1.data.active;

    // Trigger simulated page disconnect/crash
    const crash = await w.req('/jaeger/action', {
      method: 'POST',
      body: {
        action: 'navigate',
        page_id: id1,
        url: 'https://disconnect.test/__simulate_disconnect',
      },
    });
    assert.equal(crash.status, 400);
    assert.match(crash.data.error, /closed/i);

    // Worker remains healthy and prunes the dead tab on next action
    const tab2 = await w.req('/jaeger/action', {
      method: 'POST',
      body: { action: 'new-tab' },
    });
    assert.equal(tab2.status, 200);
    assert.equal(tab2.data.pages.length, 1);
    assert.notEqual(tab2.data.pages[0].id, id1);

    const recovered = await w.req('/jaeger/action', {
      method: 'POST',
      body: {
        action: 'navigate',
        page_id: tab2.data.active,
        url: 'https://recovered.example.com/ok',
      },
    });
    assert.equal(recovered.status, 200);
    assert.equal(recovered.data.pages[0].url, 'https://recovered.example.com/ok');
  } finally {
    const exit = await w.stop();
    assert.equal(exit.code, 0);
  }
});
