import test from 'node:test';
import assert from 'node:assert/strict';
import {
  classifyMessage,
  hasLegacyTelemetryDump,
  isJobSessionId,
  summarizeAlertPill,
  summarizeHandoffPill,
} from './routine-filter.ts';
import { emptyState, reduce } from './state.ts';

test('classifyMessage isolates all gateway system sources from main chat', () => {
  for (const source of ['autonomous_briefing', 'agent_to_agent', 'bot_dm', 'delegate_task', 'subagent_handoff']) {
    assert.equal(
      classifyMessage({ role: 'assistant', content: 'Internal run output', metadata: { source } }),
      'system',
      'expected system classification for ' + source,
    );
  }
});

test('classifyMessage isolates sess_job_* sessions and background_session_id rows', () => {
  assert.equal(isJobSessionId('sess_job_nightly_health'), true);
  assert.equal(isJobSessionId('sess_main_123'), false);
  assert.equal(
    classifyMessage({ role: 'assistant', content: 'Routine complete', sessionId: 'sess_job_42' }),
    'system',
  );
  assert.equal(
    classifyMessage({ role: 'assistant', content: 'Done', metadata: { background_session_id: 'bg_99' } }),
    'system',
  );
});

test('classifyMessage detects legacy telemetry dumps without metadata while keeping normal prose', () => {
  assert.equal(hasLegacyTelemetryDump('Routing latency of 42ms; gateway_health ok; NOT MEASURABLE'), true);
  assert.equal(hasLegacyTelemetryDump('model_risk_cards: []\nself_health: ok\ndroid_status: idle\nmode: local'), true);
  assert.equal(
    classifyMessage({ role: 'assistant', content: 'Carried-forward health check: all green' }),
    'system',
  );
  assert.equal(
    classifyMessage({ role: 'assistant', content: 'Sure! Here is a summary of your calendar for tomorrow morning.' }),
    'chat',
  );
  assert.equal(
    classifyMessage({ role: 'user', content: 'Why did gateway_health report an error?' }),
    'chat',
  );
});

test('classifyMessage preserves routine alerts and inter-agent handoffs as compact pills', () => {
  const alertMeta = { source: 'autonomous_briefing', alert: true, status: 'failed', title: 'Morning backup' };
  assert.equal(classifyMessage({ role: 'assistant', content: 'Disk full on /Volumes/NAS\nRetry required', metadata: alertMeta }), 'alert');
  const alertPill = summarizeAlertPill('Disk full on /Volumes/NAS\nRetry required', alertMeta);
  assert.equal(alertPill.status, 'failed');
  assert.equal(alertPill.title, 'Morning backup');

  const handoffMeta = { source: 'agent_to_agent', caller: 'ARES', recipient: 'Jaeger', status: 'completed', title: 'Synced specs' };
  assert.equal(classifyMessage({ role: 'assistant', content: 'Synced specs', metadata: handoffMeta }), 'handoff');
  const hp = summarizeHandoffPill('Synced specs', handoffMeta);
  assert.equal(hp.caller, 'ARES');
  assert.equal(hp.recipient, 'Jaeger');
});

test('chat reducer preserves metadata, filters routine dumps into systemEvents, and captures scheduled.result', () => {
  let state = emptyState();
  state = reduce(state, { type: 'session.selected', sessionId: 'sess_main' });
  state = reduce(state, {
    type: 'history',
    messages: [
      { id: '1', role: 'user', content: 'Hello Jaeger', createdAt: 1000, metadata: { request_id: 'r1' } },
      { id: '2', role: 'assistant', content: 'Routing latency of 12ms; NOT MEASURABLE', createdAt: 2000 },
      { id: '3', role: 'assistant', content: 'Autonomous briefing payload', createdAt: 3000, metadata: { source: 'autonomous_briefing' } },
      { id: '4', role: 'assistant', content: 'Hi Matthew! How can I help?', createdAt: 4000, metadata: { model: 'mimo-v2.6:9b' } },
      { id: '5', role: 'assistant', content: 'Approval needed for backup', createdAt: 5000, metadata: { source: 'autonomous_briefing', alert: true, title: 'Backup' } },
    ],
  });

  // Main chat shows user message, normal assistant reply, and the compact alert pill (0 raw telemetry dumps)
  assert.equal(state.rows.length, 3);
  assert.deepEqual(state.rows.map((r) => r.id), ['1', '4', '5']);
  const userRow = state.rows[0];
  assert.equal(userRow.kind, 'message');
  if (userRow.kind === 'message') {
    assert.deepEqual(userRow.metadata, { request_id: 'r1' });
  }
  const alertRow = state.rows[2];
  assert.equal(alertRow.kind, 'message');
  if (alertRow.kind === 'message') {
    assert.equal(alertRow.classification, 'alert');
  }

  // System dumps and alert routed into systemEvents (Activity/Routines)
  assert.equal(state.systemEvents.length, 3);
  assert.deepEqual(state.systemEvents.map((e) => e.id), ['2', '3', '5']);

  // scheduled.result event lands in systemEvents, never in chat rows
  state = reduce(state, { type: 'scheduled.result', summary: 'Nightly index refreshed', payload: { job: 'index' } });
  assert.equal(state.rows.length, 3);
  assert.equal(state.systemEvents.length, 4);
  assert.equal(state.systemEvents[3].source, 'scheduled.result');
});

