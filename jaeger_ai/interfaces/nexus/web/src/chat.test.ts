// The chat's record of a conversation, built from the agent's events. Run: npm test (node --test).
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { empty, onEvent, sent, type Chat } from './chat.ts';

const play = (chat: Chat, ...events: object[]) => events.reduce<Chat>((c, e) => onEvent(c, e), chat);

test('a typed message, its spoken sentences and the whole reply make one finished reply', () => {
  const c = play(sent(empty, 'Hi'),
    { event: 'audio', text: 'Hello there.' }, { event: 'audio', text: 'How are you?' },
    { event: 'assistant', text: 'Hello there. How are you?' }, { event: 'done' });
  assert.deepEqual(c.messages.map(m => [m.role, m.text, m.open]), [['user', 'Hi', false], ['assistant', 'Hello there. How are you?', false]]);
  assert.equal(c.busy, false);
});

test('sentences show as they are spoken, before the whole reply arrives', () => {
  const c = play(sent(empty, 'Hi'), { event: 'audio', text: 'Hello there.' }, { event: 'audio', text: 'How are you?' });
  assert.equal(c.messages[1].text, 'Hello there. How are you?');
  assert.equal(c.messages[1].open, true);
  assert.equal(c.busy, true);
});

test('Omni sends the whole reply before its spoken sentences: the reply is not doubled', () => {
  const c = play(sent(empty, 'Hi'), { event: 'assistant', text: 'Hello there. How are you?' },
    { event: 'audio', text: 'Hello there. How are you?' }, { event: 'done' });
  assert.deepEqual(c.messages.map(m => m.text), ['Hi', 'Hello there. How are you?']);
});

test('tool calls and feelings are kept under the reply they belong to', () => {
  const c = play(sent(empty, 'Hi'), { event: 'tool', text: 'avatar emotion', data: { value: 'joy' } },
    { event: 'feeling', text: 'joy' }, { event: 'assistant', text: 'Yay!' }, { event: 'done' });
  assert.equal(c.messages.length, 2);
  assert.deepEqual(c.messages[1].tools.map(t => t.name), ['avatar emotion', 'feeling']);
  assert.equal(c.messages[1].tools[1].detail, 'joy');
});

test('what the microphone heard is shown as the person speaking, and a typed line is not shown twice', () => {
  const heard = play(empty, { event: 'user', text: 'What time is it?' });
  assert.deepEqual(heard.messages.map(m => [m.role, m.text]), [['user', 'What time is it?']]);
  assert.equal(heard.busy, true);
  assert.equal(play(sent(empty, 'Hi'), { event: 'user', text: 'Hi' }).messages.length, 1);
});

test('a turn that ends with no words leaves no empty reply behind', () => {
  const c = play(sent(empty, 'Hi'), { event: 'state', text: 'thinking' }, { event: 'done' });
  assert.deepEqual(c.messages.map(m => m.role), ['user']);
});

test('an error from the agent is shown as a note, and the state line is the status', () => {
  const c = play(sent(empty, 'Hi'), { event: 'state', text: 'thinking' });
  assert.equal(c.status, 'thinking');
  const e = play(c, { event: 'status', text: 'error: model failed' }, { event: 'done' });
  assert.deepEqual(e.messages.map(m => [m.role, m.text]), [['user', 'Hi'], ['note', 'error: model failed']]);
});

test('pictures sent with a message stay with it', () => {
  const c = sent(empty, 'What is this?', ['data:image/jpeg;base64,AA']);
  assert.deepEqual(c.messages[0].pics, ['data:image/jpeg;base64,AA']);
  assert.equal(sent(empty, 'Hi').messages[0].pics, undefined);
});

test('the Gateway\'s streamed deltas build the reply, and its whole reply replaces them', () => {
  const c = play(empty, { event: 'user', text: 'Hi' }, { event: 'delta', text: 'Hel' }, { event: 'delta', text: 'lo, there' });
  assert.equal(c.messages[1].text, 'Hello, there');
  const d = play(c, { event: 'assistant', text: 'Hello, there.' }, { event: 'done' });
  assert.deepEqual(d.messages.map(m => [m.role, m.text, m.open]), [['user', 'Hi', false], ['assistant', 'Hello, there.', false]]);
  assert.deepEqual(play(d, { event: 'reset' }), d);
});

test('thinking and concurrent calls stay separate from the streamed reply', () => {
  const c = play(sent(empty, 'Go'), {event:'thinking', text:'Checking'}, {event:'thinking', text:' files'},
    {event:'tool', text:'read', callId:'a', phase:'running', data:'first'},
    {event:'tool', text:'read', callId:'b', phase:'running'},
    {event:'tool', text:'read', callId:'b', phase:'failed', data:'missing'},
    {event:'delta', text:'Hello'}, {event:'tool', text:'read', callId:'a', phase:'completed', durationMs:0, data:'found'},
    {event:'delta', text:' world'}, {event:'done'});
  const reply = c.messages[1];
  assert.equal(reply.text, 'Hello world');
  assert.deepEqual(reply.tools.map(t => [t.detail, t.phase, t.result]), [
    ['Checking files', undefined, undefined], ['first', 'completed', 'found'], [undefined, 'failed', 'missing']]);
  assert.equal(reply.tools[1].durationMs, 0);
});

test('assistant-delivered videos and images attach live, deduplicate on completion, and survive done', () => {
  const vid = { kind: 'video' as const, url: '/agent/media/sess_jaeger_chat/clip.mp4', title: 'clip.mp4', caption: 'Test render' };
  const img = { kind: 'image' as const, url: '/agent/media/sess_jaeger_chat/thumb.png', title: 'thumb.png' };
  const live = play(
    sent(empty, 'Render a preview'),
    { event: 'media', media: [vid] },
    { event: 'assistant', text: 'Here is your render.', media: [vid, img] },
    { event: 'done' },
  );
  assert.equal(live.messages[1].text, 'Here is your render.');
  assert.equal(live.messages[1].open, false);
  assert.deepEqual(live.messages[1].media?.map(m => m.url), [vid.url, img.url]);
  // Media-only reply with no text is preserved on done
  const mediaOnly = play(sent(empty, 'Send clip'), { event: 'media', media: [vid] }, { event: 'done' });
  assert.equal(mediaOnly.messages.length, 2);
  assert.equal(mediaOnly.messages[1].media?.[0].url, vid.url);
});

test('pre-tool narration folds into activity timeline instead of gluing into one giant text block', () => {
  const live = play(
    sent(empty, 'Connect my NAS'),
    { event: 'delta', text: 'Let me check SSH now.' },
    { event: 'tool', text: 'remote_connect', callId: 'c1', phase: 'running', data: { target: 'unas' } },
    { event: 'tool', text: 'remote_connect', callId: 'c1', phase: 'completed', durationMs: 140, data: { ok: true } },
    { event: 'delta', text: 'SSH is live — checking volumes.' },
    { event: 'tool', text: 'remote_exec', callId: 'c2', phase: 'running', data: { host: 'unas' } },
    { event: 'tool', text: 'remote_exec', callId: 'c2', phase: 'completed', durationMs: 190, data: { ok: true } },
    { event: 'delta', text: 'All 5 hosts are live!' },
  );
  const msg = live.messages[1];
  // Main reply contains ONLY the clean final streamed burst (never glued with earlier narrations)
  assert.equal(msg.text, 'All 5 hosts are live!');
  // Both pre-tool narrations were cleanly folded into the activity timeline as step notes
  const notes = msg.tools.filter(t => t.note).map(t => t.detail);
  assert.deepEqual(notes, ['Let me check SSH now.', 'SSH is live — checking volumes.']);
});

test('a scheduled result is separate from a streaming reply and deduplicated by durable message ID', () => {
  const event = { event: 'scheduled_result', messageId: 42, text: 'Background report is ready' };
  const before = play(sent(empty, 'Ask'), { event: 'user', messageId: 10, text: 'Ask' }, { event: 'delta', text: 'Still ' });
  const interleaved = play(before, event, { event: 'delta', text: 'working' }, event);
  assert.equal(interleaved.busy, true);
  assert.equal(interleaved.messages[1].text, 'Still working');
  assert.equal(interleaved.messages[1].open, true);
  assert.equal(interleaved.messages[2].id, 42);
  const finished = play(interleaved, { event: 'assistant', text: 'Foreground answer' }, { event: 'done' });
  assert.deepEqual(finished.messages.map(m => m.text), ['Ask', 'Foreground answer', 'Background report is ready']);
  assert.equal(finished.busy, false);
  assert.equal(play(empty, { event: 'history', messages: finished.messages }, event).messages.length, 3);
});

test('a scheduled result between submit and user acknowledgement does not duplicate the prompt', () => {
  const c = play(sent(empty, 'Ask'), { event: 'scheduled_result', messageId: 41, text: 'Background report' },
    { event: 'user', messageId: 42, text: 'Ask' });
  assert.deepEqual(c.messages.map(m => [m.id, m.text]), [[42, 'Ask'], [41, 'Background report']]);
  assert.equal(c.busy, true);
});
