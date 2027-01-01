import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import path from 'node:path';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const srcRoot = path.resolve(__dirname, '..', '..');

function readRel(rel: string): string {
  return readFileSync(path.join(srcRoot, rel), 'utf8');
}

test('Agents uses the shared secondary sidebar and keeps worker history and promotions', () => {
  const src = readRel('destinations/agents.tsx');
  const registry = readRel('registry/sections.ts');
  for (const label of ['Teammates', 'Active workers', 'Worker history', 'Save as teammate']) {
    assert.ok(registry.includes("page: 'agents', title: '" + label + "'"));
  }
  assert.match(src, /export default function Page/);
  assert.match(src, /<PromotionProposals/);
  assert.match(src, /<WorkerHistory/);
  assert.doesNotMatch(src, /<TabBar/);
  // Removed duplicate sections must not return
  assert.doesNotMatch(src, /Machine profiles/);
  assert.doesNotMatch(src, /TaskLedgerSection/);
  assert.doesNotMatch(src, /Bot-to-Bot/);
  assert.doesNotMatch(src, /PaperclipAdaptersSection/);
});

test('Agents tab has no DM composer, keeps Open chat, and shows read-only exchanges in AgentHistory', () => {
  const tmSrc = readRel('destinations/agents-manage/TeammateManager.tsx');
  const histSrc = readRel('destinations/AgentHistory.tsx');
  assert.match(tmSrc, /Open chat/);
  assert.doesNotMatch(tmSrc, /Send message|sendBotDm|bot-team-composer/);
  assert.match(histSrc, /Read-only history/);
  assert.doesNotMatch(histSrc, /Messages you send here go directly/);
});

test('AgentMemoryTab does not expose raw /v1/agent-profiles API route', () => {
  const memSrc = readRel('destinations/AgentMemoryTab.tsx');
  assert.doesNotMatch(memSrc, /\/v1\/agent-profiles\//);
});

test('agents-manage.css uses --jg-* tokens with zero !important and zero raw hex colors', () => {
  const css = readRel('destinations/agents-manage/agents-manage.css');
  assert.doesNotMatch(css, /!important/);
  assert.doesNotMatch(css, /#[0-9a-fA-F]{3,8}\b/);
  assert.match(css, /var\(--jg-/);
});

test('every Workstream F frontend source file is <= 800 lines', () => {
  const files = [
    'destinations/agents.tsx',
    'destinations/AgentHistory.tsx',
    'destinations/AgentMemoryTab.tsx',
    'destinations/native-identity.tsx',
    'destinations/specialist.tsx',
    'destinations/agents-manage/TeammateManager.tsx',
    'destinations/agents-manage/TeammatePermissions.tsx',
    'destinations/agents-manage/WorkerHistory.tsx',
    'destinations/agents-manage/PromotionProposals.tsx',
    'destinations/agents-manage/AdaptersSection.tsx',
    'destinations/agents-manage/agentsManageModel.ts',
    'destinations/agents-manage/agents-manage.css',
    'gateway/agentsManageClient.ts',
    'work/WorkProfiles.tsx',
    'work/WorkView.tsx',
    'ui/TabBar.tsx',
    'layout-editor/EventLog.tsx',
  ];
  for (const rel of files) {
    const lines = readRel(rel).split('\n').length;
    assert.ok(lines <= 800, `${rel} has ${lines} lines (must be <= 800)`);
  }
});
