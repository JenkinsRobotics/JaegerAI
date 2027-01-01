import test from 'node:test';
import assert from 'node:assert/strict';
import {
  buildChatRoster, inboxRows,
  footerCount,
  pickStartupSession,
  PRIMARY_AGENT_ID,
  resolveSuccessor,
  statusFromAssignmentState,
} from './roster-model.ts';
import type { NavigationAgent, SubagentRun } from '../../gateway/types.ts';
import type { AssignmentSummary, RosterSessionSummary } from '../../gateway/rosterTypes.ts';
import type { LiveWorkSnapshot } from '../../work/liveWorkContract.ts';

const NOW = 1_767_100_000_000;

function makeSession(overrides: Partial<RosterSessionSummary> & { sessionId: string }): RosterSessionSummary {
  return {
    title: 'Untitled',
    updatedAt: NOW - 60_000,
    ...overrides,
  };
}

test('Lead has no forced pin and Team holds Teammates with nested Workers', () => {
  const agents: NavigationAgent[] = [
    { id: 'alpha', name: 'Alpha', role: 'Research', kind: 'agent' },
    { id: 'rivet', name: 'Rivet', role: 'Builder', kind: 'agent' },
  ];
  const sessions: RosterSessionSummary[] = [
    makeSession({ sessionId: 'sess_jaeger_chat', title: 'Ares', isDispatcher: true, updatedAt: NOW }),
    makeSession({ sessionId: 'sess_bot_alpha', agentId: 'alpha', title: 'Alpha', isHome: true, updatedAt: NOW - 120_000 }),
    makeSession({ sessionId: 'sess_group_1', title: 'Duo UI Architecture War Room', isGroup: true, agentIds: ['jaeger', 'alpha'], updatedAt: NOW - 30_000 }),
  ];
  const workers: SubagentRun[] = [
    {
      agentId: 'sub_alpha_1a2b',
      role: 'alpha',
      title: 'Audit roster CSS',
      status: 'running',
      startedAt: NOW - 10_000,
      originSession: 'sess_bot_alpha',
      steps: 2,
      finishedAt: null,
      controlRevision: 0,
      controlState: 'running',
      deliveryIncomplete: false,
      progress: [],
      canStop: true,
    },
  ];
  const roster = buildChatRoster({ sessions, agents, workers, primaryName: 'Ares', now: NOW });

  assert.equal(roster.lead.id, PRIMARY_AGENT_ID);
  assert.equal(roster.lead.isLead, true);
  assert.equal(roster.lead.pinned, false);
  assert.equal(roster.lead.level, 'lead');
  assert.equal(roster.groups.length, 1);
  assert.equal(roster.groups[0].title, 'Duo UI Architecture War Room');
  assert.equal(roster.team.length, 2);
  const alpha = roster.team.find((t) => t.id === 'alpha')!;
  const rivet = roster.team.find((t) => t.id === 'rivet')!;
  assert.equal(alpha.workers.length, 1);
  assert.equal(alpha.workers[0].title, 'Audit roster CSS');
  assert.equal(alpha.workers[0].status, 'working');
  assert.equal(alpha.expandable, true);
  assert.equal(rivet.workers.length, 0);
  assert.equal(rivet.expandable, false, 'no empty placeholders for agents with no threads/workers');
});

test('Active section is ordered needs-you > running > recent, hides when empty, and filters by project', () => {
  const sessions: RosterSessionSummary[] = [
    makeSession({ sessionId: 'sess_jaeger_chat', title: 'Ares', isDispatcher: true, updatedAt: NOW - 1000 }),
    makeSession({ sessionId: 'sess_recent', agentId: 'alpha', title: 'Recent note', workspace: 'proj-b', updatedAt: NOW - 5_000 }),
  ];
  const assignments: AssignmentSummary[] = [
    {
      assignmentId: 'asg-run',
      agentId: 'alpha',
      sessionId: 'sess_bot_alpha',
      parentAgentId: 'alpha',
      projectId: 'proj-a',
      title: 'Running task',
      state: 'running',
      rolePreset: 'research',
      batchId: null,
      updatedAt: NOW - 2_000,
      evidenceSummary: '',
      failureReason: null,
    },
    {
      assignmentId: 'asg-wait',
      agentId: 'rivet',
      sessionId: 'sess_bot_rivet',
      parentAgentId: 'rivet',
      projectId: 'proj-a',
      title: 'Needs approval',
      state: 'waiting',
      rolePreset: 'review',
      batchId: null,
      updatedAt: NOW - 9_000,
      evidenceSummary: '',
      failureReason: null,
    },
  ];
  const rosterAll = buildChatRoster({ sessions, agents: [], assignments, now: NOW });
  assert.deepEqual(
    rosterAll.active.map((i) => i.priority),
    ['needs_you', 'running', 'recent'],
  );
  assert.deepEqual(rosterAll.projects, ['proj-a', 'proj-b']);

  const rosterProjA = buildChatRoster({ sessions, agents: [], assignments, projectFilter: 'proj-a', now: NOW });
  assert.equal(rosterProjA.active.length, 2);
  assert.ok(rosterProjA.active.every((i) => i.projectId === 'proj-a'));

  const rosterEmpty = buildChatRoster({
    sessions: [makeSession({ sessionId: 'sess_jaeger_chat', title: 'Ares', isDispatcher: true, updatedAt: NOW - 48 * 3600_000 })],
    agents: [],
    assignments: [],
    now: NOW,
  });
  assert.equal(rosterEmpty.active.length, 0);
});

test('Status derives strictly from real assignment state, never animation or selection', () => {
  assert.equal(statusFromAssignmentState('waiting'), 'waiting_on_you');
  assert.equal(statusFromAssignmentState('blocked'), 'waiting_on_you');
  assert.equal(statusFromAssignmentState('running'), 'working');
  assert.equal(statusFromAssignmentState('verifying'), 'working');
  assert.equal(statusFromAssignmentState('failed'), 'stalled');
  assert.equal(statusFromAssignmentState('stalled'), 'stalled');
  assert.equal(statusFromAssignmentState('completed'), 'idle');

  const roster = buildChatRoster({
    sessions: [makeSession({ sessionId: 'sess_jaeger_chat', title: 'Ares', isDispatcher: true, updatedAt: NOW - 60_000 })],
    agents: [],
    selectedId: 'sess_jaeger_chat',
    now: NOW,
  });
  assert.equal(roster.lead.selected, true);
  assert.equal(roster.lead.live.status, 'idle');
});

test('Inactive lifecycles move to footer and pickStartupSession / resolveSuccessor follow active chain', () => {
  const sessions: RosterSessionSummary[] = [
    makeSession({ sessionId: 's_old', lifecycle: 'ended', successorSessionId: 's_new', isDispatcher: true, updatedAt: NOW - 5000 }),
    makeSession({ sessionId: 's_ret', lifecycle: 'retired', updatedAt: NOW - 4000 }),
    makeSession({ sessionId: 's_arch', archived: true, lifecycle: 'archived', updatedAt: NOW - 3000 }),
    makeSession({ sessionId: 's_new', lifecycle: 'active', isDispatcher: true, updatedAt: NOW - 1000 }),
  ];
  const roster = buildChatRoster({ sessions, agents: [], now: NOW });
  assert.equal(roster.footer.ended.length, 2);
  assert.equal(roster.footer.archived.length, 1);
  assert.equal(footerCount(roster.footer), 3);
  assert.equal(resolveSuccessor(sessions, 's_old'), 's_new');
  assert.equal(pickStartupSession(sessions, { lastExplicitId: 's_ret' }), 's_new');
});

test('Project filter uses liveWork project_id with fallback to session workspace', () => {
  const liveWork: LiveWorkSnapshot = {
    schema: 'jaeger.work.live.v1',
    cursor: 3,
    generated_at: NOW,
    health: { enabled: true, up: 1, degraded: 0, down: 0, off: 0, unknown: 0, modules: [], open_defect_count: 0 },
    runs: [
      {
        run_id: 'run-1',
        kind: 'subagent',
        agent: 'alpha',
        session_id: 'sess_alpha_1',
        generation: 1,
        status: 'running',
        task: 'Check layout',
        plan_id: 'plan-1',
        step_id: 'step-1',
        current_tool: null,
        started_at: NOW - 1000,
      },
    ],
    plans: [
      { plan_id: 'plan-1', project_id: 'jaeger-ui', title: 'UI Plan', state: 'active', steps: [], done: 0, verified: 0, total: 1 },
    ],
    receipts: [],
  };
  const roster = buildChatRoster({
    sessions: [makeSession({ sessionId: 'sess_alpha_1', agentId: 'alpha', workspace: 'fallback-ws' })],
    agents: [],
    liveWork,
    projectFilter: 'jaeger-ui',
    now: NOW,
  });
  assert.ok(roster.active.some((i) => i.projectId === 'jaeger-ui'));
});

test('archive wins over a stale room listing and restore keeps one group with its members', () => {
  const room = {sessionId:'sess_group_demo', title:'Design', updatedAt:NOW};
  const session = makeSession({...room, isGroup:true, agentIds:['jaeger','alpha']});
  const build = (archived:boolean) => buildChatRoster({
    sessions:[{...session, archived}], agents:[], groups:[room], now:NOW,
  });
  const before = build(true);
  assert.equal(before.groups.length, 0);
  assert.deepEqual(before.footer.archived.map(t => t.sessionId), [room.sessionId]);
  const after = build(false);
  assert.equal(after.footer.archived.length, 0);
  assert.deepEqual(after.groups.map(g => g.memberIds), [session.agentIds]);
});

test('active rows replace generated upload IDs but keep user titles and session IDs', () => {
  const sessions = ['in_15e362b7-1014-4669-ab28-75c0b3a20b60', 'in_progress'].map((title, i) =>
    makeSession({sessionId: `thread-${i}`, title, agentId: PRIMARY_AGENT_ID}));
  const {active} = buildChatRoster({sessions, agents: [], now: NOW});
  assert.equal(active.find(row => row.sessionId === 'thread-0')?.title, 'Attachment chat');
  assert.equal(active.find(row => row.sessionId === 'thread-1')?.title, 'in_progress');
});

test('pins outrank activity across types; unpin restores time order without duplicate homes', () => {
  const sessions = [
    makeSession({sessionId:'sess_jaeger_chat', isDispatcher:true, updatedAt:NOW-500}),
    makeSession({sessionId:'sess_bot_alpha', agentId:'alpha', isHome:true, updatedAt:NOW-200}),
    makeSession({sessionId:'room', isGroup:true, title:'Design', agentIds:['alpha', PRIMARY_AGENT_ID], updatedAt:NOW-300}),
    makeSession({sessionId:'chat', title:'Notes', updatedAt:NOW}),
  ];
  const ids = (agents:string[], groups:string[]) => inboxRows(buildChatRoster({sessions, now:NOW,
    agents:[{id:'alpha',name:'Alpha',kind:'agent',role:'Research'}], pinnedAgentIds:new Set(agents), pinnedGroupIds:new Set(groups)}))
    .map(e => e.kind === 'agent' ? e.row.id : e.row.sessionId);
  assert.deepEqual(ids([],[]), ['chat','alpha','room',PRIMARY_AGENT_ID]);
  assert.deepEqual(ids([PRIMARY_AGENT_ID],[]), [PRIMARY_AGENT_ID,'chat','alpha','room']);
  assert.deepEqual(ids([],['room']), ['room','chat','alpha',PRIMARY_AGENT_ID]);
});
