import test from 'node:test';
import assert from 'node:assert/strict';
import { buildContextActions } from './roster-context-model.ts';
import {
  archiveSession,
  onArchiveChange,
  unarchiveSession,
  buildAssignmentsUrl,
  getAssignmentHistory,
  listAssignments,
  pinSession,
  retireSession,
} from '../../gateway/rosterClient.ts';

test('Context menu exposes pin/unpin, open chat, see work, retire, archive with Lead protections', () => {
  const teammateActions = buildContextActions({
    kind: 'teammate',
    id: 'alpha',
    label: 'Alpha',
    sessionId: 'sess_bot_alpha',
    assignmentId: 'asg-1',
    runId: null,
    agentId: 'alpha',
    pinned: false,
  });
  assert.deepEqual(
    teammateActions.map((a) => [a.id, a.label, a.disabled]),
    [
      ['pin', 'Pin', false],
      ['open_chat', 'Open chat', false],
      ['see_work', 'See work', false],
      ['retire', 'Retire', false],
      ['archive', 'Archive', false],
    ],
  );

  const pinnedArchived = buildContextActions({
    kind: 'thread',
    id: 's1',
    label: 'Old thread',
    sessionId: 's1',
    assignmentId: null,
    runId: null,
    agentId: 'alpha',
    pinned: true,
    archived: true,
  });
  assert.equal(pinnedArchived.find((a) => a.id === 'pin')?.label, 'Unpin');
  assert.equal(pinnedArchived.find((a) => a.id === 'archive')?.label, 'Unarchive');

  // Lead is always pinned on top and cannot be retired/archived from the roster.
  const leadActions = buildContextActions({
    kind: 'lead',
    id: 'jaeger',
    label: 'Ares',
    sessionId: 'sess_jaeger_chat',
    assignmentId: null,
    runId: null,
    agentId: 'jaeger',
    pinned: true,
  });
  assert.deepEqual(leadActions.map((a) => a.id), ['open_chat', 'see_work']);
});

test('rosterClient parses C assignments contract and degrades gracefully on 404', async () => {
  assert.equal(
    buildAssignmentsUrl({ agentId: 'alpha', projectId: 'jaeger', state: 'running' }),
    '/v1/assignments?agent_id=alpha&state=running&project_id=jaeger',
  );

  const okFetch = (async (url: string) => {
    if (url.startsWith('/v1/assignments/asg-1/history')) {
      return new Response(
        JSON.stringify({
          steps: [{ step_id: 'st-1', title: 'Audit', state: 'failed' }],
          tool_calls: [{ call_id: 'tc-1', tool: 'read', file: 'a.ts', ok: false }],
          output: 'Failed check',
          failure_reason: 'Exit 1',
        }),
        { status: 200, headers: { 'Content-Type': 'application/json' } },
      );
    }
    return new Response(
      JSON.stringify({
        assignments: [
          {
            assignment_id: 'asg-1',
            agent_id: 'alpha',
            session_id: 'sess_bot_alpha',
            parent_agent_id: 'jaeger',
            project_id: 'jaeger',
            title: 'Roster audit',
            state: 'failed',
            role_preset: 'review',
            batch_id: null,
            updated_at: 1767100000,
            evidence_summary: '',
            failure_reason: 'Exit 1',
          },
        ],
      }),
      { status: 200, headers: { 'Content-Type': 'application/json' } },
    );
  }) as unknown as typeof fetch;

  const list = await listAssignments({ projectId: 'jaeger' }, okFetch);
  assert.equal(list?.length, 1);
  assert.equal(list?.[0].assignmentId, 'asg-1');
  assert.equal(list?.[0].parentAgentId, 'jaeger');
  assert.equal(list?.[0].failureReason, 'Exit 1');

  const hist = await getAssignmentHistory('asg-1', okFetch);
  assert.equal(hist?.failureReason, 'Exit 1');
  assert.equal(hist?.steps.length, 1);
  assert.equal(hist?.toolCalls.length, 1);

  const missingFetch = (async () => new Response(JSON.stringify({ error: 'Not found' }), { status: 404 })) as unknown as typeof fetch;
  assert.equal(await listAssignments(undefined, missingFetch), null);
  assert.equal(await getAssignmentHistory('asg-1', missingFetch), null);
  const retRes = await retireSession('s1', missingFetch);
  assert.equal(retRes.ok, false);
  if (!retRes.ok) assert.equal(retRes.unavailable, true);
  const archRes = await archiveSession('s1', missingFetch);
  assert.equal(archRes.ok, false);
  if (!archRes.ok) assert.equal(archRes.unavailable, true);
  const pinRes = await pinSession('s1', true, missingFetch);
  assert.equal(pinRes.ok, false);
});

test('only successful archive changes refresh open panes and the archive', async () => {
  const updates:string[] = [];
  const stop = onArchiveChange((id, archived) => updates.push(id + ':' + archived));
  const success = async () => Response.json({ok:true});
  try {
    await archiveSession('room', async () => Response.json({ok:false}, {status:403}));
    await archiveSession('room', success);
    await unarchiveSession('room', success);
  } finally {
    stop();
  }
  await archiveSession('other', success);
  assert.deepEqual(updates, ['room:true','room:false']);
});
