import { test } from 'node:test';
import assert from 'node:assert/strict';
import { AffectEngine } from './affectEngine.ts';

test('AffectEngine implements Duchenne AU6-before-AU12 cascade, eyebrow flash, co-regulation, and cognitive gaze lock', () => {
  const engine = new AffectEngine('jaeger');

  // 1. Greeting triggers ~180 ms eyebrow flash (AU1/AU2) and Duchenne AU6 leads AU12 mouth smile
  engine.applyStimulus({
    valence: 0.75,
    arousal: 0.5,
    certainty: 0.75,
    objective: 'greet',
    eyebrow_flash: true,
    nod: true,
    eye_contact_lock: true,
  });
  const early = engine.step(0.05);
  assert.ok(early.requestNod, 'expected greeting nod');
  assert.ok(early.au.au2OuterBrowUp > 0.25, `expected eyebrow flash AU2, got ${early.au.au2OuterBrowUp}`);
  assert.ok(early.au.au6CheekRaise > early.au.au12LipPull, 'expected Duchenne eye warmth (AU6) to lead mouth smile (AU12)');

  // 2. Deliberation triggers cognitive-load gaze aversion; eyes lead head follow-through
  engine.syncMode('thinking');
  const thinkEarly = engine.step(0.05);
  assert.ok(Math.abs(thinkEarly.gazeBiasY) > Math.abs(thinkEarly.headPitchBias), 'expected eyes to lead head pitch');

  // 3. Finishing thinking -> speaking triggers cognitive-boundary blink + eye contact return
  engine.syncMode('speaking');
  const answer = engine.step(0.03);
  assert.ok(answer.requestBlink, 'expected cognitive-boundary blink when transitioning from thinking to answering');

  // 4. Co-regulation on user frustration lowers breathing rate & activates empathetic AU1 without bubbly smile
  const calmEngine = new AffectEngine('jaeger');
  calmEngine.applyStimulus({
    valence: -0.15,
    arousal: 0.22,
    certainty: 0.7,
    objective: 'co_regulate',
    micro_expression: 'concern',
    head_tilt: 0.2,
  });
  let coReg = calmEngine.step(0.05);
  for (let i = 0; i < 15; i++) coReg = calmEngine.step(0.05);
  assert.ok(coReg.au.au1InnerBrowUp > 0.2, `expected empathetic AU1 during co-regulation, got ${coReg.au.au1InnerBrowUp}`);
  assert.ok(coReg.headRollBias > 0.05, `expected warm openness head tilt, got ${coReg.headRollBias}`);
  assert.ok(coReg.breathRate < 1.6, `expected calm breathing cadence, got ${coReg.breathRate}`);
});
