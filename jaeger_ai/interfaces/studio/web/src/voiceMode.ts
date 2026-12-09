// Voice mode: hands-free full-duplex voice conversation (routed through HostFullDuplexController on macOS).
import { type Settings, type State } from "./App";
import { api } from "./api";

export const inVoiceMode = (settings: Settings) => settings.voice.enabled && settings.voice.microphone_enabled;
export const setVoiceMode = (on: boolean) => api<{ settings: Settings; state: State }>("/api/chat/settings",
  { voice: on ? { enabled: true, microphone_enabled: true, speak_replies: true } : { microphone_enabled: false } });
