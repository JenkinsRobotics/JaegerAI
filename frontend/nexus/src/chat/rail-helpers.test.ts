import { test } from 'node:test';
import assert from 'node:assert/strict';
import {
  railActivity,
  isHistoricalGroup,
  ageBucket,
  filterSessions,
  isFiltering,
  chatCountLabel,
  agentTag,
  machineLabel,
  NO_FILTER,
  AGE_BUCKET_LABELS,
  classifySessionRunBucket,
  partitionSessionsByRunState,
  partitionIdleByAge,
  groupPastSessionsAntigravity,
  isCanonicalBotSessionId,
  isLegacyPhoneHomeSessionId,
  partitionPersistentHome,
  groupSessionsByAgent,
  formatWorktreeChip,
} from './rail-helpers.ts';

// Local noon on a fixed day, and the local start of that day, so the tests do not depend on the clock.
const NOW = new Date(2026, 11, 14, 12, 0, 0).getTime();
const START_OF_TODAY = new Date(2026, 11, 14, 0, 0, 0).getTime();
const YESTERDAY = new Date(2026, 11, 13, 23, 30).getTime();
const OLD = new Date(2026, 11, 1, 9, 0, 0).getTime();

const S = (id: string, title: string, updatedAt: number) => ({ sessionId: id, title, updatedAt });
const SESSIONS = [
  S('a', 'Untitled chat', NOW - 5 * 60_000),
  S('b', 'Peer review', YESTERDAY),
  S('c', 'Fix the rail', OLD),
  S('d', 'Untitled chat', START_OF_TODAY),
];

test('age bucket sorts a time by local calendar day, not by 24h distance', () => {
  assert.equal(ageBucket(NOW, NOW), 'today');
  assert.equal(ageBucket(START_OF_TODAY, NOW), 'today'); // 00:00 today is still today, though 12h old
  assert.equal(ageBucket(YESTERDAY, NOW), 'yesterday'); // 23:30 yesterday is yesterday, though 12.5h old
  assert.equal(ageBucket(OLD, NOW), 'older');
  assert.equal(ageBucket(new Date(2026, 11, 13, 0, 0, 5).getTime(), NOW), 'yesterday');
  assert.equal(ageBucket(NOW + 60_000, NOW), 'today'); // clock skew: a little in the future is today
  assert.equal(ageBucket(new Date(2025, 11, 14).getTime(), NOW), 'older'); // same date last year
});

test('age bucket uses the day boundaries, so the day before today is never "older"', () => {
  const lateYesterday = new Date(2026, 11, 13, 23, 59, 59).getTime();
  const earlyYesterday = new Date(2026, 11, 13, 0, 0, 0).getTime();
  assert.equal(ageBucket(lateYesterday, NOW), 'yesterday');
  assert.equal(ageBucket(earlyYesterday, new Date(2026, 11, 14, 0, 0, 1).getTime()), 'yesterday');
});

test('the All bucket keeps every conversation in its order', () => {
  assert.deepEqual(filterSessions(SESSIONS, NO_FILTER, NOW), SESSIONS);
  assert.equal(isFiltering(NO_FILTER), false);
});

test('each age bucket keeps only its own conversations', () => {
  const ids = (bucket: 'today' | 'yesterday' | 'older') => filterSessions(SESSIONS, { bucket, query: '' }, NOW).map((s) => s.sessionId);
  assert.deepEqual(ids('today'), ['a', 'd']);
  assert.deepEqual(ids('yesterday'), ['b']);
  assert.deepEqual(ids('older'), ['c']);
  for (const k of Object.keys(AGE_BUCKET_LABELS) as ('all' | 'today' | 'yesterday' | 'older')[]) {
    assert.ok(['All', 'Today', 'Yesterday', 'Older'].includes(AGE_BUCKET_LABELS[k]));
  }
});

test('title search is a case-insensitive substring of the title, untitled conversations included', () => {
  const q = (query: string) => filterSessions(SESSIONS, { bucket: 'all', query }, NOW).map((s) => s.sessionId);
  assert.deepEqual(q('peer'), ['b']);
  assert.deepEqual(q('  REVIEW  '), ['b']);
  assert.deepEqual(q('untitled'), ['a', 'd']);
  assert.deepEqual(q('chat'), ['a', 'd']);
  assert.deepEqual(q('nothing matches'), []);
  assert.deepEqual(q('   '), ['a', 'b', 'c', 'd']);
  assert.equal(isFiltering({ bucket: 'all', query: 'x' }), true);
  assert.equal(isFiltering({ bucket: 'older', query: '' }), true);
});

test('a blank title reads as "Untitled" for the search', () => {
  const blank = [{ sessionId: 'z', title: '', updatedAt: NOW }];
  assert.deepEqual(filterSessions(blank, { bucket: 'all', query: 'untitled' }, NOW), blank);
  assert.deepEqual(filterSessions(blank, { bucket: 'all', query: 'peer' }, NOW), []);
});

test('the age bucket and the search combine as AND', () => {
  const both = filterSessions(SESSIONS, { bucket: 'today', query: 'untitled' }, NOW).map((s) => s.sessionId);
  assert.deepEqual(both, ['a', 'd']);
  assert.deepEqual(filterSessions(SESSIONS, { bucket: 'older', query: 'untitled' }, NOW), []);
  assert.deepEqual(filterSessions(SESSIONS, { bucket: 'yesterday', query: 'peer' }, NOW).map((s) => s.sessionId), ['b']);
});

test('chat count reads as a sentence', () => {
  assert.equal(chatCountLabel(0), 'No chats');
  assert.equal(chatCountLabel(1), '1 chat');
  assert.equal(chatCountLabel(9), '9 chats');
});

test('agent tag is the first three letters, uppercased', () => {
  assert.equal(agentTag('Jaeger'), 'JAE');
  assert.equal(agentTag('al'), 'AL');
  assert.equal(agentTag(''), 'JAE');
});

test('the machine is Connected only while the socket is open', () => {
  assert.equal(machineLabel('open'), 'Connected');
  for (const s of ['unknown', 'connecting', 'closed']) assert.equal(machineLabel(s), 'Offline');
});

test('classifySessionRunBucket prioritizes needs_input > running > idle', () => {
  const needsInputIds = new Set(['s1']);
  const runningIds = new Set(['s1', 's2']);
  assert.equal(classifySessionRunBucket({ sessionId: 's1', status: 'running' }, { needsInputIds, runningIds }), 'needs_input');
  assert.equal(classifySessionRunBucket({ sessionId: 's2', status: 'idle' }, { needsInputIds, runningIds }), 'running');
  assert.equal(classifySessionRunBucket({ sessionId: 's3', status: 'waiting_approval' }), 'needs_input');
  assert.equal(classifySessionRunBucket({ sessionId: 's4', status: 'streaming' }), 'running');
  assert.equal(classifySessionRunBucket({ sessionId: 's5', status: 'idle' }), 'idle');
});

test('partitionSessionsByRunState splits sessions into needsInput, running, and idle while preserving order', () => {
  const list = [
    { sessionId: 'a', status: 'idle' },
    { sessionId: 'b', status: 'running' },
    { sessionId: 'c', status: 'needs_input' },
    { sessionId: 'd', status: 'idle' },
  ];
  const parts = partitionSessionsByRunState(list, { needsInputIds: new Set(['d']) });
  assert.deepEqual(parts.needsInput.map((s) => s.sessionId), ['c', 'd']);
  assert.deepEqual(parts.running.map((s) => s.sessionId), ['b']);
  assert.deepEqual(parts.idle.map((s) => s.sessionId), ['a']);
});

test('partitionIdleByAge keeps all sessions in recent when idleHideHours <= 0', () => {
  const list = [
    { sessionId: 'fresh', updatedAt: NOW - 1000 },
    { sessionId: 'ancient', updatedAt: NOW - 100 * 3600_000 },
  ];
  const zero = partitionIdleByAge(list, 0, null, NOW);
  assert.deepEqual(zero.recent.map((s) => s.sessionId), ['fresh', 'ancient']);
  assert.deepEqual(zero.older, []);

  const neg = partitionIdleByAge(list, -5, null, NOW);
  assert.deepEqual(neg.recent.map((s) => s.sessionId), ['fresh', 'ancient']);
  assert.deepEqual(neg.older, []);
});

test('partitionIdleByAge keeps pinned, dispatcher, selected, and within-threshold sessions in recent', () => {
  const hour = 3600_000;
  const list = [
    { sessionId: 'recent', updatedAt: NOW - 2 * hour },
    { sessionId: 'boundary', updatedAt: NOW - 24 * hour }, // exact boundary stays in recent
    { sessionId: 'old-normal', updatedAt: NOW - 25 * hour },
    { sessionId: 'old-pinned', updatedAt: NOW - 72 * hour, pinned: true },
    { sessionId: 'old-dispatcher', updatedAt: NOW - 96 * hour, isDispatcher: true },
    { sessionId: 'old-selected', updatedAt: NOW - 48 * hour },
    { sessionId: 'old-second', updatedAt: NOW - 30 * hour },
  ];
  const { recent, older } = partitionIdleByAge(list, 24, 'old-selected', NOW);
  assert.deepEqual(
    recent.map((s) => s.sessionId),
    ['recent', 'boundary', 'old-pinned', 'old-dispatcher', 'old-selected'],
  );
  assert.deepEqual(
    older.map((s) => s.sessionId),
    ['old-normal', 'old-second'],
  );
});

test('groupSessionsByAgent normalizes agentId and defaults missing/empty to primaryAgentId or jaeger', () => {
  const list = [
    { sessionId: 's1' },
    { sessionId: 's2', agentId: null },
    { sessionId: 's3', agentId: '   ' },
    { sessionId: 's4', agentId: 'Researcher' },
    { sessionId: 's5', agentId: '  researcher  ' },
    { sessionId: 's6', agentId: 'coder' },
  ];
  const grouped = groupSessionsByAgent(list);
  assert.deepEqual(grouped.get('jaeger')?.map((s) => s.sessionId), ['s1', 's2', 's3']);
  assert.deepEqual(grouped.get('researcher')?.map((s) => s.sessionId), ['s4', 's5']);
  assert.deepEqual(grouped.get('coder')?.map((s) => s.sessionId), ['s6']);

  const customPrimary = groupSessionsByAgent(list, '  Dispatcher  ');
  assert.deepEqual(customPrimary.get('dispatcher')?.map((s) => s.sessionId), ['s1', 's2', 's3']);
});

test('formatWorktreeChip strips paths, trims, returns null on empty, and truncates cleanly', () => {
  assert.equal(formatWorktreeChip(undefined), null);
  assert.equal(formatWorktreeChip(null), null);
  assert.equal(formatWorktreeChip(''), null);
  assert.equal(formatWorktreeChip('   ///  '), null);
  assert.equal(formatWorktreeChip('feat/auth-flow'), 'auth-flow');
  assert.equal(formatWorktreeChip('/Users/dev/worktrees/fix-rail/'), 'fix-rail');
  assert.equal(formatWorktreeChip('C:\\repo\\worktrees\\win-branch\\'), 'win-branch');
  assert.equal(formatWorktreeChip('  short-branch  '), 'short-branch');

  const exact22 = '1234567890123456789012';
  assert.equal(formatWorktreeChip(exact22), exact22);

  const long25 = 'merge_antigravity_sessions';
  const formatted = formatWorktreeChip(`/tmp/wt/${long25}`);
  assert.equal(formatted, 'merge_antigravity_ses…');
  assert.equal(formatted?.length, 22);
});

test('partitionPersistentHome separates agent home chats from child chats to match Hermes iOS', () => {
  const primaryList = [
    { sessionId: 'sess_f6da926e11c2', title: 'Who are you', isDispatcher: true, isHome: true },
    { sessionId: 'sess_c1', title: 'Child one' },
    { sessionId: 'sess_c2', title: 'Child two' },
  ];
  const primary = partitionPersistentHome(primaryList, 'jaeger', true);
  assert.equal(primary.persistent?.sessionId, 'sess_f6da926e11c2');
  assert.deepEqual(primary.children.map((s) => s.sessionId), ['sess_c1', 'sess_c2']);

  const peerList = [
    { sessionId: 'sess_phone_home_robotics_architect', title: 'Bot Chat', isHome: true },
    { sessionId: 'sess_r1', title: 'Actuator sizing' },
  ];
  const peer = partitionPersistentHome(peerList, 'robotics_architect', false);
  assert.equal(peer.persistent?.sessionId, 'sess_phone_home_robotics_architect');
  assert.deepEqual(peer.children.map((s) => s.sessionId), ['sess_r1']);

  const emptyPeer = partitionPersistentHome(
    [{ sessionId: 'sess_phone_home_robotics_architect', title: 'Bot Chat' }],
    'robotics_architect',
    false,
  );
  assert.equal(emptyPeer.persistent?.sessionId, 'sess_phone_home_robotics_architect');
  assert.deepEqual(emptyPeer.children, []);
});

test('F-018 partitionPersistentHome prefers canonical sess_bot_<id> (and recreated suffix) while linking legacy sess_phone_home_<id>', () => {
  assert.equal(isCanonicalBotSessionId('sess_bot_systems_principal', 'systems_principal'), true);
  assert.equal(isCanonicalBotSessionId('sess_bot_systems_principal_1735000000000000', 'systems_principal'), true);
  assert.equal(isCanonicalBotSessionId('sess_bot_systems_principal_other', 'systems_principal'), false);
  assert.equal(isLegacyPhoneHomeSessionId('sess_phone_home_systems_principal', 'systems_principal'), true);

  const list = [
    { sessionId: 'sess_phone_home_systems_principal', title: 'Legacy Phone', isHome: true },
    { sessionId: 'sess_bot_systems_principal', title: 'Systems Principal', isHome: true },
    { sessionId: 'sess_child_1', title: 'Audit run' },
  ];
  const res = partitionPersistentHome(list, 'systems_principal', false);
  assert.equal(res.persistent?.sessionId, 'sess_bot_systems_principal');
  assert.equal(res.legacyHome?.sessionId, 'sess_phone_home_systems_principal');
  assert.deepEqual(res.children.map((s) => s.sessionId), ['sess_child_1']);
});

test('groupPastSessionsAntigravity splits sessions into Running, Needs approval, Recent, and Idle buckets', () => {
  const now = 1_700_000_000_000;
  const hour = 3600_000;
  const sessions = [
    { sessionId: 's_run', title: 'Building', updatedAt: now - 1000 },
    { sessionId: 's_app', title: 'Approve deploy', updatedAt: now - 2000 },
    { sessionId: 's_rec', title: 'Recent chat', updatedAt: now - 2 * hour },
    { sessionId: 's_old', title: 'Old chat', updatedAt: now - 48 * hour },
  ];
  const grouped = groupPastSessionsAntigravity(sessions, {
    runningIds: new Set(['s_run']),
    needsApprovalIds: new Set(['s_app']),
    idleHideHours: 24,
    selectedId: null,
    now,
  });
  assert.deepEqual(grouped.running.map((s) => s.sessionId), ['s_run']);
  assert.deepEqual(grouped.needsApproval.map((s) => s.sessionId), ['s_app']);
  assert.deepEqual(grouped.recent.map((s) => s.sessionId), ['s_rec']);
  assert.deepEqual(grouped.idle.map((s) => s.sessionId), ['s_old']);
});

test('sidebar follows the executing chat after switching, then clears it', () => {
  const sessions = [{sessionId:'a'}, {sessionId:'b'}];
  const buckets = (runs: {session_id:string;status:string}[], current='b', pending=false) => {
    const ids = railActivity(runs, [], current, pending, null, false);
    return partitionSessionsByRunState(sessions, {runningIds:ids.runningSessionIds, needsInputIds:ids.needsInputSessionIds});
  };
  assert.deepEqual(buckets([]).idle, sessions);
  assert.deepEqual(buckets([], 'a', true).running, [sessions[0]]);
  assert.deepEqual(buckets([{session_id:'a',status:'running'}]).running,[sessions[0]]);
  assert.deepEqual(buckets([{session_id:'a',status:'waiting_approval'}]).needsInput,[sessions[0]]);
  assert.deepEqual(buckets([]).idle, sessions);
});
test('subagent work does not light up an unrelated selected chat', () => {
  const ids = railActivity([], [{originSession:'a',status:'running'}], 'b', false, 'idle', false);
  assert.deepEqual([...ids.runningSessionIds], ['a']);
});

test('former Everybody history stays older without hiding pinned or smaller groups', () => {
  const old = { title: 'Everybody', memberCount: 6 };
  assert.equal(isHistoricalGroup(old, false), true);
  assert.equal(isHistoricalGroup(old, true), false);
  assert.equal(isHistoricalGroup({ ...old, memberCount: 2 }, false), false);
});
test('both active homes survive a switch; approval wins and completion clears', () => {
  const a = { sessionId: 'sess_jaeger_chat' };
  const b = { sessionId: 'sess_bot_alpha' };
  const runs = [a, b].map(({sessionId}) => ({session_id: sessionId, status: 'tool_use'}));
  const ids = railActivity(runs, [], b.sessionId, true, 'thinking', true);
  const activity = { runningIds: ids.runningSessionIds, needsInputIds: ids.needsInputSessionIds };
  assert.deepEqual([...ids.runningSessionIds], [a.sessionId]);
  const rows = [...partitionPersistentHome([a], 'ares', true, activity).children,
    ...partitionPersistentHome([b], 'alpha', false, activity).children];
  assert.deepEqual(partitionSessionsByRunState(rows, activity), {running:[a], needsInput:[b], idle:[]});
  assert.deepEqual(partitionPersistentHome([b], 'alpha', false, {}).children, []);
});
