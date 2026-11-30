import { test } from 'node:test';
import assert from 'node:assert/strict';
import { AvatarPerformanceDriver } from './avatarDriver.ts';
import { FACE_MOODS, faceTarget } from './face/eyes.js';
import { faceShapes } from './vrm/model-map.js';
import { estimateFormantVowels } from './voice.ts';

test('AvatarPerformanceDriver drives blinking, gaze, preemption, speech RMS, and clean mood resets', () => {
  const driver = new AvatarPerformanceDriver();

  // Enter thinking mode and advance several frames
  let out = driver.step({ mood: 'thinking', playing: null, level: 0, action: null }, 1 / 60);
  assert.equal(out.emotion, 'thinking');
  assert.equal(out.mode, 'thinking');

  // Pointer look-at smoothly steers gaze toward cursor
  driver.lookAt(0.8, 0.4);
  for (let i = 0; i < 30; i++) {
    out = driver.step({ mood: 'neutral', playing: null, level: 0, action: null }, 1 / 30);
  }
  assert.equal(out.emotion, 'neutral');
  assert.equal(out.mode, 'idle');
  assert.ok(out.gazeX > 0.25, `expected gazeX to follow cursor, got ${out.gazeX}`);

  // Gesture preemption: firing the same gesture twice keeps only the latest instance
  driver.rig.gesture('nod');
  driver.rig.gesture('nod');
  assert.equal(driver.rig.gestures.filter((g: { name?: string }) => g.name === 'nod').length, 1);

  // Automatic blinking occurs over a 6-second idle window
  let sawBlink = false;
  for (let i = 0; i < 180; i++) {
    out = driver.step({ mood: 'neutral', playing: null, level: 0, action: null }, 1 / 30);
    if (out.blinkL > 0.5) sawBlink = true;
  }
  assert.ok(sawBlink, 'expected natural automatic blink within 6 seconds');

  // RMS speech fallback drives jaw + speaking mode without a pre-baked track
  for (let i = 0; i < 10; i++) {
    out = driver.step({ mood: 'neutral', playing: null, level: 0.2, action: null }, 1 / 30);
  }
  assert.equal(out.mode, 'speaking');
  assert.ok(out.jaw > 0.3, `expected RMS speech to open jaw, got ${out.jaw}`);
});

test('faceTarget bounds eye asymmetry and gaze displacement while passing Rig blinks through', () => {
  const thinkingIdx = FACE_MOODS.indexOf('thinking') / (FACE_MOODS.length - 1);
  const confusedIdx = FACE_MOODS.indexOf('confused') / (FACE_MOODS.length - 1);

  const thinking = faceTarget({ fromRig: true, faceMood: thinkingIdx, gazeX: 2.5, gazeY: -2.5, blinkL: 0.9, blinkR: 0.85 }, 1.2);
  assert.ok(Math.abs(thinking.asym) <= 0.22, `thinking asym out of bounds: ${thinking.asym}`);
  assert.ok(Math.abs(thinking.x) <= 48 && Math.abs(thinking.y) <= 28, `gaze escaped bounds: ${thinking.x}, ${thinking.y}`);
  assert.equal(thinking.blinkL, 0.9);
  assert.equal(thinking.blinkR, 0.85);

  const confused = faceTarget({ fromRig: true, faceMood: confusedIdx }, 1.2);
  assert.ok(Math.abs(confused.asym) <= 0.22, `confused asym out of bounds: ${confused.asym}`);
});

test('estimateFormantVowels classifies silence and acoustic vowel bands cleanly', () => {
  const silent = new Uint8Array(512);
  const z = estimateFormantVowels(silent, 48000, 1024);
  assert.equal(z.energy, 0);
  assert.equal(z.aa, 0);

  // Emphasize F1 high (650–1000 Hz) + F2 mid (1100–1500 Hz) => strong `aa`
  const aaBins = new Uint8Array(512);
  const hzPerBin = 48000 / 1024;
  for (let i = Math.floor(650 / hzPerBin); i <= Math.ceil(1400 / hzPerBin); i++) aaBins[i] = 220;
  const aa = estimateFormantVowels(aaBins, 48000, 1024);
  assert.ok(aa.energy > 0.3 && aa.aa > 0.4, `expected strong aa vowel, got ${JSON.stringify(aa)}`);

  // Emphasize high F2 (2000–3000 Hz) => strong `ih` / `ee`
  const ihBins = new Uint8Array(512);
  for (let i = Math.floor(2000 / hzPerBin); i <= Math.ceil(3000 / hzPerBin); i++) ihBins[i] = 220;
  const ih = estimateFormantVowels(ihBins, 48000, 1024);
  assert.ok(ih.ih > ih.ou && ih.ee > ih.ou, `expected ih/ee > ou, got ${JSON.stringify(ih)}`);
});

test('faceShapes decouples blinking from joy eyes and yields smile during speech visemes', () => {
  const winkingHappy = faceShapes({
    jaw: 0, wide: 0, round: 0, teeth: 0, smile: 0.9,
    browL: 0.2, browR: 0.2, tilt: 0,
    lidL: 1, lidR: 0.1, blinkL: 0, blinkR: 0.9,
    arc: 0.8, low: 0.3, squeeze: 0.2, blush: 0.4, kinMouth: 0,
  }, false);
  assert.ok(winkingHappy.blinkL >= 0.85, `expected blinkL to remain strong while smiling, got ${winkingHappy.blinkL}`);
  assert.ok(winkingHappy.eyeJoy < 0.3, `expected eyeJoy to soften during blink, got ${winkingHappy.eyeJoy}`);

  const speakingHappy = faceShapes({
    jaw: 0.6, wide: 0, round: 0, teeth: 0, smile: 0.9,
    browL: 0, browR: 0, tilt: 0, lidL: 1, lidR: 1, blinkL: 0, blinkR: 0,
    arc: 0, low: 0, squeeze: 0, blush: 0, kinMouth: 1,
    lipAA: 0.85, lipEE: 0, lipIH: 0, lipOH: 0, lipOU: 0,
  }, false);
  assert.equal(speakingHappy.aa, 0.85);
  assert.ok(speakingHappy.smile < 0.3, `expected smile to yield during strong aa viseme, got ${speakingHappy.smile}`);
});
