import assert from 'node:assert/strict';
import { describe, it } from 'node:test';
import { translateEvent } from '../gateway/index.ts';
import { emptyState, reduce, type ChatState } from './state.ts';

describe('Intelligent Group Chat state & wire events', () => {
  it('handles simultaneous multi-agent group.typing and clears on message.complete', () => {
    const drafts = new Map<string, { answer: string; reasoning: string }>();
    const events = translateEvent(
      {
        event: 'group.typing',
        seq: 1,
        session_id: 'sess_grp_1',
        payload: {
          request_id: 'req_1',
          mode: 'independent',
          typing_agents: [
            { agent_id: 'alpha', name: 'Alpha', phase: 'thinking' },
            { agent_id: 'jaeger', name: 'Ares', phase: 'thinking' },
          ],
        },
      },
      drafts,
    );
    assert.equal(events.length, 1);
    assert.equal(events[0]?.type, 'group.typing');

    let state: ChatState = { ...emptyState(), sessionId: 'sess_grp_1' };
    state = reduce(state, { ...events[0]!, sessionId: 'sess_grp_1' });
    assert.deepEqual(state.groupTyping.map((a) => a.name), ['Alpha', 'Ares']);

    state = reduce(state, { type: 'message.complete', sessionId: 'sess_grp_1', requestId: 'req_1', content: 'Done' });
    assert.deepEqual(state.groupTyping, []);
  });

  it('patches live message reactions and room settings updates', () => {
    const drafts = new Map<string, { answer: string; reasoning: string }>();
    let state: ChatState = reduce(
      { ...emptyState(), sessionId: 'sess_grp_2' },
      {
        type: 'history',
        sessionId: 'sess_grp_2',
        messages: [{ id: '42', role: 'assistant', content: 'Consensus answer', createdAt: 1000, metadata: { sender_id: 'alpha', sender_name: 'Alpha' } }],
      },
    );

    const [rxEvent] = translateEvent(
      {
        event: 'group.reaction',
        seq: 2,
        session_id: 'sess_grp_2',
        payload: {
          group_id: 'grp_2',
          message_id: '42',
          reactions: [{ emoji: '👍', count: 1, actors: [{ id: 'jaeger', name: 'Ares' }] }],
        },
      },
      drafts,
    );
    state = reduce(state, { ...rxEvent!, sessionId: 'sess_grp_2' });
    const row = state.rows[0];
    assert.equal(row?.kind === 'message' && Array.isArray(row.metadata?.reactions) ? row.metadata.reactions.length : 0, 1);

    const [cfgEvent] = translateEvent(
      {
        event: 'group.settings_updated',
        seq: 3,
        session_id: 'sess_grp_2',
        payload: {
          group_id: 'grp_2',
          settings: { conversation_mode: 'debate', room_paused: false },
        },
      },
      drafts,
    );
    state = reduce(state, { ...cfgEvent!, sessionId: 'sess_grp_2' });
    assert.equal(state.groupSettings?.conversation_mode, 'debate');
  });
});
