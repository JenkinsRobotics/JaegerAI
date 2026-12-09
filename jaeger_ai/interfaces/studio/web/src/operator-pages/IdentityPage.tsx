/** settings page: owns its catalog queries and form state, plus live Gateway identity sync. */
import { useEffect, useRef, useState } from 'react';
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
const identityFields = Object.keys(EMPTY_IDENTITY) as (keyof GatewayIdentity)[];

function normalizeIdentity(identity: Partial<GatewayIdentity>) {
  return Object.fromEntries(identityFields.map(key => [key, String(identity[key] ?? '')])) as GatewayIdentity;
}

export function IdentityPage(props: PageProps) {
  const { settings, setSettings } = props;
  const { saveButton } = usePageControls(props);
  const [identity, setIdentity] = useState<GatewayIdentity>(EMPTY_IDENTITY);
  const [confirmedIdentity, setConfirmedIdentity] = useState<GatewayIdentity>();
  const [loadAttempt, setLoadAttempt] = useState(0);
  const [identityBusy, setIdentityBusy] = useState(false);
  const [identityNotice, setIdentityNotice] = useState('');
  const pending = useRef(false);

  useEffect(() => {
    let active = true;
    void api<{ ok?: boolean; identity?: Partial<GatewayIdentity> }>('/v1/identity')
      .then((res) => {
        if (!active) return;
        if (!res.ok || !res.identity) throw new Error('Gateway identity unavailable');
        const saved = normalizeIdentity(res.identity);
        setIdentity(saved);
        setConfirmedIdentity(saved);
      })
      .catch(() => {
        if (active) setIdentityNotice('Gateway identity unavailable right now.');
      });
    return () => { active = false; };
  }, [loadAttempt]);

  const canEdit = Boolean(confirmedIdentity) && !identityBusy;
  const changed = confirmedIdentity
    ? identityFields.filter(key => identity[key].trim() !== confirmedIdentity[key])
    : [];
  const saveGatewayIdentity = async () => {
    if (!canEdit || !changed.length || pending.current) return;
    pending.current = true;
    setIdentityBusy(true);
    setIdentityNotice('');
    try {
      const payload = Object.fromEntries(changed.map(key => [key, identity[key].trim()]));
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
      if (data.ok !== true || !data.identity) {
        setIdentityNotice('Gateway did not confirm the saved identity.');
        return;
      }
      const saved = normalizeIdentity(data.identity);
      setIdentity(saved);
      setConfirmedIdentity(saved);
      window.dispatchEvent(new CustomEvent('jaeger:identity-updated', { detail: saved }));
      setIdentityNotice('Saved to ~/.jaeger/identity.json and synced to Main Dispatch Chat.');
    } catch (e) {
      setIdentityNotice((e as Error).message || 'Could not save identity.');
    } finally {
      pending.current = false;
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
            disabled={!canEdit}
            value={identity.ai_name}
            placeholder="Jaeger"
            onChange={(e) => setIdentity({ ...identity, ai_name: e.target.value })}
          />
        </Field>
        <Field label="Model / Unit ID" hint="Optional hardware or unit designation shown before the agent name in Main Dispatch Chat">
          <input
            aria-label="Model / Unit ID"
            disabled={!canEdit}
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
            disabled={!canEdit}
            value={identity.owner_name}
            onChange={(e) => setIdentity({ ...identity, owner_name: e.target.value })}
          />
        </Field>
        <Field label="Default voice ID" hint="TTS voice identifier (e.g. af_heart, am_adam)">
          <input
            aria-label="Default voice ID"
            disabled={!canEdit}
            value={identity.voice_id}
            onChange={(e) => setIdentity({ ...identity, voice_id: e.target.value })}
          />
        </Field>
        <Field label="Personality" hint="Communication posture and tone across turns">
          <textarea
            aria-label="Personality"
            disabled={!canEdit}
            rows={2}
            value={identity.personality}
            onChange={(e) => setIdentity({ ...identity, personality: e.target.value })}
          />
        </Field>
        <Field label="Mission" hint="Standing context guiding proactive help and long-horizon work">
          <textarea
            aria-label="Mission"
            disabled={!canEdit}
            rows={2}
            value={identity.mission}
            onChange={(e) => setIdentity({ ...identity, mission: e.target.value })}
          />
        </Field>
        <div className="settings-buttons" style={{ alignItems: 'center', gap: 10 }}>
          <button type="button" className="primary" disabled={!canEdit || !changed.length} onClick={() => void saveGatewayIdentity()}>
            {identityBusy ? 'Saving identity…' : 'Save agent identity'}
          </button>
          {identityNotice && <span role="status" className="dim">{identityNotice}</span>}
          {!confirmedIdentity && identityNotice && (
            <button type="button" onClick={() => {
              setIdentityNotice('');
              setLoadAttempt(attempt => attempt + 1);
            }}>Retry loading identity</button>
          )}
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
