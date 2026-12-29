import test from 'node:test';
import assert from 'node:assert/strict';
import type { SubagentRun } from '../gateway/types.ts';
import type { ChatRow, MessageRow } from './state.ts';
import { classifyMessage } from './routine-filter.ts';
import {
  formatElapsed,
  formatSingleHandoffLabel,
  groupTranscriptRows,
  selectActiveSubagents, sessionWorkers, workerKeys,
  summarizeWorkingPill,
} from './handoffs.ts';

function makeHandoff(id: string, caller: string, recipient: string, content: string): MessageRow {
  return {
    kind: 'message',
    id,
    role: 'assistant',
    content,
    createdAt: 1734620000000,
    classification: 'handoff',
    metadata: { source: 'agent_to_agent', caller, recipient, status: 'completed' },
  };
}

function makeChat(id: string, role: 'user' | 'assistant', content: string): MessageRow {
  return { kind: 'message', id, role, content, createdAt: 1734620000000, classification: 'chat' };
}

test('groupTranscriptRows formats single handoff as Message from <Agent> and groups consecutive handoffs', () => {
  const rows: ChatRow[] = [
    makeChat('u1', 'user', 'Check the gateway status'),
    makeHandoff('h1', 'Gateway Bot', 'Jaeger', 'Gateway healthy on :33418'),
    makeChat('a1', 'assistant', 'Gateway is healthy.'),
    makeHandoff('h2', 'Builder', 'Jaeger', 'Started frontend build'),
    makeHandoff('h3', 'Jaeger', 'Builder', 'Run unit tests next'),
    makeChat('u2', 'user', 'Also ask Mac App and Design'),
    makeHandoff('h4', 'Mac App', 'Jaeger', 'WKWebView bridge ready'),
    makeHandoff('h5', 'Design', 'Jaeger', 'Tokens verified'),
    makeHandoff('h6', 'Mac App', 'Jaeger', 'Screenshot captured'),
  ];

  const segs = groupTranscriptRows(rows);
  assert.equal(segs.length, 6);
  assert.equal(segs[0].kind, 'row');
  assert.equal(segs[1].kind, 'handoff-single');
  if (segs[1].kind === 'handoff-single') {
    assert.equal(formatSingleHandoffLabel(segs[1].entry), 'Message from Gateway Bot');
  }
  assert.equal(segs[2].kind, 'row');
  assert.equal(segs[3].kind, 'handoff-group');
  if (segs[3].kind === 'handoff-group') {
    assert.equal(segs[3].label, '2 messages with Builder');
    assert.equal(segs[3].botCount, 1);
  }
  assert.equal(segs[5].kind, 'handoff-group');
  if (segs[5].kind === 'handoff-group') {
    assert.equal(segs[5].label, '3 messages with 2 Bots');
    assert.equal(segs[5].botCount, 2);
  }
});

test('classifyMessage recognizes handoff.sent, handoff.result, and from_bot metadata', () => {
  assert.equal(
    classifyMessage({ role: 'assistant', content: 'Dispatched check', metadata: { source: 'handoff.sent', from_bot: 'Jaeger', to_bot: 'Researcher' } }),
    'handoff',
  );
  assert.equal(
    classifyMessage({ role: 'assistant', content: 'Done', metadata: { source: 'handoff.result', handoff_id: 'hf_123' } }),
    'handoff',
  );
});

test('selectActiveSubagents and summarizeWorkingPill derive live working status cleanly', () => {
  const nowMs = 1734620100000;
  const runs: SubagentRun[] = [
    {
      agentId: 'sub_1',
      role: 'researcher',
      title: 'Researcher',
      status: 'running',
      steps: 3,
      startedAt: 1734620025, // Unix seconds -> 75s ago
      finishedAt: null,
      controlRevision: 1,
      controlState: 'running',
      deliveryIncomplete: false,
      progress: [{ event: 'tool.start', tool: 'web_search' }],
      canStop: true,
    },
    {
      agentId: 'sub_done',
      role: 'builder',
      title: 'Builder',
      status: 'completed',
      steps: 5,
      startedAt: 1734619900,
      finishedAt: 1734620000,
      controlRevision: 2,
      controlState: 'idle',
      deliveryIncomplete: false,
      progress: [],
      canStop: false,
    },
  ];

  const active = selectActiveSubagents(runs);
  assert.equal(active.length, 1);
  assert.equal(formatElapsed(1734620025, nowMs), '1m 15s');

  const single = summarizeWorkingPill(active, nowMs);
  assert.ok(single);
  assert.equal(single.headline, 'Researcher is working');
  assert.equal(single.detail, 'tool.start: web_search · 1m 15s');

  const multi = summarizeWorkingPill([
    active[0],
    { ...active[0], agentId: 'sub_2', role: 'gateway Bot', title: 'Gateway Bot', progress: [], steps: 2 },
  ], nowMs);
  assert.ok(multi);
  assert.equal(multi.headline, '2 tasks running');
  assert.equal(multi.detail, 'Researcher, Gateway Bot');
});

test('switching chats scopes jobs while sidebar tracks the agent across chats', () => {
  const job: SubagentRun = { agentId:'sub_ops_1', role:'ops', title:'Review', status:'running', steps:1,
    startedAt:1, finishedAt:null, controlRevision:1, controlState:'running', deliveryIncomplete:false,
    progress:[], originSession:'group', directSession:'direct' };
  const jobs = selectActiveSubagents([job, {...job,agentId:'sub_ops_2'}, {...job, finishedAt:2},
    ...['paused','unknown','idle','queued'].map(status => ({...job,status}))]);
  assert.equal(jobs.length,2);
  assert.ok(workerKeys(jobs).has('ops'));
  assert.equal(sessionWorkers(jobs,'other').length,0);
  assert.equal(sessionWorkers(jobs,null).length,0);
  assert.equal(sessionWorkers(jobs,'direct').length,2);
  const pill = summarizeWorkingPill(sessionWorkers(jobs,'group'));
  assert.equal(pill?.headline,'2 tasks running');
  assert.equal(pill?.detail,'Ops');
});
