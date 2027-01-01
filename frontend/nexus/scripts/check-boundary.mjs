#!/usr/bin/env node
// Boundary check: Nexus modules may reach the backend only through src/gateway (the one client).
// Fails the build when any other file opens a network connection or calls fetch.
import ts from 'typescript';
import { readdirSync, readFileSync, statSync } from 'node:fs';
import { join, relative } from 'node:path';
import { fileURLToPath } from 'node:url';

const src = fileURLToPath(new URL('../src', import.meta.url));
// Keep only the root gateway directory privileged. A component cannot opt out by naming a subfolder gateway.
const transports = new Set(['fetch', 'WebSocket', 'XMLHttpRequest', 'EventSource', 'sendBeacon']);
function violation(rel, text) {
  if (rel.startsWith('gateway/') || !/\b(fetch|WebSocket|EventSource|XMLHttpRequest|sendBeacon)\b/.test(text)) return false;
  const source = ts.createSourceFile(rel, text, ts.ScriptTarget.Latest);
  function visit(node) {
    if (ts.isCallExpression(node) || ts.isNewExpression(node)) {
      const callee = node.expression;
      if (ts.isIdentifier(callee) && transports.has(callee.text)) return true;
      if (ts.isPropertyAccessExpression(callee) || ts.isElementAccessExpression(callee)) {
        const key = ts.isPropertyAccessExpression(callee) ? callee.name : callee.argumentExpression;
        if (transports.has(key?.text) && /^(window|globalThis|self|navigator|window\.navigator|globalThis\.navigator)$/.test(callee.expression.getText(source))) return true;
      }
    }
    return ts.forEachChild(node, visit);
  }
  return !!visit(source);
}

for (const [path, source] of [
  ['Shell.tsx', 'fetch(url)'], ['agent.ts', 'new EventSource(url)'],
  ['voice/gateway/transport.ts', 'new WebSocket(url)'], ['Logs.tsx', 'globalThis.fetch(url)'],
  ['api.ts', 'window["fetch"](url)'], ['feature.ts', 'navigator.sendBeacon(url)'], ['panel.ts', 'new XMLHttpRequest()'],
]) {
  if (!violation(path, source)) throw Error('Gateway boundary self-test failed for ' + path);
}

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
  if (violation(rel, readFileSync(file, 'utf8'))) violations.push(rel);
}
if (violations.length) {
  console.error('Boundary violation: these files contact the backend outside src/gateway:\n  ' + violations.join('\n  '));
  process.exit(1);
}
console.log('Boundary check passed: only src/gateway contacts the backend.');
