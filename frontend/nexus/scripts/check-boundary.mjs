#!/usr/bin/env node
// Boundary check: Nexus modules may reach the backend only through src/gateway (the one client).
// Fails the build when any other file opens a network connection or calls fetch.
// Legacy screens from Nexus v1.05 are exempt until each is migrated (listed below).
import { readdirSync, readFileSync, statSync } from 'node:fs';
import { join, relative } from 'node:path';
import { fileURLToPath } from 'node:url';

const src = fileURLToPath(new URL('../src', import.meta.url));
const ALLOWED = new Set(['gateway']);
const LEGACY = new Set([
  'main.tsx', 'agent.ts', 'Work.tsx', 'Shell.tsx', 'WorkReview.tsx', 'RunControls.tsx', 'Logs.tsx', 'LiveOffice.tsx',
  'LiveChatDock.tsx', 'BrowserPane.tsx', 'Stage.tsx', 'attach.ts', 'mic.ts', 'voice.ts', 'voiceConversation.ts',
  'chat.ts', 'Chat.tsx', 'Settings.tsx',
]);
const PATTERN = /\bnew\s+WebSocket\b|\bnew\s+EventSource\b|\bnew\s+XMLHttpRequest\b|(?<![\w.])fetch\s*\(/;
const PATTERN_GLOBAL = /\bnavigator\.sendBeacon\b|(?<![\w.$])WebSocket\s*\(/;

function walk(dir, out = []) {
  for (const name of readdirSync(dir)) {
    const p = join(dir, name);
    if (statSync(p).isDirectory()) walk(p, out);
    else if (/\.(ts|tsx|js|jsx|mjs)$/.test(name) && !/\.test\./.test(name)) out.push(p);
  }
  return out;
}

const violations = [];
for (const file of walk(src)) {
  const rel = relative(src, file).replaceAll('\\', '/');
  const top = rel.split('/')[0].replace(/\.(ts|tsx)$/, '');
  if (rel.includes('/gateway/') || rel === 'gateway' || ALLOWED.has(top)) continue;
  if (LEGACY.has(rel)) continue;
  if (rel.endsWith('jaeger-gateway-contract.generated.ts')) continue;
  const text = readFileSync(file, 'utf8');
  if (PATTERN.test(text) || PATTERN_GLOBAL.test(text)) violations.push(rel);
}
if (violations.length) {
  console.error('Boundary violation: these files contact the backend outside src/gateway:\n  ' + violations.join('\n  '));
  process.exit(1);
}
console.log('Boundary check passed: only src/gateway contacts the backend (legacy screens exempt).');
