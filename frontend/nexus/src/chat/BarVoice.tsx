import { useEffect, useRef, useState } from 'react';
import { openWakeStream, type WakeStreamHandle } from '../voice/voiceSessionClient';
import { voiceSessionStore } from '../voice/voiceSessionStore';
import type { Gateway } from '../gateway/index.ts';
import type { ChatState } from './state.ts';
import { wakeCommand } from './bar.ts';
import {
  cleanSpeechText,
  createSentenceStreamer,
  createSpeakStreamPlayer,
  pcm16Base64ToWavBlob,
  startVoiceConversation,
  type SentenceStreamer,
  type SpeakStreamPlayer,
  type VoiceConversationHandle,
} from '../voiceConversation.ts';
import { getSharedSpeaker } from '../voice.ts';

type Mode = 'dictate' | 'talk' | 'wake';

export function useBarVoice(
  state: ChatState,
  api: Gateway['composer'],
  notice: (s: string) => void,
  insert: (s: string) => void,
  send: (s: string) => Promise<boolean> | void,
  onStop?: () => void,
) {
  const [mode, setMode] = useState<Mode | null>(null);
  const [phase, setPhase] = useState('');
  const [read, setRead] = useState(false);
  const [voices, setVoices] = useState<SpeechSynthesisVoice[]>([]);
  const [voice, select] = useState('');

  const session = useRef(state.sessionId);
  const active = useRef<AbortController | null>(null);
  const rec = useRef<MediaRecorder | null>(null);
  const conv = useRef<VoiceConversationHandle | null>(null);
  const wakeStream = useRef<WakeStreamHandle | null>(null);
  const ttsPlayer = useRef<SpeakStreamPlayer | null>(null);
  const streamer = useRef<SentenceStreamer | null>(null);
  const latest = useRef({ state, send, insert, onStop, api, voice, mode, read });
  latest.current = { state, send, insert, onStop, api, voice, mode, read };

  const speaking = useRef(false);
  const transcribing = useRef(false);
  const generation = useRef(0);
  const streamedReqId = useRef<string | null>(null);
  const streamedOffset = useRef(0);

  function ensureTtsPipeline() {
    const speaker = getSharedSpeaker();
    if (!ttsPlayer.current) {
      ttsPlayer.current = createSpeakStreamPlayer({
        openSocket: latest.current.api?.openSpeakStream,
        fallbackSpeak: latest.current.api?.speak
          ? (text, v, signal) => latest.current.api!.speak!(text, { voice: v, format: 'pcm', signal })
          : undefined,
        playPcm: (pcm, rate) => speaker.play(pcm, rate),
        stopPlayback: () => speaker.stop(),
      });
    }
    if (!streamer.current) {
      streamer.current = createSentenceStreamer({
        synthesize: async (sentence) => {
          const curApi = latest.current.api;
          if (curApi?.openSpeakStream || curApi?.speak) {
            await ttsPlayer.current!.speakSentence(sentence, latest.current.voice);
            return {};
          }
          return {};
        },
        playPcm: (pcm, rate) => speaker.play(pcm, rate),
        onSpeakingChange: (isSpk) => {
          speaking.current = isSpk;
          if (latest.current.mode === 'talk') {
            setPhase(isSpk ? 'Speaking…' : 'Listening (full-duplex)…');
          }
        },
      });
    }
    return { speaker, player: ttsPlayer.current, sentenceStreamer: streamer.current };
  }

  function interruptSpeech() {
    generation.current++;
    streamer.current?.reset();
    ttsPlayer.current?.bargeIn();
    getSharedSpeaker().stop();
    if (speaking.current) window.speechSynthesis?.cancel();
    speaking.current = false;
  }

  function cancel() {
    interruptSpeech();
    if (rec.current && rec.current.state !== 'inactive') {
      try { rec.current.stop(); } catch { /* already stopped */ }
    }
    rec.current = null;
    if (conv.current) {
      const handle = conv.current;
      conv.current = null;
      void handle.stop();
    }
    if (ttsPlayer.current) {
      ttsPlayer.current.close();
      ttsPlayer.current = null;
    }
    streamer.current = null;
    active.current?.abort();
    active.current = null;
    transcribing.current = false;
    streamedReqId.current = null;
    streamedOffset.current = 0;
  }

  function stop() {
    cancel();
    setMode(null);
    setPhase('');
  }

  useEffect(() => {
    const synth = window.speechSynthesis;
    const load = () => setVoices((synth?.getVoices() ?? []).filter((v) => v.localService));
    load();
    synth?.addEventListener('voiceschanged', load);
    const hide = () => { if (document.hidden) stop(); };
    document.addEventListener('visibilitychange', hide);
    window.addEventListener('pagehide', stop);
    return () => {
      cancel();
      document.removeEventListener('visibilitychange', hide);
      window.removeEventListener('pagehide', stop);
      synth?.removeEventListener('voiceschanged', load);
    };
  }, []);

  useEffect(() => {
    if (session.current !== state.sessionId) {
      if (session.current !== null || mode !== 'talk') stop();
      session.current = state.sessionId;
    }
  }, [state.sessionId]);

  async function startFullDuplexTalk(ctl: AbortController) {
    const { signal } = ctl;
    const curApi = latest.current.api;
    if (!curApi || !navigator.mediaDevices) throw new Error('Full-duplex voice is unavailable here.');
    if (!(await curApi.microphoneEnabled?.())) {
      throw new Error('Enable the microphone in JaegerAI setup before starting Talk mode.');
    }
    if (signal.aborted) return;

    const { speaker } = ensureTtsPipeline();
    const handle = await startVoiceConversation({
      isSpeaking: () => speaking.current || speaker.playing(),
      isBusy: () => Boolean(latest.current.state.pending) || transcribing.current,
      onVadState: (vad) => {
        if (signal.aborted) return;
        if (vad === 'hearing') setPhase('Hearing you…');
        else if (!speaking.current && !transcribing.current && !latest.current.state.pending) {
          setPhase('Listening (full-duplex)…');
        }
      },
      onBargeIn: () => {
        if (signal.aborted) return;
        interruptSpeech();
        if (latest.current.state.pending) {
          latest.current.onStop?.();
        }
        setPhase('Hearing you…');
      },
      onUtterance: (pcmBase64) => {
        if (signal.aborted) return;
        const uttGen = generation.current;
        transcribing.current = true;
        setPhase('Transcribing…');
        const wavBlob = pcm16Base64ToWavBlob(pcmBase64, 16000);
        void latest.current.api?.transcribe(wavBlob, signal)
          .then(async (text) => {
            transcribing.current = false;
            if (signal.aborted || uttGen !== generation.current) return;
            const clean = text.trim();
            if (!clean) {
              setPhase('Listening (full-duplex)…');
              return;
            }
            setPhase('Waiting for Jaeger…');
            const sent = await latest.current.send(clean);
            if (sent === false && !signal.aborted) {
              latest.current.insert(clean);
              setPhase('Listening (full-duplex)…');
            }
          })
          .catch((e) => {
            transcribing.current = false;
            if (signal.aborted) return;
            const msg = e instanceof Error ? e.message : '';
            if (/silence|non-speech|background audio|no speech/i.test(msg)) {
              setPhase('Listening (full-duplex)…');
              return;
            }
            notice(msg || 'Transcription failed');
            setPhase('Listening (full-duplex)…');
          });
      },
    });
    if (signal.aborted) {
      await handle.stop();
      return;
    }
    conv.current = handle;
    setPhase('Listening (full-duplex)…');
  }

  async function start(kind: Mode) {
    cancel();
    const ctl = new AbortController();
    active.current = ctl;
    const { signal } = ctl;
    setMode(kind);
    setPhase('Connecting…');
    try {
      if (kind === 'talk') {
        void voiceSessionStore.openDoor('composer');
        await startFullDuplexTalk(ctl);
        return;
      }
      if (kind === 'wake') {
        setPhase('Listening for “Hey Jaeger”');
        wakeStream.current = openWakeStream(
          () => {
            if (signal.aborted) return;
            void voiceSessionStore.openDoor('wake');
            void start('talk');
          },
          (err) => {
            if (!signal.aborted) notice(err.message);
          },
        );
        return;
      }
      if (!api || !navigator.mediaDevices || !window.MediaRecorder) {
        throw new Error('Voice recording is unavailable here.');
      }
      if (!(await api.microphoneEnabled?.())) {
        throw new Error('Enable the microphone in JaegerAI setup before recording.');
      }
      if (signal.aborted) return;
      const stream = await navigator.mediaDevices.getUserMedia({
        audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true },
      });
      const release = () => stream.getTracks().forEach((t) => t.stop());
      if (signal.aborted) { release(); return; }
      signal.addEventListener('abort', release, { once: true });
      const recorder = new MediaRecorder(stream, { audioBitsPerSecond: 64000 });
      rec.current = recorder;
      const parts: Blob[] = [];
      const clip = await new Promise<Blob>((resolve, reject) => {
        let settled = false;
        const finish = (fn: () => void) => {
          if (settled) return;
          settled = true;
          clearTimeout(timer);
          fn();
        };
        const onAbort = () => {
          if (recorder.state !== 'inactive') {
            try { recorder.stop(); } catch { /* ignore */ }
          }
          finish(() => resolve(new Blob([], { type: recorder.mimeType })));
        };
        const timer = setTimeout(() => {
          if (recorder.state === 'recording') recorder.stop();
        }, 19000);
        signal.addEventListener('abort', onAbort, { once: true });
        recorder.ondataavailable = (e) => parts.push(e.data);
        recorder.onstop = () => {
          signal.removeEventListener('abort', onAbort);
          finish(() => resolve(new Blob(parts, { type: recorder.mimeType })));
        };
        recorder.onerror = () => {
          signal.removeEventListener('abort', onAbort);
          finish(() => reject(new Error('Recording failed.')));
        };
        recorder.start();
        setPhase('Listening…');
      });
      release();
      if (signal.aborted) return;
      setPhase('Transcribing…');
      const text = await api.transcribe(clip, signal);
      if (signal.aborted) return;
      latest.current.insert(text);
      stop();
    } catch (e) {
      if (!signal.aborted) {
        stop();
        notice(e instanceof Error ? e.message : 'Microphone unavailable');
      }
    }
  }

  // Stream incremental LLM answer deltas into Kokoro MLX sentence streamer during Talk / Read mode
  useEffect(() => {
    if (!read && mode !== 'talk') return;
    if (document.hidden) return;
    const pending = state.pending;
    if (!pending) return;
    const curApi = latest.current.api;
    if (!curApi?.openSpeakStream && !curApi?.speak) return;

    if (streamedReqId.current !== pending.requestId) {
      streamedReqId.current = pending.requestId;
      streamedOffset.current = 0;
      streamer.current?.reset();
    }
    const delta = pending.answer.slice(streamedOffset.current);
    if (!delta) return;
    streamedOffset.current = pending.answer.length;
    const { sentenceStreamer } = ensureTtsPipeline();
    sentenceStreamer.pushDelta(delta);
  }, [state.pending?.requestId, state.pending?.answer, read, mode]);

  // Flush final sentence on reply completion (or fall back to window.speechSynthesis if gateway TTS unavailable)
  const last = state.rows.at(-1);
  const previous = useRef(last?.id);
  useEffect(() => {
    const old = previous.current;
    previous.current = last?.id;
    if (!last || last.id === old || last.kind !== 'reply' || (!read && mode !== 'talk')) return;
    if (last.status !== 'complete' || !last.answer) {
      if (mode !== 'talk') stop();
      return;
    }
    if (document.hidden) return;

    const curApi = latest.current.api;
    if (curApi?.openSpeakStream || curApi?.speak) {
      const { sentenceStreamer } = ensureTtsPipeline();
      if (streamedReqId.current === last.requestId && streamedOffset.current > 0) {
        const tail = last.answer.slice(streamedOffset.current);
        if (tail) sentenceStreamer.pushDelta(tail);
        sentenceStreamer.flush();
      } else {
        sentenceStreamer.flush(last.answer);
      }
      streamedReqId.current = null;
      streamedOffset.current = 0;
      return;
    }

    // Graceful fallback to browser SpeechSynthesis only if gateway Kokoro TTS is unavailable
    const output = voices.find((v) => v.voiceURI === voice) ?? voices.find((v) => v.lang.startsWith('en')) ?? voices[0];
    if (!output) {
      notice('No local speech voice available.');
      if (mode !== 'talk') stop();
      return;
    }
    const token = ++generation.current;
    const spoken = cleanSpeechText(last.answer);
    if (!spoken) return;
    const speech = new SpeechSynthesisUtterance(spoken);
    speech.voice = output;
    speaking.current = true;
    if (mode === 'talk') setPhase('Speaking…');
    speech.onend = () => {
      if (token !== generation.current) return;
      speaking.current = false;
      if (latest.current.mode === 'talk') setPhase('Listening (full-duplex)…');
    };
    speech.onerror = () => {
      if (token === generation.current && speaking.current) {
        speaking.current = false;
        notice('Speech playback unavailable.');
      }
    };
    window.speechSynthesis.speak(speech);
  }, [last, read, mode, voices, voice]);

  return {
    mode,
    phase,
    start,
    stop,
    read,
    setRead,
    voice,
    select,
    voices,
    finish: () => {
      if (mode === 'talk' && conv.current) {
        conv.current.flushUtterance();
      } else if (rec.current?.state === 'recording') {
        rec.current.stop();
      }
    },
  };
}
