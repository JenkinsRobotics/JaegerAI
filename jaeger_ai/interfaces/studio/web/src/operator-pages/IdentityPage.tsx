/** settings page: owns its catalog queries and form state, plus live Gateway identity sync. */
import { useEffect, useState } from 'react';
import { api } from '../api';
import { formatAgentDisplayName } from '../product/UnifiedChatSidebar';
import { SettingsPage as SettingsFrame } from '../SettingsPage';
import { HINTS } from './catalog';
import { Card, Field } from './controls';
import { usePageControls, type PageProps } from './usePageControls';
import { AgentIconSettings } from './AgentIconSettings';

type GatewayIdentity = {
  ai_name: string;
  unit_id: string;
  owner_name: string;
  voice_id: string;
  personality: string;
  mission: string;
};

const EMPTY_IDENTITY: GatewayIdentity = {
  ai_name: '',
  unit_id: '',
  owner_name: '',
  voice_id: '',
  personality: '',
  mission: '',
};

export function IdentityPage(props: PageProps) {
  const { settings, setSettings } = props;
  const { saveButton } = usePageControls(props);
  const [identity, setIdentity] = useState<GatewayIdentity>(EMPTY_IDENTITY);
  const [identityBusy, setIdentityBusy] = useState(false);
  const [identityNotice, setIdentityNotice] = useState('');

  useEffect(() => {
    let active = true;
    void api<{ identity?: Partial<GatewayIdentity> }>('/v1/identity')
      .then((res) => {
        if (!active) return;
        const id = res?.identity || {};
        setIdentity({
          ai_name: String(id.ai_name || ''),
          unit_id: String(id.unit_id || ''),
          owner_name: String(id.owner_name || ''),
          voice_id: String(id.voice_id || ''),
          personality: String(id.personality || ''),
          mission: String(id.mission || ''),
        });
      })
      .catch(() => {
        if (active) setIdentityNotice('Gateway identity unavailable right now.');
      });
    return () => { active = false; };
  }, []);

  const saveGatewayIdentity = async () => {
    setIdentityBusy(true);
    setIdentityNotice('');
    try {
      const payload = {
        ai_name: identity.ai_name.trim(),
        unit_id: identity.unit_id.trim(),
        owner_name: identity.owner_name.trim(),
        voice_id: identity.voice_id.trim(),
        personality: identity.personality.trim(),
        mission: identity.mission.trim(),
      };
      const res = await fetch('/v1/identity', {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json', 'X-Jaeger-Request': '1' },
        body: JSON.stringify(payload),
      });
      const data = (await res.json().catch(() => ({}))) as { ok?: boolean; error?: string; identity?: Partial<GatewayIdentity> };
      if (!res.ok || data.ok === false) {
        setIdentityNotice(data.error || `Could not save identity (HTTP ${res.status}).`);
        return;
      }
      const saved = data.identity || payload;
      setIdentity({
        ai_name: String(saved.ai_name ?? payload.ai_name),
        unit_id: String(saved.unit_id ?? payload.unit_id),
        owner_name: String(saved.owner_name ?? payload.owner_name),
        voice_id: String(saved.voice_id ?? payload.voice_id),
        personality: String(saved.personality ?? payload.personality),
        mission: String(saved.mission ?? payload.mission),
      });
      window.dispatchEvent(new CustomEvent('jaeger:identity-updated', { detail: saved }));
      setIdentityNotice('Saved to ~/.jaeger/identity.json and synced to Main Dispatch Chat.');
    } catch (e) {
      setIdentityNotice((e as Error).message || 'Could not save identity.');
    } finally {
      setIdentityBusy(false);
    }
  };

  const dispatchPreview = formatAgentDisplayName(identity.ai_name, identity.unit_id, settings.robot_name || 'Jaeger');

  return (
    <SettingsFrame title="Identity" hint={HINTS.settings}>
      <div className="page-actions">{saveButton}</div>

      <Card title="Agent Identity & Main Dispatch Name">
        <Field label="Agent name" hint="Primary assistant name or nickname stored in ~/.jaeger/identity.json">
          <input
            aria-label="Agent name"
            value={identity.ai_name}
            placeholder="Jaeger"
            onChange={(e) => setIdentity({ ...identity, ai_name: e.target.value })}
          />
        </Field>
        <Field label="Model / Unit ID" hint="Optional hardware or unit designation shown before the agent name in Main Dispatch Chat">
          <input
            aria-label="Model / Unit ID"
            value={identity.unit_id}
            placeholder="e.g. JP-02"
            onChange={(e) => setIdentity({ ...identity, unit_id: e.target.value })}
          />
        </Field>
        <Field label="Main Dispatch Chat label" hint="Live preview of how your primary thread appears in the sidebar and tab bar">
          <output style={{ fontWeight: 600 }}>{dispatchPreview}</output>
        </Field>
        <Field label="Owner name" hint="How your assistant addresses you in chat and briefings">
          <input
            aria-label="Owner name"
            value={identity.owner_name}
            onChange={(e) => setIdentity({ ...identity, owner_name: e.target.value })}
          />
        </Field>
        <Field label="Default voice ID" hint="TTS voice identifier (e.g. af_heart, am_adam)">
          <input
            aria-label="Default voice ID"
            value={identity.voice_id}
            onChange={(e) => setIdentity({ ...identity, voice_id: e.target.value })}
          />
        </Field>
        <Field label="Personality" hint="Communication posture and tone across turns">
          <textarea
            aria-label="Personality"
            rows={2}
            value={identity.personality}
            onChange={(e) => setIdentity({ ...identity, personality: e.target.value })}
          />
        </Field>
        <Field label="Mission" hint="Standing context guiding proactive help and long-horizon work">
          <textarea
            aria-label="Mission"
            rows={2}
            value={identity.mission}
            onChange={(e) => setIdentity({ ...identity, mission: e.target.value })}
          />
        </Field>
        <div className="settings-buttons" style={{ alignItems: 'center', gap: 10 }}>
          <button type="button" className="primary" disabled={identityBusy} onClick={() => void saveGatewayIdentity()}>
            {identityBusy ? 'Saving identity…' : 'Save agent identity'}
          </button>
          {identityNotice && <span role="status" className="dim">{identityNotice}</span>}
        </div>
      </Card>

      <Card title="This robot">
        <Field label="Robot name" hint="Desktop shell display name for this local robot instance">
          <input
            value={settings.robot_name}
            onChange={(e) =>
              setSettings({ ...settings, robot_name: e.target.value })
            }
          />
        </Field>
        <Field label="Profile" hint="The kind of robot this agent runs on">
          <select
            value={settings.robot_profile}
            onChange={(e) =>
              setSettings({ ...settings, robot_profile: e.target.value })
            }
          >
            {["generic", "mochi", "jp01"].map((p) => (
              <option key={p}>{p}</option>
            ))}
          </select>
        </Field>
      </Card>
      <AgentIconSettings {...props} />
    </SettingsFrame>
  );
}
