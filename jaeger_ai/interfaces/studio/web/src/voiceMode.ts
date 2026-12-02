// Voice mode: the agent listens on the microphone and answers aloud, in turns (half duplex).
import { type Settings, type State } from "./App";
import { api } from "./api";

export const inVoiceMode = (settings: Settings) => settings.voice.enabled && settings.voice.microphone_enabled;
export const setVoiceMode = (on: boolean) => api<{ settings: Settings; state: State }>("/api/chat/settings",
  { voice: on ? { enabled: true, microphone_enabled: true, speak_replies: true } : { microphone_enabled: false } });
