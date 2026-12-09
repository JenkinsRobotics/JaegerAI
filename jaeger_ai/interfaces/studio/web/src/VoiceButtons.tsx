/** The composer's two voice buttons: a microphone that writes what you say into the message, and voice mode,
 *  which drives Jaeger's unified full-duplex audio engine (with automatic half-duplex fallback off-macOS). */
import { useEffect, useRef, useState } from "react";
import { type Settings, type State } from "./App";
import { api } from "./api";
import { Icon } from "./app-shell/AppShell";
import { inVoiceMode, setVoiceMode } from "./voiceMode";

export function VoiceButtons({ settings, busy, onText, onSaved, onError, beforeVoice }: {
  settings: Settings;
  busy: boolean;
  /** Words to put at the end of the message being written. */
  onText: (text: string) => void;
  onSaved: (settings: Settings, state: State) => void;
  onError: (message: string) => void;
  /** Launchers select their conversation before enabling the shared microphone. */
  beforeVoice?: () => Promise<void>;
}) {
  const ownsRecording = useRef(false);
  const mounted = useRef(true);
  useEffect(() => { mounted.current = true; return () => {
    mounted.current = false;
    if (ownsRecording.current) { ownsRecording.current = false; void api("/api/dictate/cancel", {}).catch(() => {}); }
  }; }, []);
  const [recording, setRecording] = useState(false);
  const [waiting, setWaiting] = useState(false);
  const voiceMode = inVoiceMode(settings);
  const run = async (work: () => Promise<void>) => {
    setWaiting(true);
    onError("");
    try {
      await work();
    } catch (error) {
      if (mounted.current) {
        onError((error as Error).message);
        setRecording(false);
      }
    } finally {
      if (mounted.current) setWaiting(false);
    }
  };
  const dictate = () => run(async () => {
    if (!recording) {
      await api("/api/dictate/start", {});
      if (!mounted.current) { await api("/api/dictate/cancel", {}); return; }
      ownsRecording.current = true; setRecording(true); return;
    }
    ownsRecording.current = false;
    setRecording(false);
    const heard = await api<{ text: string }>("/api/dictate/stop", {});
    if (mounted.current && heard.text) onText(heard.text);
  });
  const mode = () => run(async () => {
    if (!voiceMode) await beforeVoice?.();
    if (!mounted.current) return;
    const result = await setVoiceMode(!voiceMode);
    onSaved(result.settings, result.state);
  });
  return <>
    <button type="button" className="composer-icon composer-dictate" data-recording={recording ? "" : undefined} aria-pressed={recording} disabled={waiting || voiceMode}
      aria-label={recording ? "Stop and write what I said" : "Dictate"} title={voiceMode ? "Voice mode is listening" : recording ? "Stop and write what I said" : "Dictate: speak, and it is written into the message"}
      onClick={dictate}><Icon name="mic" /></button>
    <button type="button" className={`composer-icon composer-voice${voiceMode ? " on" : ""}`} aria-pressed={voiceMode} disabled={waiting || recording || (busy && !voiceMode)}
      aria-label={voiceMode ? "Leave voice mode" : "Voice mode"} title={voiceMode ? "Leave voice mode" : "Voice mode: hands-free full-duplex conversation"}
      onClick={mode}><Icon name="waveform" /></button>
  </>;
}
