import {settingsTarget} from './catalog';
import { SettingsPage } from "../SettingsPage";
export function Embodiment() {
  return (
    <SettingsPage
      title="Models & embodiment"
      hint="One primary agent, with optional voice, avatar and robot capabilities."
    >
      {[
        [
          "Primary model",
          "Choose a local or cloud model. Local Gemma remains the default.",
          "models",
        ],
        [
          "Runtime and resource limits",
          "Context, GPU layers, sampling, token budgets and timeouts.",
          "runtime-settings",
        ],
        [
          "Voice and hearing",
          "Speech, transcription and audio devices.",
          "voice",
        ],
        [
          "Perception",
          "Audio modes, wake phrase, interruption and vision projector settings.",
          "audio-settings",
        ],
        [
          "Avatar packs",
          "Choose a character and representation from the pack library.",
          "avatars",
        ],
        [
          "Avatar output",
          "Renderer, resolution, frame rate and customizable accent.",
          "avatar-settings",
        ],
        [
          "Robot and devices",
          "Inspect available hardware capabilities, health and installed modules.",
          "device",
        ],
        [
          "Stream Deck cockpit",
          "Customize the 15-key physical Droid console, standby photos, slideshow and brightness.",
          "stream-deck",
        ],
        [
          "Display channels",
          "Configure physical screens, LED and video outputs.",
          "outputs",
        ],
        [
          "Connected worlds",
          "Minecraft and other external embodiments connect through their installed bridge and explicit tool grants.",
          "config-integrations",
        ],
      ].map(([title, text, page]) => (
        <section key={title} className="settings-section">
          <h2>{title}</h2>
          <p>{text}</p>
          <a href={"#" + settingsTarget(page)}>Open {title.toLowerCase()} →</a>
        </section>
      ))}
    </SettingsPage>
  );
}
