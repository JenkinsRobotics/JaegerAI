import test from 'node:test';
import assert from 'node:assert/strict';
import { AvatarPerformanceDriver } from '../avatarDriver.ts';
import { analyze } from '../vrm/voice.js';
import { translateEvent } from '../gateway/index.ts';
import { JaegerAppRuntime } from '../runtime/appRuntime.ts';
import type { Gateway } from '../gateway/types.ts';

const input = { mood: 'calm', level: 0, playing: null, action: null };
test('a directed expression survives idle updates, expires once and yields to a new mood', () => {
  const d = new AvatarPerformanceDriver();
  const action = { id: 1, gesture: 'wave', emotion: 'surprised' };
  for (let i = 0; i < 20; i++) assert.equal(d.step({ ...input, action }, 1/30).emotion, 'surprised');
  for (let i = 0; i < 30; i++) d.step({ ...input, action }, 1/30);
  assert.equal(d.step({ ...input, action, mood: 'happy' }, 1/30).emotion, 'joy');
  assert.equal(d.rig.gestures.filter(g => g.name === 'wave').length, 1);
});
test('PCM tracks without phoneme marks drive vowel shapes and close between phrases', () => {
  const pcm = Float32Array.from({ length: 24000 }, (_,i) => i < 12000 ? 0.6*Math.sin(i*2*Math.PI*530/24000) : 0);
  const track = analyze(pcm,24000);
  const d = new AvatarPerformanceDriver();
  let open = 0;
  for (let i=0; i<29; i++) {
    const out = d.step({...input, playing:{id:1, t:i/30,track}},1/30);
    const mouth = Math.max(out.lipAA,out.lipEE,out.lipIH,out.lipOH,out.lipOU);
    if(i<12) open = Math.max(open,mouth);
    if(i>22) assert.ok(mouth<0.03);
  }
  assert.ok(open>0.15);
});
test('Gateway gestures only affect the active session and are not replayed on session switches', () => {
  const rt = new JaegerAppRuntime({} as Gateway);
  rt.setSession('one');
  const send = (session_id:string) => {
    const events = translateEvent({event:'avatar.action',seq:42,session_id,payload:{gesture:'tilt',emotion:'excited'}},new Map());
    for (const event of events) rt.ingestGatewayEvent(event);
  };
  send('other');
  assert.equal(rt.getSnapshot().avatarAction,null);
  send('one');
  assert.equal(rt.getSnapshot().avatarAction?.gesture,'tilt');
  const id=rt.getSnapshot().avatarAction?.id;
  send('one');
  assert.equal(rt.getSnapshot().avatarAction?.id,id);
  rt.setSession('other');
  assert.equal(rt.getSnapshot().avatarAction,null);
});

test('rehearsal timing follows the take and continues moving between discrete gestures', async () => {
  const { rehearsalCue } = await import('./presenter.ts');
  const early = rehearsalCue(0.1, 18.5);
  const look = rehearsalCue(1, 18.5);
  assert.equal(early.id, look.id);
  assert.notDeepEqual(early.pose, look.pose);
  assert.deepEqual(look, rehearsalCue(2, 37));
  assert.equal(rehearsalCue(9, 18.5).gesture, 'gasp');
  assert.equal(rehearsalCue(18, 18.5).gesture, 'bounce');
});
