import assert from 'node:assert/strict';
import test from 'node:test';

import {
  createWorkspaceIntelligenceClient,
  translateWorkspaceWsEvent,
  type WorkspaceCommandEvent,
  type WorkspaceContextSnapshot,
} from './workspaceIntelligence.ts';

test('WorkspaceIntelligence client syncs pane context and dispatches validated commands', async () => {
  const seen: Array<{ url: string; method: string; body?: string }> = [];
  const origFetch = globalThis.fetch;
  globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    const method = init?.method ?? 'GET';
    seen.push({ url, method, body: typeof init?.body === 'string' ? init.body : undefined });
    if (url.endsWith('/workspace-command')) {
      return new Response(
        JSON.stringify({
          ok: true,
          receipt: {
            command_id: 'wscmd_1',
            kind: 'workspace.openFile',
            session_id: 'sess_1',
            accepted: true,
            delivered: true,
            client_available: true,
            pane: 'editor',
            file_path: 'src/app.py',
            line: 42,
            detail: 'Command published to connected Nexus client.',
          },
          event: {
            command_id: 'wscmd_1',
            kind: 'workspace.openFile',
            session_id: 'sess_1',
            pane: 'editor',
            file_path: 'src/app.py',
            line: 42,
            payload: { path: 'src/app.py', line: 42 },
            issued_at: 1000,
          },
        }),
        { status: 200, headers: { 'Content-Type': 'application/json' } },
      );
    }
    const snap: WorkspaceContextSnapshot = {
      ok: true,
      session_id: 'sess_1',
      active_pane: 'editor',
      open_panes: ['editor', 'terminal'],
      client_available: true,
      panes: {
        editor: { active_file: 'src/app.py', cursor_line: 42, diagnostics: [] },
      },
      last_command: null,
      updated_at: 1000,
    };
    return new Response(JSON.stringify(snap), { status: 200, headers: { 'Content-Type': 'application/json' } });
  }) as typeof fetch;

  try {
    const api = createWorkspaceIntelligenceClient('http://127.0.0.1:33418', 'owner-tok');
    const updated = await api.updateContext('sess_1', {
      active_pane: 'editor',
      open_panes: ['editor', 'terminal'],
      client_available: true,
      editor: { active_file: 'src/app.py', cursor_line: 42 },
    });
    assert.equal(updated.active_pane, 'editor');
    assert.equal(updated.panes.editor?.active_file, 'src/app.py');

    const cmd = await api.dispatchCommand('sess_1', 'workspace.openFile', { path: 'src/app.py', line: 42 });
    assert.equal(cmd.receipt.accepted, true);
    assert.equal(cmd.receipt.file_path, 'src/app.py');
    assert.equal(seen.length, 2);
    assert.equal(seen[0].method, 'PUT');
    assert.equal(seen[1].method, 'POST');
  } finally {
    globalThis.fetch = origFetch;
  }
});

test('translateWorkspaceWsEvent maps contextUpdated and command events cleanly', () => {
  const cmdPayload: WorkspaceCommandEvent = {
    command_id: 'wscmd_2',
    kind: 'workspace.focusPane',
    session_id: 'sess_1',
    pane: 'review',
    file_path: null,
    line: null,
    payload: { pane: 'review' },
    issued_at: 1234,
  };
  const ev = translateWorkspaceWsEvent('workspace.command', cmdPayload);
  assert.ok(ev && ev.type === 'command');
  assert.equal(ev.event.pane, 'review');
  assert.equal(translateWorkspaceWsEvent('unrelated.event', cmdPayload), null);
});
