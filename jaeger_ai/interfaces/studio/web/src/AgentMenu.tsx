/** The robot's own menu at the foot of the rail: its state now, and the switches a person reaches for most. */
import { useState } from "react";
import { type Settings, type State } from "./App";
import { api } from "./api";
import { AgentIcon } from "./AgentIcon";

export function AgentMenu({ state, settings, onSaved }: {
  state: State;
  settings: Settings;
  onSaved: (settings: Settings, state?: State) => void;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [powerPending, setPowerPending] = useState(false);
  const [powerNotice, setPowerNotice] = useState("");
  const [powerError, setPowerError] = useState("");
  const run = async (work: () => Promise<void>) => {
    setBusy(true); setError("");
    try { await work(); } catch (e) { setError((e as Error).message); } finally { setBusy(false); }
  };
  const speaking = settings.voice.enabled && settings.voice.speak_replies !== false;
  const hearing = settings.voice.enabled && settings.voice.microphone_enabled;
  // A patch of speak_replies alone is applied without reloading the agent (the server turns the voice pipeline on for it).
  const voice = (patch: Partial<Settings["voice"]>) => run(async () => {
    const result = await api<{ settings: Settings; state: State }>("/api/chat/settings", { voice: patch });
    onSaved(result.settings, result.state);
  });
  const animate = (on: boolean) => run(async () => {
    const avatar = { ...settings.avatar, enabled: on };
    await api("/api/avatar/settings", avatar);
    onSaved({ ...settings, avatar });
  });
  const stopped = ["stopped", "offline"].includes(state.status);
  const power = async () => {
    setPowerPending(true);
    setPowerError("");
    setPowerNotice(stopped ? "Requesting start…" : "Requesting stop…");
    try {
      const result = await api<{ ok?: boolean; error?: string }>(stopped ? "/api/start" : "/api/stop", {});
      if (!result.ok) throw new Error(result.error || (stopped ? "Could not start the agent." : "Could not request a stop."));
      setPowerNotice(stopped ? "Start requested." : "Stop requested. Automatic work is paused.");
    } catch (failure) {
      setPowerNotice("");
      setPowerError((failure as Error).message);
    } finally {
      setPowerPending(false);
    }
  };
  const line = (label: string, on: boolean, change: (on: boolean) => void) => (
    <div className="nx-pop-line"><span>{label}</span>
      <button type="button" role="switch" className="nx-switch" aria-checked={on} aria-label={label} disabled={busy || powerPending} onClick={() => change(!on)} /></div>);
  return <>
    <div className="nx-pop-head agent-profile-heading"><AgentIcon name={state.robot_name} avatar={settings.avatar} pack={settings.appearance.agent_icon_pack} /><b>{state.robot_name}</b></div>
    <div className="nx-pop-line"><span>Status</span><span className="nx-pill" data-connection={state.ready ? "connected" : "waiting"}>{state.status}</span></div>
    <div className="nx-pop-line"><span>Model</span><span title={state.model}>{state.model || "not chosen"}</span></div>
    <span className="nx-sep" />
    {line("Speak replies", speaking, on => voice({ speak_replies: on }))}
    {line("Listen on the microphone", hearing, on => voice(on ? { enabled: true, microphone_enabled: true, speak_replies: speaking } : { microphone_enabled: false }))}
    {line("Avatar animation", settings.avatar.enabled, animate)}
    <span className="nx-sep" />
    <button type="button" className="nx-row" disabled={powerPending || (stopped && busy)} onClick={() => void power()}>
      {stopped ? "Start agent" : "Stop agent work"}</button>
    {powerNotice && <div className="nx-pop-feedback" role="status">{powerNotice}</div>}
    {powerError && <div className="nx-pop-feedback" role="alert">{powerError}</div>}
    {error && <div className="nx-pop-feedback" role="alert">{error}</div>}
  </>;
}
