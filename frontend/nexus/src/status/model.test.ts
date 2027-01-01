import { test } from 'node:test';
import assert from 'node:assert/strict';
import {
  UI_VERSION, approvalsLabel, emptyStatusBarFacts, estopChipLabel, effortLabel, loadChips, loadStatusCollapsed, parseStatusCollapsed, routingChip,
  saveStatusCollapsed, statusBarConnection, statusBarText, STATUS_COLLAPSED_KEY, statusCollapsedValue,
  userChipLabel, versionChipLabel,
} from './model.ts';

const monitor = { cpuPct: 23.4, gpuPct: 0, ramPct: 70.9, swapGb: 2.1, pressure: 'nominal', cores: 12 };

test('machine load leads the bar, in the order CPU, GPU, RAM, swap', () => {
  const text = statusBarText({ ...emptyStatusBarFacts(), healthy: true, version: '0.0.8', primaryModel: 'qwen', monitor });
  assert.ok(text.startsWith('CPU 23%  ·  GPU 0%  ·  RAM 71%  ·  Swap 2.1G'));
});

test('swap below 1 GB and unreported values are left out', () => {
  const text = statusBarText({ ...emptyStatusBarFacts(), monitor: { ...monitor, swapGb: 0.4, gpuPct: null, cpuPct: null } });
  assert.ok(!text.includes('Swap'));
  assert.ok(!text.includes('GPU'));
  assert.ok(!text.includes('CPU'));
  assert.ok(text.includes('RAM 71%'));
});

test('a non-nominal pressure level is shown', () => {
  const text = statusBarText({ ...emptyStatusBarFacts(), monitor: { ...monitor, pressure: 'serious' } });
  assert.ok(text.includes('serious'));
});

test('routing chip says Smart when the gateway picks the model per task, otherwise the fixed model', () => {
  assert.equal(routingChip({ routingMode: 'jev', primaryModel: '' }), 'Smart');
  assert.equal(routingChip({ routingMode: 'primary_fallback', primaryModel: 'qwen' }), 'qwen');
  assert.equal(routingChip({ routingMode: 'primary_fallback', primaryModel: '' }), 'No model');
  const smart = statusBarText({ ...emptyStatusBarFacts(), routingMode: 'jev', primaryModel: 'qwen', monitor: null });
  assert.equal(smart, `Smart  ·  qwen  ·  UI v${UI_VERSION}  ·  backend vunknown`);
});

test('the bar ends with the UI and backend versions, and connection follows health', () => {
  const text = statusBarText({ ...emptyStatusBarFacts(), healthy: true, version: '0.0.8', monitor });
  assert.ok(text.endsWith(`UI v${UI_VERSION}  ·  backend v0.0.8`));
  assert.equal(statusBarConnection({ healthy: true }), 'connected');
  assert.equal(statusBarConnection({ healthy: false }), 'offline');
});

test('load chips keep only reported values in the order CPU, GPU, RAM, Swap, pressure', () => {
  assert.deepEqual(loadChips(monitor), [['CPU', '23%'], ['GPU', '0%'], ['RAM', '71%'], ['Swap', '2.1G']]);
  assert.deepEqual(loadChips({ ...monitor, gpuPct: null, swapGb: 0.3, pressure: 'serious' }), [['CPU', '23%'], ['RAM', '71%'], ['Pressure', 'serious']]);
  assert.deepEqual(loadChips(null), []);
});

test('approvals and effort chips use friendly names for known modes and keep unknown names as they are', () => {
  assert.equal(approvalsLabel('ask_on_write'), 'unknown');
  assert.equal(approvalsLabel('auto_accept_edits'), 'Auto edits');
  assert.equal(approvalsLabel('read_only'), 'Read only');
  assert.equal(approvalsLabel('full_access'), 'Full access');
  assert.equal(approvalsLabel('custom_mode'), 'custom_mode');
  assert.equal(approvalsLabel(''), 'unknown');
  assert.equal(effortLabel('low'), 'Low');
  assert.equal(effortLabel(null), 'Med');
});

test('autonomy alone leaves approval mode unknown with no matching radio', () => {
  const bar = approvalsLabel({ autonomyMode: 'ask_on_write' });
  assert.equal(bar, 'unknown');
  assert.equal(['Manual', 'Smart', 'Off'].includes(bar), false);
  assert.equal(approvalsLabel({ autonomyMode: 'ask_on_write', approvalMode: 'manual' }), 'Manual');
  assert.notEqual(approvalsLabel('auto_accept_edits'), 'Smart');
  assert.equal(approvalsLabel('unknown-mode'), 'unknown-mode');
  assert.equal(approvalsLabel('UNKNOWN'), 'UNKNOWN');
});

test('the user chip shows the given name and falls back to Local user', () => {
  assert.equal(userChipLabel('Matthew'), 'Matthew');
  assert.equal(userChipLabel('  Matthew  '), 'Matthew');
  assert.equal(userChipLabel(''), 'Local user');
  assert.equal(userChipLabel(null), 'Local user');
  assert.equal(userChipLabel(undefined), 'Local user');
});

test('the version chips read client v<UI version> and backend v<version>, honestly when unknown', () => {
  assert.equal(versionChipLabel('client', '0.1.0'), 'client v0.1.0');
  assert.equal(versionChipLabel('backend', '0.0.8'), 'backend v0.0.8');
  assert.equal(versionChipLabel('backend', ''), 'backend vunknown');
  assert.equal(versionChipLabel('backend', null), 'backend vunknown');
  assert.equal(versionChipLabel('client', ' 0.1.0 '), 'client v0.1.0');
});

test('the collapsed choice is remembered under nexus.status.collapsed and only an exact "true" collapses', () => {
  assert.equal(STATUS_COLLAPSED_KEY, 'nexus.status.collapsed');
  assert.equal(parseStatusCollapsed('true'), true);
  assert.equal(parseStatusCollapsed('false'), false);
  assert.equal(parseStatusCollapsed('1'), false);
  assert.equal(parseStatusCollapsed('TRUE'), false);
  assert.equal(parseStatusCollapsed(''), false);
  assert.equal(parseStatusCollapsed(null), false);
  assert.equal(statusCollapsedValue(true), 'true');
  assert.equal(statusCollapsedValue(false), 'false');
});

test('the collapse helpers read and write through a storage-like object and survive a broken one', () => {
  const store = new Map<string, string>();
  const storage = { getItem: (k: string) => store.get(k) ?? null, setItem: (k: string, v: string) => void store.set(k, v) };
  assert.equal(loadStatusCollapsed(storage), false, 'nothing saved yet: the bar is open');
  saveStatusCollapsed(storage, true);
  assert.deepEqual([...store], [['nexus.status.collapsed', 'true']]);
  assert.equal(loadStatusCollapsed(storage), true);
  saveStatusCollapsed(storage, false);
  assert.equal(loadStatusCollapsed(storage), false);
  const broken = { getItem: () => { throw new Error('denied'); }, setItem: () => { throw new Error('quota'); } };
  assert.equal(loadStatusCollapsed(broken), false);
  assert.doesNotThrow(() => saveStatusCollapsed(broken, true));
  assert.equal(loadStatusCollapsed(null), false);
  assert.doesNotThrow(() => saveStatusCollapsed(undefined, false));
});
import { workspaceLabel } from './model.ts';
test('workspace chip shows the folder leaf, not the account or a full private path',()=>{
 assert.equal(workspaceLabel('/Users/test/Project A/'),'Project A');
 assert.equal(workspaceLabel(''),'Workspace');
 assert.equal(workspaceLabel('/'),'/');
});
test('donor approval modes are separate from Jaeger autonomy',()=>{
 assert.equal(approvalsLabel('manual'),'Manual');assert.equal(approvalsLabel('smart'),'Smart');assert.equal(approvalsLabel('off'),'Off');assert.equal(approvalsLabel('full_access'),'Full access');
});

test('estopChipLabel and statusBarText reflect active global E-Stop state', () => {
  assert.equal(estopChipLabel(null), 'E-Stop');
  assert.equal(estopChipLabel({ active: false, dispatchPaused: false, reason: '' }), 'E-Stop');
  assert.equal(estopChipLabel({ active: true, dispatchPaused: true, reason: 'drill' }), 'E-Stop ON');
  const activeText = statusBarText({
    ...emptyStatusBarFacts(),
    healthy: true,
    version: '0.0.8',
    primaryModel: 'qwen',
    estop: { active: true, dispatchPaused: true, reason: 'drill' },
  });
  assert.ok(activeText.startsWith('E-STOP (drill)  ·  '), activeText);
  const noReasonText = statusBarText({
    ...emptyStatusBarFacts(),
    healthy: true,
    version: '0.0.8',
    estop: { active: true, dispatchPaused: true, reason: '' },
  });
  assert.ok(noReasonText.startsWith('E-STOP  ·  '), noReasonText);
});

test('Gateway policy aliases have the same names as the linked execution modes', () => {
  for (const alias of ['ask','safe','plan','strict']) assert.equal(approvalsLabel({approvalMode:alias}), 'Manual');
  assert.equal(approvalsLabel('auto'), 'Smart');
  assert.equal(approvalsLabel('yolo'), 'Off');
  assert.equal(approvalsLabel('balanced'), 'Auto edits');
});
