/** Select a pack portrait without restarting the primary agent. */
import { useEffect, useState } from "react";
import { AgentIcon } from "../AgentIcon";
import { api } from "../api";
import { packs, type Pack } from "../robot/packs";
import { Card, Field } from "./controls";
import type { PageProps } from "./usePageControls";

export function AgentIconSettings({ settings, setSettings, act }: PageProps) {
  const saved = settings.appearance.agent_icon_pack || "";
  const [selected, setSelected] = useState(saved);
  const [choices, setChoices] = useState<Pack[]>([]);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  useEffect(() => setSelected(saved), [saved]);
  useEffect(() => {
    let live = true;
    setError("");
    packs().then(rows => {
      if (live) setChoices(rows.filter(row => row.card).sort((a, b) => a.name.localeCompare(b.name)));
    }).catch(e => { if (live) setError(String(e)); });
    return () => { live = false; };
  }, [settings.avatar.library_dir]);
  return <Card title="Agent icon">
    <div className="agent-profile-preview">
      <AgentIcon name={settings.robot_name} avatar={settings.avatar} pack={selected} />
      <div><strong>{settings.robot_name}</strong><p>The profile at the bottom of the sidebar represents your agent.</p></div>
    </div>
    <Field label="Profile image" hint="Follow the current avatar, or assign a portrait from your avatar library.">
      <select value={selected} onChange={e => setSelected(e.target.value)}>
        <option value="">Current avatar</option>
        {selected && !choices.some(p => p.pack === selected) && <option value={selected}>{selected} (portrait unavailable)</option>}
        {choices.map(p => <option key={p.pack} value={p.pack}>{p.name}</option>)}
      </select>
    </Field>
    <p className="muted">Current avatar uses its live preview, with the pack portrait as a fallback. Assigned portraits stay fixed when you switch avatars. Your agent’s initials appear if no image is available.</p>
    {error && <p role="alert">Could not load avatar portraits: {error}</p>}
    <button disabled={busy || selected === saved} onClick={() => act(async () => {
      setBusy(true);
      try {
        const appearance = await api<typeof settings.appearance>("/api/appearance", { ...settings.appearance, agent_icon_pack: selected });
        setSettings(s => s ? { ...s, appearance } : s);
      } finally { setBusy(false); }
    }, "Agent icon saved.")}>{busy ? "Saving…" : "Save agent icon"}</button>
  </Card>;
}
