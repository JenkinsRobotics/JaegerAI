import test from 'node:test';
import assert from 'node:assert/strict';
import { readdirSync, readFileSync } from 'node:fs';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { ROSTER_SECTION_LABELS, ROSTER_STATUS_LABELS } from './roster-model.ts';
import { buildContextActions } from './roster-context-model.ts';

const FORBIDDEN = /\b(subagent|sub-agent|specialist|bot|cockpit|studio)\b/i;

test('Roster status, section, and context action labels contain zero forbidden vocabulary', () => {
  const labels = [
    ...Object.values(ROSTER_STATUS_LABELS),
    ...Object.values(ROSTER_SECTION_LABELS),
    ...buildContextActions({
      kind: 'teammate',
      id: 'alpha',
      label: 'Alpha',
      sessionId: 'sess_1',
      assignmentId: 'asg_1',
      runId: 'run_1',
      agentId: 'alpha',
      pinned: false,
    }).map((a) => a.label),
  ];
  for (const label of labels) {
    assert.equal(FORBIDDEN.test(label), false, 'Forbidden term in roster label: ' + label);
  }
});

test('Roster TSX UI files contain no forbidden visible strings', () => {
  const dir = fileURLToPath(new URL('.', import.meta.url));
  const files = readdirSync(dir).filter((f) => f.endsWith('.tsx') && !f.includes('.test.'));
  for (const file of files) {
    const raw = readFileSync(join(dir, file), 'utf8');
    // Strip comments and import lines so license notices/type imports (e.g. SubagentRun, AetherStudio) don't false-trigger.
    const uiLines = raw
      .split('\n')
      .filter((line) => !line.trim().startsWith('//') && !line.trim().startsWith('import ') && !line.trim().startsWith('*'))
      .join('\n');
    const jsxTexts = Array.from(uiLines.matchAll(/>([^<>{}]+)</g)).map((m) => m[1].trim()).filter(Boolean);
    const ariaLabels = Array.from(uiLines.matchAll(/aria-label=["']([^"']+)["']/g)).map((m) => m[1]);
    for (const text of [...jsxTexts, ...ariaLabels]) {
      assert.equal(FORBIDDEN.test(text), false, file + ' has forbidden UI text: ' + text);
    }
  }
});

test('Legacy backend role strings (specialist, subagent, bot) are mapped to §1 vocabulary', async () => {
  const { buildChatRoster } = await import('./roster-model.ts');
  const roster = buildChatRoster({
    sessions: [{ sessionId: 'sess_jaeger_chat', title: 'Ares', isDispatcher: true, updatedAt: Date.now() }],
    agents: [
      { id: 'design', name: 'Design', role: 'specialist', kind: 'agent' },
      { id: 'helper', name: 'Helper', role: 'subagent', kind: 'agent' },
      { id: 'ops', name: 'Ops', role: 'bot', kind: 'agent' },
    ],
  });
  for (const t of roster.team) {
    assert.equal(FORBIDDEN.test(t.role ?? ''), false, 'Forbidden role leaked: ' + t.role);
  }
  assert.equal(roster.team.find((t) => t.id === 'design')?.role, 'Teammate');
  assert.equal(roster.team.find((t) => t.id === 'helper')?.role, 'Worker');
  assert.equal(roster.team.find((t) => t.id === 'ops')?.role, 'Teammate');
});

test('chat roster uses Hermes-style Group chats and Agents sections with nested sessions', () => {
  const source = readFileSync(new URL('./ChatRoster.tsx', import.meta.url), 'utf8');
  assert.doesNotMatch(source, /ROSTER_SECTION_LABELS\.(lead|team|active|groups)/);
  assert.match(source, /aria-label="Group chats"/);
  assert.match(source, /aria-label="Agents"/);
  assert.match(source, /jg-roster-more-sessions/);
});
