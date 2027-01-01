import { setIOSAudioSession } from '../shell/iosBridge.ts';
import type { VoiceDoor } from './voiceSessionClient.ts';
// Standalone full-duplex live voice hook for Home & Droid Face mode.
// Reuses the exact same AudioWorklet VAD + barge-in + Kokoro sentence-streaming TTS pipeline
// as Chat, driving getSharedSpeaker() so Home's Stage animates real-time 5-vowel lip-sync.

import { useCallback, useEffect, useRef, useState } from 'react';
import type { Gateway } from '../gateway/types.ts';
import { getSharedSpeaker } from '../voice.ts';
import {
  createSentenceStreamer,
  createSpeakStreamPlayer,
  pcm16Base64ToWavBlob,
  startVoiceConversation,
  type SentenceStreamer,
  type SpeakStreamPlayer,
  type VoiceConversationHandle,
} from '../voiceConversation.ts';
import { voiceSessionStore } from './voiceSessionStore.ts';

export interface HomeLiveVoiceState {
  active: boolean;
  phase: 'off' | 'connecting' | 'listening' | 'hearing' | 'transcribing' | 'thinking' | 'speaking';
  lastHeard: string;
  lastReply: string;
  error: string;
  toggle: (door?: VoiceDoor) => Promise<boolean>;
  stop: () => void;
  interrupt: () => void;
  speakProactive: (text: string) => boolean;
}

export function useHomeLiveVoice(opts: {
  gateway?: Gateway;
  sessionId?: string | null;
  voiceId?: string;
}): HomeLiveVoiceState {
  const { gateway, sessionId, voiceId } = opts;
  const [active, setActive] = useState(false);
  const [phase, setPhase] = useState<HomeLiveVoiceState['phase']>('off');
  const [lastHeard, setLastHeard] = useState('');
  const [lastReply, setLastReply] = useState('');
  const [error, setError] = useState('');

  const ctlRef = useRef<AbortController | null>(null);
  const convRef = useRef<VoiceConversationHandle | null>(null);
  const ttsRef = useRef<SpeakStreamPlayer | null>(null);
  const streamerRef = useRef<SentenceStreamer | null>(null);
  const unsubEventsRef = useRef<(() => void) | null>(null);
  const activeSessionRef = useRef<string | null>(sessionId ?? null);
  const voiceIdRef = useRef<string>(voiceId ?? '');
  const speakingRef = useRef(false);
  const busyRef = useRef(false);
  const genRef = useRef(0);
  const activeReqIdRef = useRef<string | null>(null);
  const replyAccRef = useRef('');

  activeSessionRef.current = sessionId ?? activeSessionRef.current;
  voiceIdRef.current = voiceId ?? '';

  const interrupt = useCallback(() => {
    genRef.current += 1;
    streamerRef.current?.reset();
    ttsRef.current?.bargeIn();
    getSharedSpeaker().stop();
    if (typeof window !== 'undefined' && speakingRef.current) {
      window.speechSynthesis?.cancel();
    }
    speakingRef.current = false;
    if (activeReqIdRef.current && activeSessionRef.current) {
      void gateway?.cancelRun?.(activeSessionRef.current).catch(() => undefined);
    }
    activeReqIdRef.current = null;
  }, [gateway]);

  const stop = useCallback(() => {
    interrupt();
    if (ctlRef.current) setIOSAudioSession('idle');
    ctlRef.current?.abort();
    ctlRef.current = null;
    if (convRef.current) {
      const h = convRef.current;
      convRef.current = null;
      void h.stop();
    }
    if (ttsRef.current) {
      ttsRef.current.close();
      ttsRef.current = null;
    }
    streamerRef.current = null;
    unsubEventsRef.current?.();
    unsubEventsRef.current = null;
    busyRef.current = false;
    setActive(false);
    setPhase('off');
    voiceSessionStore.updateSignals({ voicePhase: 'off', turnState: '' });
    void voiceSessionStore.close();
  }, [interrupt]);

  useEffect(() => {
    const onHide = () => {
      if (document.hidden && ctlRef.current) stop();
    };
    document.addEventListener('visibilitychange', onHide);
    return () => {
      document.removeEventListener('visibilitychange', onHide);
      if (ctlRef.current) stop();
    };
  }, [stop]);

  const start = useCallback(async (door: VoiceDoor = 'composer') => {
    stop();
    const api = gateway?.composer;
    if (!gateway || !api || typeof navigator === 'undefined' || !navigator.mediaDevices) {
      setError('Live microphone capture is unavailable in this browser.');
      return false;
    }

    // Unlock Web Audio synchronously inside the user tap gesture so iOS WKWebView never mutes TTS playback
    getSharedSpeaker().unlock();

    const ctl = new AbortController();
    ctlRef.current = ctl;
    const { signal } = ctl;
    setError('');
    setActive(true);
    setPhase('connecting');

    try {
      if (api.microphoneEnabled && !(await api.microphoneEnabled())) {
        throw new Error('Enable the microphone in Jaeger AI setup before starting live voice.');
      }
      if (signal.aborted) return false;

      // Resolve or create the primary dispatcher (Ares / jaeger) home session so SI voice pulls Ares by default
      let targetSid = activeSessionRef.current;
      if (!targetSid) {
        const sessions = await gateway.listSessions().catch(() => []);
        if (signal.aborted) return false;
        const primarySession =
          sessions.find((s) => s.isHome || s.agentId === 'jaeger' || s.agentId === 'ares') ?? sessions[0];
        targetSid = primarySession?.sessionId ?? null;
        if (!targetSid) {
          const created = await gateway.createSession();
          if (signal.aborted) return false;
          targetSid = created.sessionId;
        }
        activeSessionRef.current = targetSid;
      }

      const rec = await voiceSessionStore.openDoor(door, targetSid ?? undefined);
      if (signal.aborted) return false;
      if (!rec) throw new Error(voiceSessionStore.getSnapshot().error || 'Could not open the voice session.');
      if (rec.session_id) activeSessionRef.current = rec.session_id;

      // Subscribe the gateway WebSocket to the active session so Ares's streaming deltas reach TTS
      if (activeSessionRef.current) {
        await gateway.openSession(activeSessionRef.current).catch(() => undefined);
      }
      if (signal.aborted) return false;

      const speaker = getSharedSpeaker();
      ttsRef.current = createSpeakStreamPlayer({
        openSocket: api.openSpeakStream,
        fallbackSpeak: api.speak
          ? (text, v, sig) => api.speak!(text, { voice: v, format: 'pcm', signal: sig })
          : undefined,
        playPcm: (pcm, rate) => speaker.play(pcm, rate),
        stopPlayback: () => speaker.stop(),
      });

      streamerRef.current = createSentenceStreamer({
        synthesize: async (sentence) => {
          if (api.openSpeakStream || api.speak) {
            await ttsRef.current!.speakSentence(sentence, voiceIdRef.current);
          }
          return {};
        },
        playPcm: (pcm, rate) => speaker.play(pcm, rate),
        onSpeakingChange: (isSpk) => {
          speakingRef.current = isSpk;
          if (!signal.aborted) {
            const next = isSpk ? 'speaking' : 'listening';
            setPhase(next);
            voiceSessionStore.updateSignals({ voicePhase: next });
          }
        },
      });

      // Subscribe to Gateway answer deltas so spoken sentences stream with minimal latency
      unsubEventsRef.current = gateway.onEvent((ev) => {
        if (signal.aborted) return;
        if (ev.type === 'message.delta' && ev.channel === 'answer') {
          if (activeReqIdRef.current && ev.requestId && ev.requestId !== activeReqIdRef.current) return;
          replyAccRef.current += ev.delta;
          setLastReply(replyAccRef.current);
          streamerRef.current?.pushDelta(ev.delta);
        } else if (ev.type === 'message.complete') {
          if (activeReqIdRef.current && ev.requestId && ev.requestId !== activeReqIdRef.current) return;
          const finalContent = ev.content || replyAccRef.current;
          if (finalContent) setLastReply(finalContent);
          streamerRef.current?.flush(finalContent);
          busyRef.current = false;
          activeReqIdRef.current = null;
          voiceSessionStore.updateSignals({ turnState: '' });
        } else if (ev.type === 'error') {
          busyRef.current = false;
          activeReqIdRef.current = null;
          setError(ev.message || 'Voice turn failed');
        }
      });

      const handle = await startVoiceConversation({
        isSpeaking: () => speakingRef.current || speaker.playing(),
        isBusy: () => busyRef.current,
        onVadState: (vad) => {
          if (signal.aborted) return;
          if (vad === 'hearing') {
            setPhase('hearing');
            voiceSessionStore.updateSignals({ voicePhase: 'listening' });
          } else if (!speakingRef.current && !busyRef.current) {
            setPhase('listening');
            voiceSessionStore.updateSignals({ voicePhase: 'listening' });
          }
        },
        onBargeIn: () => {
          if (signal.aborted) return;
          interrupt();
          setPhase('hearing');
          voiceSessionStore.updateSignals({ voicePhase: 'listening' });
        },
        onUtterance: (pcmBase64) => {
          if (signal.aborted) return;
          const myGen = genRef.current;
          busyRef.current = true;
          setPhase('transcribing');
          voiceSessionStore.updateSignals({ voicePhase: 'transcribing' });
          const wav = pcm16Base64ToWavBlob(pcmBase64, 16000);
          void api
            .transcribe(wav, signal)
            .then(async (heard) => {
              if (signal.aborted || myGen !== genRef.current) {
                busyRef.current = false;
                return;
              }
              const clean = heard.trim();
              if (!clean) {
                busyRef.current = false;
                setPhase('listening');
                voiceSessionStore.updateSignals({ voicePhase: 'listening' });
                return;
              }
              setLastHeard(clean);
              replyAccRef.current = '';
              setLastReply('');
              setPhase('thinking');
              voiceSessionStore.updateSignals({ voicePhase: 'thinking', turnState: 'thinking' });
              const sid = activeSessionRef.current;
              if (!sid) {
                busyRef.current = false;
                setError('No active session available for voice reply.');
                return;
              }
              const reqId = await gateway.send(sid, clean);
              activeReqIdRef.current = reqId || null;
            })
            .catch((err) => {
              busyRef.current = false;
              if (signal.aborted) return;
              const msg = err instanceof Error ? err.message : '';
              if (/silence|non-speech|background audio|no speech/i.test(msg)) {
                setPhase('listening');
                voiceSessionStore.updateSignals({ voicePhase: 'listening' });
                return;
              }
              setError(msg || 'Could not transcribe voice input.');
              setPhase('listening');
            });
        },
      });

      if (signal.aborted) {
        await handle.stop();
        return false;
      }
      convRef.current = handle;
      setPhase('listening');
      voiceSessionStore.updateSignals({ voicePhase: 'listening' });
      return true;
    } catch (err) {
      if (signal.aborted) return false;
      setError(err instanceof Error ? err.message : 'Could not start live voice.');
      stop();
      return false;
    }
  }, [gateway, interrupt, stop]);

  const toggle = useCallback(async (door?: VoiceDoor) => {
    if (active) {
      stop();
      return false;
    }
    return start(door);
  }, [active, start, stop]);

  const speakProactive = useCallback((text: string): boolean => {
    const clean = text.trim();
    if (!clean || !ctlRef.current || ctlRef.current.signal.aborted) return false;
    if (busyRef.current || speakingRef.current || phase === 'hearing' || phase === 'transcribing') {
      return false;
    }
    if (!streamerRef.current) return false;
    setLastReply(clean);
    streamerRef.current.flush(clean);
    return true;
  }, [phase]);

  return {
    active,
    phase,
    lastHeard,
    lastReply,
    error,
    toggle,
    stop,
    interrupt,
    speakProactive,
  };
}
