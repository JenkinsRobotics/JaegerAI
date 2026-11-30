import { test } from 'node:test';
import assert from 'node:assert/strict';
import {
  classifyPillBotExpression,
  computeHudEnvelope,
  computePixelGridStep,
  computeTargetDepthZ,
  createLocalClockHud,
  resolvePillBotTheme,
} from './pillbot.ts';
import type { AvatarRigFrame } from '../avatarDriver.ts';

function makeFrame(overrides: Partial<AvatarRigFrame> = {}): AvatarRigFrame {
  return {
    emotion: 'neutral',
    moodAge: 2,
    mode: 'idle',
    reaction: null,
    lipAA: 0,
    lipEE: 0,
    lipIH: 0,
    lipOH: 0,
    lipOU: 0,
    lidL: 1,
    lidR: 1,
    blinkL: 0,
    blinkR: 0,
    browL: 0,
    browR: 0,
    tilt: 0,
    gazeX: 0,
    gazeY: 0,
    jaw: 0,
    wide: 0,
    round: 0,
    teeth: 0,
    smile: 0.1,
    mouthX: 0,
    yaw: 0,
    pitch: 0,
    roll: 0,
    lean: 0,
    crouch: 0,
    lift: 0,
    breath: 0,
    energy: 0,
    blush: 0,
    glow: 1,
    sparkle: 0,
    tear: 0,
    low: 0,
    tintR: 0.37,
    tintG: 0.88,
    tintB: 0.82,
    affect: null,
    ...overrides,
  };
}

test('resolvePillBotTheme honors auto dark/light mode and user ~/.jaeger/look.json overrides', () => {
  const def = resolvePillBotTheme();
  assert.equal(def.shellMode, 'auto');
  assert.equal(def.waveform, true);
  assert.equal(def.glitchDegradation, true);
  assert.equal(def.pixelDensity, 0.35);

  const custom = resolvePillBotTheme({
    shell_mode: 'obsidian',
    pixel_density: 0.8,
    waveform: false,
    glitch_degradation: false,
    tint: [255, 80, 40],
  });
  assert.equal(custom.shellMode, 'obsidian');
  assert.equal(custom.pixelDensity, 0.8);
  assert.equal(custom.waveform, false);
  assert.equal(custom.glitchDegradation, false);
  assert.deepEqual(custom.accentColor, [255, 80, 40]);
});

test('classifyPillBotExpression maps AffectEngine PAD/FACS and Kokoro vowels cleanly', () => {
  assert.equal(classifyPillBotExpression(makeFrame({ emotion: 'joy' })), 'joy');
  assert.equal(classifyPillBotExpression(makeFrame({ emotion: 'sleepy' })), 'bored');
  assert.equal(classifyPillBotExpression(makeFrame({ emotion: 'thinking' })), 'nonplussed');
  assert.equal(classifyPillBotExpression(makeFrame({ emotion: 'surprised' })), 'ping');
  assert.equal(classifyPillBotExpression(makeFrame({ emotion: 'sad' })), 'empathy');
  assert.equal(classifyPillBotExpression(makeFrame({ jaw: 0.5, lipAA: 0.6 })), 'talk_smile');
  assert.equal(classifyPillBotExpression(makeFrame({ jaw: 0.4, lipOH: 0.6, lipOU: 0.4 })), 'talk_block');
  assert.equal(classifyPillBotExpression(makeFrame({ emotion: 'sad', jaw: 0.5, lipAA: 0.5 })), 'talk_down');
});

test('computePixelGridStep escalates pixel quantization on degraded/offline and triggers glitch blinks', () => {
  const theme = resolvePillBotTheme({ pixel_density: 0.35, glitch_degradation: true });
  const idle = computePixelGridStep(theme, makeFrame(), { t: 1.0, isLight: false });
  const degraded = computePixelGridStep(theme, makeFrame(), { t: 1.0, isLight: false, degraded: true });
  const offline = computePixelGridStep(theme, makeFrame(), { t: 0.05, isLight: false, offline: true });

  assert.ok(idle.stepPx >= 4);
  assert.ok(degraded.stepPx > idle.stepPx);
  assert.ok(offline.stepPx > degraded.stepPx);
  assert.equal(offline.glitchActive, true);
});

test('computeHudEnvelope smoothly fades in, holds, fades out, and expires', () => {
  const before = computeHudEnvelope(-10, 5200);
  assert.equal(before.active, false);
  assert.equal(before.alpha, 0);

  const fadeIn = computeHudEnvelope(200, 5200);
  assert.equal(fadeIn.active, true);
  assert.ok(fadeIn.alpha > 0.2 && fadeIn.alpha < 1);

  const hold = computeHudEnvelope(2500, 5200);
  assert.equal(hold.active, true);
  assert.equal(hold.alpha, 1);

  const fadeOut = computeHudEnvelope(5000, 5200);
  assert.equal(fadeOut.active, true);
  assert.ok(fadeOut.alpha > 0 && fadeOut.alpha < 0.7);

  const done = computeHudEnvelope(5200, 5200);
  assert.equal(done.active, false);
  assert.equal(done.alpha, 0);
  assert.equal(done.progress, 1);
});

test('createLocalClockHud formats local 12-hour clock readout cleanly', () => {
  const sample = new Date(2026, 10, 30, 14, 5, 0);
  const hud = createLocalClockHud(7, 5000, sample);
  assert.equal(hud.kind, 'clock');
  assert.equal(hud.title, 'LOCAL TIME');
  assert.equal(hud.value, '2:05');
  assert.equal(hud.unit, 'PM');
  assert.equal(hud.durationMs, 5000);
  assert.ok(hud.detail && hud.detail.length > 0);
});

test('computeTargetDepthZ steps back at rest, leans playfully close on joy/curiosity, and honors framing overrides', () => {
  const rest = computeTargetDepthZ(makeFrame({ emotion: 'neutral' }), 'auto', false);
  const joyful = computeTargetDepthZ(makeFrame({ emotion: 'joy' }), 'auto', false);
  const thinking = computeTargetDepthZ(makeFrame({ mode: 'thinking', emotion: 'thinking' }), 'auto', false);
  const hovered = computeTargetDepthZ(makeFrame({ emotion: 'neutral' }), 'auto', true);

  assert.ok(rest <= 0, 'rest stance should stay comfortably stepped back');
  assert.ok(joyful > rest + 0.2, 'joyful expression should lean playfully closer to the screen');
  assert.ok(thinking < rest, 'thinking should subtly step back in depth space');
  assert.ok(hovered > rest, 'pointer near the glass should elicit a playful lean-in');

  assert.ok(computeTargetDepthZ(makeFrame({ emotion: 'joy' }), 'full', true) < 0);
  assert.ok(computeTargetDepthZ(makeFrame({ emotion: 'neutral' }), 'close', false) > 0.3);
});
