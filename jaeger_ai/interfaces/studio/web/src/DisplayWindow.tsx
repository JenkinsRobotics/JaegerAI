// A display window (/?surface=display): the avatar view in a window of its own, with the same buttons as in the
// chat, plus opening the chat and voice mode. It draws the avatar itself, so it does not depend on any other
// window being open. Opened from the avatar view or the Outputs page.
import { useEffect, useState } from "react";
import { type Settings } from "./App";
import { Avatar } from "./Avatar";
import { api } from "./api";
import { Icon } from "./app-shell/AppShell";
import { inVoiceMode, setVoiceMode } from "./voiceMode";
import "./panes.css";
import "./display-window.css";

const openChat = () => {
  const desk = (window as unknown as { pywebview?: { api?: { open_chat?: () => Promise<void> } } }).pywebview?.api;
  if (desk?.open_chat) void desk.open_chat(); else window.open("/?surface=quick", "jaeger-chat", "popup,width=840,height=760");
};

export function DisplayWindow() {
  const [settings, setSettings] = useState<Settings>(), [waiting, setWaiting] = useState(false), [error, setError] = useState("");
  useEffect(() => {
    const read = () => api<Settings>("/api/settings").then(setSettings, () => undefined);   // other windows change them
    read(); const timer = setInterval(read, 3000);
    return () => clearInterval(timer);
  }, []);
  if (!settings) return <div className="operator-page display-window"><p role="status">Waiting for the avatar…</p></div>;
  const voice = inVoiceMode(settings);
  const toggleVoice = async () => {
    setWaiting(true); setError("");
    try { setSettings((await setVoiceMode(!voice)).settings); } catch (e) { setError((e as Error).message); } finally { setWaiting(false); }
  };
  return (
    <div className="operator-page display-window">
      <div className="pane-body">
        <Avatar popped settings={settings.avatar} onSettings={avatar => setSettings({ ...settings, avatar })} extra={<>
          <button type="button" aria-label="Open the chat" title="Open the chat" onClick={openChat}><Icon name="comment" /></button>
          <button type="button" aria-label={voice ? "Leave voice mode" : "Voice mode"} title={voice ? "Leave voice mode" : "Voice mode: hands-free full-duplex conversation"}
            aria-pressed={voice} disabled={waiting} onClick={() => void toggleVoice()}><Icon name="waveform" /></button>
        </>} />
      </div>
      {error ? <p className="display-error" role="alert">{error}</p> : null}
    </div>
  );
}
