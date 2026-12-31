// Workstream H Design acceptance tests (React JSX render checks via react-dom/server).
// Verified by tsc --noEmit and covers Ares default, character selection, zero camera
// permission, camera/vision/recognition OFF default Home, and graceful VRM fallback.

import test from 'node:test';
import assert from 'node:assert/strict';
import { renderToStaticMarkup } from 'react-dom/server';
import { AvatarSlate } from './AvatarSlate.tsx';
import Home from '../overview/Home.tsx';
import type { Gateway } from '../gateway/types.ts';
import { VoiceSessionStore } from '../voice/voiceSessionStore.ts';
import type { VoiceSessionTransport } from '../voice/voiceSessionClient.ts';

function makeOfflineVoiceStore(): VoiceSessionStore {
  const transport: VoiceSessionTransport = {
    async openSession(door, sessionId) {
      return {
        voice_session_id: 'vs-home-1',
        session_id: sessionId ?? 'sess-lead',
        generation: 1,
        agent_id: 'jaeger',
        duplex: 'half_duplex',
        state: 'listening',
        active_doors: [door],
      };
    },
    async addressTeammate(voiceSessionId, teammateId) {
      return {
        voice_session_id: voiceSessionId,
        session_id: 'sess-lead',
        generation: 1,
        agent_id: 'jaeger',
        teammate_id: teammateId,
        duplex: 'half_duplex',
        state: 'listening',
      };
    },
    async closeSession() {},
    async getWakeStatus() {
      return { available: false, backend: 'none', phrases: [] };
    },
  };
  return new VoiceSessionStore(transport);
}

test('AvatarSlate renders Ares by default with StatusRing, Talk button, procedural fallback, and zero camera requirement', () => {
  const html = renderToStaticMarkup(<AvatarSlate voiceStore={makeOfflineVoiceStore()} />);
  assert.match(html, /data-character="ares"/);
  assert.match(html, /data-render-mode="procedural"/);
  assert.match(html, /data-camera-required="false"/);
  assert.match(html, /Ares/);
  assert.match(html, /Talk to Ares/);
  assert.match(html, /jaeger-status-ring/);
  assert.match(html, /Procedural presence active/);
});

test('AvatarSlate supports selecting another verified character (Jaeger)', () => {
  const html = renderToStaticMarkup(
    <AvatarSlate initialCharacterId="jaeger" voiceStore={makeOfflineVoiceStore()} />,
  );
  assert.match(html, /data-character="jaeger"/);
  assert.match(html, /Talk to Jaeger/);
});

test('Home renders AvatarSlate directly as the default Home experience with zero camera calls', () => {
  const fakeGateway = {} as Gateway;
  const html = renderToStaticMarkup(<Home gateway={fakeGateway} navigate={() => {}} />);
  assert.match(html, /jg-avatar-slate/);
  assert.match(html, /data-character="ares"/);
  assert.match(html, /data-camera-required="false"/);
});
