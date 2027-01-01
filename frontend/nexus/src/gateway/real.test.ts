// One real check against the gateway built from source, started by this test in isolation on port 33999 with
// temp state. Skipped unless `JAEGER_REAL_GATEWAY=1` is set, so `npm test` stays fast and offline:
//
//   JAEGER_REAL_GATEWAY=1 node --test src/gateway/real.test.ts
//
// It runs health(), listSessions(), createSession(), openSession(), listModels(), getRouting() and
// deleteSession() only. It never calls send(): no prompt may reach a model.
import { randomBytes } from 'node:crypto';
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { spawn, type ChildProcess } from 'node:child_process';
import { existsSync, mkdtempSync, readdirSync, readFileSync, rmSync } from 'node:fs';
import { homedir, tmpdir } from 'node:os';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { createGateway } from './index.ts';

const PORT = 33999;
const ORIGIN = `http://127.0.0.1:${PORT}`;
const WORKTREE = process.env.JAEGER_WORKTREE ?? fileURLToPath(new URL('../../../..', import.meta.url));
const PYTHON = process.env.JAEGER_VENV_PYTHON ?? join(homedir(), '.jaeger', 'venv', 'bin', 'python');
const START_GATEWAY = 'import asyncio; from jaeger_gateway import serve_modular_gateway; asyncio.run(serve_modular_gateway())';

const enabled = process.env.JAEGER_REAL_GATEWAY === '1';
const missing = [WORKTREE, PYTHON].filter((path) => !existsSync(path));

async function portIsFree(): Promise<boolean> {
  try {
    const response = await fetch(`${ORIGIN}/health`, { signal: AbortSignal.timeout(1000) });
    return !response.ok;
  } catch {
    return true;
  }
}

async function waitHealthy(timeoutMs: number): Promise<void> {
  const deadline = Date.now() + timeoutMs;
  for (;;) {
    try {
      const response = await fetch(`${ORIGIN}/health`, { signal: AbortSignal.timeout(2000) });
      if (response.ok) return;
    } catch {
      // not up yet
    }
    if (Date.now() > deadline) throw new Error(`gateway did not answer /health within ${timeoutMs}ms`);
    await new Promise((resolve) => setTimeout(resolve, 500));
  }
}

test(
  'real gateway from source: health, sessions, open, models, routing, delete',
  { skip: !enabled ? 'set JAEGER_REAL_GATEWAY=1 to run the isolated gateway check' : missing.length ? `missing ${missing.join(', ')}` : false, timeout: 180_000 },
  async () => {
    assert.ok(await portIsFree(), `port ${PORT} is already in use; this check never touches a listener it did not start`);
    const state = mkdtempSync(join(tmpdir(), 'nexus-gateway-state-'));
    const workspace = mkdtempSync(join(tmpdir(), 'nexus-gateway-workspace-'));
    const pythonPath = [WORKTREE, ...readdirSync(join(WORKTREE, 'packages')).map((name) => join(WORKTREE, 'packages', name, 'src'))].join(':');
    let log = '';
    const authToken = randomBytes(32).toString('hex');
    const child: ChildProcess = spawn(PYTHON, ['-B', '-c', START_GATEWAY], {
      env: { ...process.env, JAEGER_GATEWAY_TOKEN: authToken, JAEGER_STATE_DIR: state, JAEGER_WORKSPACE: workspace, JAEGER_GATEWAY_PORT: String(PORT), PYTHONDONTWRITEBYTECODE: '1', PYTHONPATH: pythonPath },
      stdio: ['ignore', 'pipe', 'pipe'],
    });
    child.stdout?.on('data', (chunk: Buffer) => (log += chunk.toString()));
    child.stderr?.on('data', (chunk: Buffer) => (log += chunk.toString()));
    const exited = new Promise<number | null>((resolve) => child.on('exit', (code) => resolve(code)));
    const gateway = createGateway({ url: ORIGIN, authToken, reconnect: false });
    try {
      await waitHealthy(120_000);
      assert.ok(readdirSync(state).length > 0, 'the gateway wrote its state into the temp dir, not the installed app');

      const health = await gateway.health();
      assert.equal(health.ok, true);
      const uiVersion = JSON.parse(readFileSync(new URL('../../package.json', import.meta.url), 'utf8')).version;
      assert.equal(health.version, uiVersion, 'Gateway and Nexus must use the same release version');
      console.log('health', health.version);

      const sessions = await gateway.listSessions();
      assert.ok(Array.isArray(sessions));
      console.log('sessions before', sessions.length);

      const created = await gateway.createSession('Nexus D real check');
      assert.ok(created.sessionId.startsWith('sess_'), created.sessionId);
      assert.equal(created.title, 'Nexus D real check');
      assert.ok(created.updatedAt > 1_600_000_000_000, `updatedAt is epoch ms (${created.updatedAt})`);
      assert.ok(created.status);
      assert.ok((await gateway.listSessions()).some((s) => s.sessionId === created.sessionId), 'the new session is listed');

      const history = await gateway.openSession(created.sessionId);
      assert.deepEqual(history, []);

      // Reproduce a second pane selecting a different session on the same authenticated origin.
      assert.ok(gateway.createSessionClient);
      const split = gateway.createSessionClient();
      const other = await split.createSession('Split pane check');
      let unexpected = 0;
      const off = gateway.onEvent(event => { if (event.type === 'history') unexpected++; });
      try {
        await split.connect();
        assert.deepEqual(await split.openSession(other.sessionId), []);
        assert.equal(unexpected, 0);
      } finally {
        off();
        split.close();
      }
      await gateway.deleteSession(other.sessionId);
      assert.deepEqual(await gateway.openSession(created.sessionId), []);

      const models = await gateway.listModels();
      assert.ok(models.length > 0);
      for (const model of models) assert.ok(model.id && model.label, JSON.stringify(model));
      console.log('models', models.length, JSON.stringify(models[0]));

      const routing = await gateway.getRouting();
      assert.equal(typeof routing.primary, 'string');
      assert.equal(typeof routing.fallback, 'string');
      assert.equal(typeof routing.primaryPinned, 'boolean');
      console.log('routing received');

      await gateway.deleteSession(created.sessionId);
      assert.ok(!(await gateway.listSessions()).some((s) => s.sessionId === created.sessionId), 'the session is gone');
    } catch (error) {
      console.error('gateway log tail:\n' + log.split('\n').slice(-30).join('\n'));
      throw error;
    } finally {
      gateway.close();
      if (child.exitCode === null) child.kill('SIGTERM');
      const code = await Promise.race([exited, new Promise<null>((resolve) => setTimeout(() => resolve(null), 10_000))]);
      if (code === null) child.kill('SIGKILL');
      await exited;
      rmSync(state, { recursive: true, force: true });
      rmSync(workspace, { recursive: true, force: true });
    }
    assert.ok(await portIsFree(), 'the isolated gateway is stopped');
  },
);
