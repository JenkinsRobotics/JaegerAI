import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import path from 'node:path';
import {
  createTeammate,
  listTeammates,
  patchTeammate,
  retireTeammate,
  updateTeammatePermissions,
  type TeammateRecord,
} from '../../gateway/agentsManageClient.ts';
import type { BotProfileRecord } from '../../gateway/types.ts';
import { deriveTeammateStatus } from './agentsManageModel.ts';

const __dirname = path.dirname(fileURLToPath(import.meta.url));

function makeTeammate(id: string, name: string): TeammateRecord {
  return {
    teammate_id: id,
    agent_id: id,
    id,
    name,
    callsign: name,
    role: 'Systems engineer',
    specialty: 'Systems engineer',
    description: '',
    instructions: 'Ship clean diffs.',
    model_override: '',
    kind: 'agent',
    level: 'teammate',
    enabled: true,
    retired: false,
    builtin: false,
    aliases: [],
    approval_level: 'ask_on_write',
    send_policy: 'ask',
    spending_limit_usd: null,
    disabled_tools: [],
    backend: 'jaeger_loop',
    acp_agent: '',
    use_worktree: true,
  };
}

test('deriveTeammateStatus surfaces waiting_on_you and working before last message', () => {
  const ares = makeTeammate('ares', 'Ares');
  const botMap = new Map<string, BotProfileRecord>([
    [
      'ares',
      {
        bot_id: 'ares',
        name: 'Ares',
        role: 'Systems',
        specialty: 'Systems',
        instructions: '',
        model_override: '',
        backend: 'jaeger_loop',
        acp_agent: '',
        use_worktree: true,
        enabled: true,
        approval_level: 'ask_on_write',
        is_chief: false,
        color: '',
        specialties: [],
        presence: 'waiting',
        status_line: 'Waiting on you: Approve deploy?',
        running_agent_id: '',
        pending_questions: [{ assignment_id: 'asg-1', title: 'Deploy', question: 'Approve deploy?', updated_at: 1 }],
        waiting_count: 1,
        message_count: 2,
        last_message: 'Older message preview',
        last_activity_at: 1,
      },
    ],
  ]);

  const status = deriveTeammateStatus(ares, botMap, null);
  assert.equal(status.status, 'waiting_on_you');
  assert.match(status.waitingText, /Waiting on you: Approve deploy\?/);
  assert.equal(status.lastMessage, 'Older message preview');
});

test('TeammateManager renders status and waiting-on-you before last message and scrolls/focuses detail on select', () => {
  const src = readFileSync(path.join(__dirname, 'TeammateManager.tsx'), 'utf8');
  const statusIdx = src.indexOf('jg-status-badge');
  const waitingIdx = src.indexOf('jg-teammate-waiting');
  const previewIdx = src.indexOf('jg-teammate-preview');
  assert.ok(statusIdx > 0 && waitingIdx > statusIdx && previewIdx > waitingIdx, 'status and waiting must render before last message');
  assert.match(src, /scrollIntoView/);
  assert.match(src, /\.focus\(/);
  // Filter chips use role="group" with aria-pressed, never role="tab"
  assert.match(src, /role="group"/);
  assert.match(src, /aria-pressed=/);
});

test('agentsManageClient Teammates CRUD, permissions, and retire call expected endpoints', async () => {
  const calls: Array<{ url: string; method: string; body?: string }> = [];
  const fakeFetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    const method = init?.method || 'GET';
    calls.push({ url, method, body: typeof init?.body === 'string' ? init.body : undefined });
    const tm = makeTeammate('ares', 'Ares');
    if (url.startsWith('/v1/teammates') && method === 'GET') {
      return new Response(JSON.stringify({ ok: true, teammates: [tm] }), { status: 200 });
    }
    return new Response(JSON.stringify({ ok: true, teammate: tm }), { status: 200 });
  }) as typeof fetch;

  const list = await listTeammates({ includeRunners: true }, fakeFetch);
  assert.equal(list.length, 1);
  await createTeammate({ name: 'Ares', role: 'Systems' }, fakeFetch);
  await patchTeammate('ares', { name: 'Ares Prime' }, fakeFetch);
  await updateTeammatePermissions('ares', { approval_level: 'workspace_sandbox', disabled_tools: ['shell_exec'] }, fakeFetch);
  await retireTeammate('ares', fakeFetch);

  assert.deepEqual(
    calls.map((c) => `${c.method} ${c.url}`),
    [
      'GET /v1/teammates?include_runners=1',
      'POST /v1/teammates',
      'PATCH /v1/teammates/ares',
      'PUT /v1/teammates/ares/permissions',
      'POST /v1/teammates/ares/retire',
    ],
  );
});
