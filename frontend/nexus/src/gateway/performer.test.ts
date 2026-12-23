import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import {
  getAvatarPerformerState,
  overrideAvatarPerformer,
  resumeAvatarPerformer,
  setAvatarPerformerMode,
  type VirtualPerformerState,
} from './performer.ts';

function makeState(overrides: Partial<VirtualPerformerState> = {}): VirtualPerformerState {
  return {
    mode: 'co_pilot',
    session_id: 'default',
    generation: 1,
    muted: false,
    human_control: false,
    queued_count: 0,
    pending_proposals: 0,
    has_active_expression_track: false,
    tracking_signals: {
      face: { channel: 'face', source: 'measured', confidence: 0.94, device: 'arkit', updated_at: 1 },
      eyes: { channel: 'eyes', source: 'inferred', confidence: 0.72, device: 'webcam', updated_at: 1 },
      head: { channel: 'head', source: 'measured', confidence: 0.9, device: 'arkit', updated_at: 1 },
      hands: { channel: 'hands', source: 'animated', confidence: 0.0, device: 'none', updated_at: 1 },
      body: { channel: 'body', source: 'animated', confidence: 0.0, device: 'none', updated_at: 1 },
      voice: { channel: 'voice', source: 'measured', confidence: 0.98, device: 'mic', updated_at: 1 },
    },
    ...overrides,
  };
}

test('performer gateway client drives state, mode switch, Escape override latch, and confirmed resume', async () => {
  const originalFetch = globalThis.fetch;
  let state = makeState();
  const seenOps: string[] = [];
  globalThis.fetch = (async (_input: unknown, init?: RequestInit) => {
    const body = JSON.parse(String(init?.body || '{}')) as Record<string, unknown>;
    seenOps.push(String(body.op));
    if (body.op === 'set_mode') {
      state = makeState({ mode: body.mode as VirtualPerformerState['mode'], human_control: body.mode === 'human_pilot' });
    } else if (body.op === 'override') {
      state = makeState({ muted: true, human_control: true, generation: state.generation + 1 });
    } else if (body.op === 'resume' && body.human_confirmed === true) {
      state = makeState({ muted: false, human_control: state.mode === 'human_pilot', generation: state.generation });
    }
    return new Response(JSON.stringify({ ok: true, performer: state }), {
      status: 200,
      headers: { 'Content-Type': 'application/json' },
    });
  }) as typeof globalThis.fetch;

  try {
    const initial = await getAvatarPerformerState();
    assert.equal(initial.mode, 'co_pilot');
    assert.equal(initial.tracking_signals.face.source, 'measured');

    const human = await setAvatarPerformerMode('human_pilot');
    assert.equal(human.mode, 'human_pilot');
    assert.equal(human.human_control, true);

    const latched = await overrideAvatarPerformer('escape_test');
    assert.equal(latched.muted, true);
    assert.equal(latched.generation, 2);

    const resumed = await resumeAvatarPerformer(true);
    assert.equal(resumed.muted, false);
    assert.deepEqual(seenOps, ['state', 'set_mode', 'override', 'resume']);
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test('performer gateway client fetches state when override/resume omits nested performer object', async () => {
  const originalFetch = globalThis.fetch;
  let state = makeState();
  const seenOps: string[] = [];
  globalThis.fetch = (async (_input: unknown, init?: RequestInit) => {
    const body = JSON.parse(String(init?.body || '{}')) as Record<string, unknown>;
    seenOps.push(String(body.op));
    if (body.op === 'override') {
      state = makeState({ muted: true, human_control: true, generation: 2 });
      return new Response(JSON.stringify({ ok: true, type: 'stop', muted: true, generation: 2 }), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      });
    }
    return new Response(JSON.stringify({ ok: true, performer: state }), {
      status: 200,
      headers: { 'Content-Type': 'application/json' },
    });
  }) as typeof globalThis.fetch;

  try {
    const latched = await overrideAvatarPerformer('legacy_gateway');
    assert.equal(latched.muted, true);
    assert.equal(latched.generation, 2);
    assert.deepEqual(seenOps, ['override', 'state']);
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test('PerformerControls UI exposes all three modes, provenance labels, and Shift+Esc override', () => {
  const src = readFileSync(new URL('../avatar/PerformerControls.tsx', import.meta.url), 'utf8');
  assert.match(src, /Human Pilot/);
  assert.match(src, /Co-Pilot/);
  assert.match(src, /AI Pilot/);
  assert.match(src, /Measured/);
  assert.match(src, /Inferred/);
  assert.match(src, /Animated/);
  assert.match(src, /Escape Override/);
  assert.match(src, /Resume AI \(Confirm\)/);
  assert.match(src, /e\.key === 'Escape'/);
});
