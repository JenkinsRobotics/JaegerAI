import { useEffect, useState } from 'react';
import { Pause, Play, SlidersHorizontal, Square, Volume2, VolumeX, X, UserPlus, Trash2 } from 'lucide-react';
import type {
  Gateway,
  GroupAgentRoomConfig,
  GroupPresetEntry,
  GroupRoomSettings,
  GroupTypingAgent,
  ModelInfo,
  NavigationAgent,
} from '../gateway/types.ts';
import { AgentBlobAvatar } from './AgentBlobAvatar.tsx';
import './group-room.css';

export const CONVERSATION_MODE_OPTIONS: ReadonlyArray<{ id: string; label: string; summary: string }> = [
  { id: 'natural', label: 'Natural ★', summary: 'Organic conversation with selective participation and natural silence.' },
  { id: 'casual', label: 'Casual', summary: 'Relaxed conversation, banter, and personality.' },
  { id: 'round_robin', label: 'Round Robin', summary: 'Everyone gets a turn in sequence.' },
  { id: 'independent', label: 'Independent', summary: 'Everyone thinks independently without seeing peers’ drafts.' },
  { id: 'debate', label: 'Debate', summary: 'Agents challenge and defend distinct positions.' },
  { id: 'consensus', label: 'Consensus', summary: 'Agents deliberate and deliver one consolidated recommendation.' },
  { id: 'collaboration', label: 'Collaboration', summary: 'Agents coordinate tasks directly and share progress.' },
  { id: 'lead_reviewer', label: 'Lead & Reviewer', summary: 'One agent executes; another independently verifies.' },
  { id: 'mention_only', label: 'Mention Only', summary: 'Agents speak only when directly addressed.' },
  { id: 'custom', label: 'Custom', summary: 'Configure every rule manually.' },
];

export const DEFAULT_GROUP_SETTINGS: GroupRoomSettings = {
  conversation_mode: 'natural',
  speaker_selection: 'intelligent',
  default_leader: '',
  room_paused: false,
  auto_participation: true,
  agent_discussion: true,
  independent_thinking: true,
  suppress_repetitive: true,
  allow_disagreements: true,
  allow_silence: true,
  owner_interruption: true,
  auto_followups: 3,
  max_rounds: 5,
  response_delay: 'adaptive',
  participation_balance: 'balanced',
  shared_room_history: true,
  individual_agent_memory: true,
  shared_project_knowledge: true,
  cross_room_memory: 'opt_in',
  agent_configs: {},
  token_budget: 0,
  cost_budget_usd: 0,
  custom_rules: '',
  routing_diagnostics: false,
};

export function GroupTypingStrip({ typingAgents }: { typingAgents: GroupTypingAgent[] }) {
  if (!typingAgents.length) return null;
  return (
    <div className="nx-group-typing-strip" role="status" aria-live="polite">
      {typingAgents.map((agent) => (
        <div key={agent.agentId || agent.name} className="nx-group-typing-pill">
          <AgentBlobAvatar
            agentId={agent.agentId}
            name={agent.name}
            isPrimary={agent.agentId === 'jaeger'}
            size={18}
          />
          <strong>{agent.name}</strong>
          <span className="nx-group-typing-phase">{agent.phase || 'thinking'}…</span>
          <span className="nx-chat-dots" aria-hidden="true"><i /><i /><i /></span>
        </div>
      ))}
    </div>
  );
}

export function GroupRoomBar({
  members,
  settings,
  typingAgents,
  streaming,
  onChangeMode,
  onToggleMuteMember,
  onTogglePause,
  onStopAll,
  onOpenSettings,
}: {
  members: Array<{ id: string; name: string }>;
  settings: GroupRoomSettings | null;
  typingAgents: GroupTypingAgent[];
  streaming: boolean;
  onChangeMode: (mode: string) => void;
  onToggleMuteMember: (memberId: string, muted: boolean) => void;
  onTogglePause: (paused: boolean) => void;
  onStopAll: () => void;
  onOpenSettings: () => void;
}) {
  const eff = settings ?? DEFAULT_GROUP_SETTINGS;
  const speakingIds = new Set(typingAgents.map((a) => a.agentId.toLowerCase()));
  const paused = Boolean(eff.room_paused);

  return (
    <div className="nx-group-bar" role="toolbar" aria-label="Group room controls">
      <div className="nx-group-bar-left">
        <select
          aria-label="Group conversation mode"
          className="nx-group-mode-select"
          value={eff.conversation_mode || 'natural'}
          onChange={(e) => onChangeMode(e.target.value)}
        >
          {CONVERSATION_MODE_OPTIONS.map((opt) => (
            <option key={opt.id} value={opt.id}>{opt.label}</option>
          ))}
        </select>

        {members.map((m) => {
          const cfg = eff.agent_configs?.[m.id.toLowerCase()] ?? {};
          const muted = Boolean(cfg.muted);
          const speaking = speakingIds.has(m.id.toLowerCase());
          const isLead = eff.default_leader && eff.default_leader.toLowerCase() === m.id.toLowerCase();
          return (
            <button
              key={m.id}
              type="button"
              className="nx-group-member-chip"
              data-muted={muted || undefined}
              data-speaking={speaking || undefined}
              aria-pressed={muted}
              aria-label={`${m.name}${isLead ? ' (Lead)' : ''}: ${muted ? 'Muted — click to unmute' : 'Active — click to mute'}`}
              title={`${m.name}${isLead ? ' · Room Lead' : ''} (${muted ? 'Muted — click to unmute' : 'Click to mute'})`}
              onClick={() => onToggleMuteMember(m.id, !muted)}
            >
              <AgentBlobAvatar agentId={m.id} name={m.name} isPrimary={m.id === 'jaeger'} size={16} />
              <span>{m.name}{isLead ? ' ★' : ''}</span>
              {muted ? <VolumeX size={12} aria-hidden="true" /> : <span className="nx-group-status-dot" aria-hidden="true" />}
            </button>
          );
        })}
      </div>

      <div className="nx-group-bar-right">
        <button
          type="button"
          className="nx-group-ctrl-btn"
          data-paused={paused || undefined}
          aria-label={paused ? 'Resume group conversation' : 'Pause group conversation'}
          onClick={() => onTogglePause(!paused)}
        >
          {paused ? <Play size={13} aria-hidden="true" /> : <Pause size={13} aria-hidden="true" />}
          <span>{paused ? 'Resume' : 'Pause'}</span>
        </button>

        {streaming && (
          <button
            type="button"
            className="nx-group-ctrl-btn"
            data-danger="true"
            aria-label="Stop active and queued group work"
            onClick={onStopAll}
          >
            <Square size={12} aria-hidden="true" />
            <span>Stop</span>
          </button>
        )}

        <button
          type="button"
          className="nx-group-ctrl-btn"
          aria-label="Open group settings"
          onClick={onOpenSettings}
        >
          <SlidersHorizontal size={13} aria-hidden="true" />
          <span>Room Settings</span>
        </button>
      </div>
    </div>
  );
}

export function GroupSettingsDrawer({
  groupId,
  groupTitle,
  members,
  availableAgents,
  models,
  initialSettings,
  gateway,
  onSaved,
  onMembersChanged,
  onClose,
}: {
  groupId: string;
  groupTitle: string;
  members: Array<{ id: string; name: string }>;
  availableAgents: NavigationAgent[];
  models: ModelInfo[];
  initialSettings: GroupRoomSettings | null;
  gateway: Gateway;
  onSaved: (next: GroupRoomSettings, newTitle?: string) => void;
  onMembersChanged: () => void;
  onClose: () => void;
}) {
  const [name, setName] = useState(groupTitle);
  const [draft, setDraft] = useState<GroupRoomSettings>(() => ({
    ...DEFAULT_GROUP_SETTINGS,
    ...(initialSettings ?? {}),
    agent_configs: { ...(initialSettings?.agent_configs ?? {}) },
  }));
  const [presets, setPresets] = useState<GroupPresetEntry[]>([]);
  const [presetName, setPresetName] = useState('');
  const [addAgentId, setAddAgentId] = useState('');
  const [saving, setSaving] = useState(false);
  const [statusMsg, setStatusMsg] = useState('');

  useEffect(() => {
    let alive = true;
    gateway.groups?.listPresets().then((res) => {
      if (alive) setPresets(res.presets ?? []);
    }).catch(() => {});
    return () => { alive = false; };
  }, [gateway]);

  const patchField = <K extends keyof GroupRoomSettings>(key: K, value: GroupRoomSettings[K]) => {
    setDraft((prev) => ({ ...prev, [key]: value }));
  };

  const patchAgentCfg = (memberId: string, patch: Partial<GroupAgentRoomConfig>) => {
    const key = memberId.toLowerCase();
    setDraft((prev) => ({
      ...prev,
      agent_configs: {
        ...prev.agent_configs,
        [key]: { ...(prev.agent_configs[key] ?? {}), ...patch },
      },
    }));
  };

  const handleSave = async () => {
    if (!gateway.groups || saving) return;
    setSaving(true);
    setStatusMsg('');
    try {
      const payload: Record<string, unknown> = { ...draft };
      if (name.trim() && name.trim() !== groupTitle) {
        payload.group_name = name.trim();
      }
      const res = await gateway.groups.updateSettings(groupId, payload);
      onSaved(res.settings, name.trim() || undefined);
      setStatusMsg('Saved room settings.');
    } catch (err) {
      setStatusMsg(`Could not save settings: ${err instanceof Error ? err.message : 'Check connection'}`);
    } finally {
      setSaving(false);
    }
  };

  const handleSavePreset = async (asGlobalDefault: boolean) => {
    if (!gateway.groups) return;
    try {
      await gateway.groups.savePreset({
        name: presetName.trim() || `${name || 'Room'} Preset`,
        settings: draft as unknown as Record<string, unknown>,
        set_global_defaults: asGlobalDefault,
      });
      const refreshed = await gateway.groups.listPresets();
      setPresets(refreshed.presets ?? []);
      setPresetName('');
      setStatusMsg(asGlobalDefault ? 'Saved as global default for new rooms.' : 'Saved reusable preset.');
    } catch {
      setStatusMsg('Could not save preset.');
    }
  };

  const nonMembers = availableAgents.filter(
    (a) => a.kind !== 'runner' && !members.some((m) => m.id.toLowerCase() === a.id.toLowerCase()),
  );

  const handleAddMember = async () => {
    if (!addAgentId || !gateway.groups) return;
    const found = availableAgents.find((a) => a.id === addAgentId);
    if (!found) return;
    await gateway.groups.addMember(groupId, { member_id: found.id, display_name: found.name });
    setAddAgentId('');
    onMembersChanged();
  };

  const handleRemoveMember = async (memberId: string) => {
    if (!gateway.groups || members.length <= 2) return;
    await gateway.groups.removeMember(groupId, memberId);
    onMembersChanged();
  };

  const modeSummary = CONVERSATION_MODE_OPTIONS.find((m) => m.id === draft.conversation_mode)?.summary ?? '';

  return (
    <div className="nx-group-drawer-backdrop" onClick={(e) => { if (e.target === e.currentTarget) onClose(); }}>
      <aside className="nx-group-drawer" role="dialog" aria-modal="true" aria-label="Group Settings">
        <header className="nx-group-drawer-head">
          <h2>Group Settings</h2>
          <button type="button" className="nx-group-ctrl-btn" aria-label="Close group settings" onClick={onClose}>
            <X size={15} />
          </button>
        </header>

        <div className="nx-group-drawer-body">
          <section className="nx-group-section">
            <label className="nx-group-field-stack">
              <span>Group Name</span>
              <input
                className="nx-group-input"
                value={name}
                onChange={(e) => setName(e.target.value)}
                placeholder="Ares & Alpha"
              />
            </label>

            <label className="nx-group-field">
              <span>Conversation Mode</span>
              <select
                className="nx-group-select"
                value={draft.conversation_mode}
                onChange={(e) => patchField('conversation_mode', e.target.value)}
              >
                {CONVERSATION_MODE_OPTIONS.map((m) => (
                  <option key={m.id} value={m.id}>{m.label}</option>
                ))}
              </select>
            </label>
            {modeSummary ? <small style={{ color: 'var(--nx-chat-dim)' }}>{modeSummary}</small> : null}

            <label className="nx-group-field">
              <span>Speaker Selection</span>
              <select
                className="nx-group-select"
                value={draft.speaker_selection}
                onChange={(e) => patchField('speaker_selection', e.target.value)}
              >
                <option value="intelligent">Intelligent</option>
                <option value="round_robin">Round Robin</option>
                <option value="weighted_random">Weighted Random</option>
                <option value="leader_first">Leader First</option>
                <option value="mention_only">Mention Only</option>
              </select>
            </label>

            <label className="nx-group-field">
              <span>Default Leader</span>
              <select
                className="nx-group-select"
                value={draft.default_leader}
                onChange={(e) => patchField('default_leader', e.target.value)}
              >
                <option value="">None (Fair Expertise &amp; Balance)</option>
                {members.map((m) => (
                  <option key={m.id} value={m.id}>{m.name}</option>
                ))}
              </select>
            </label>

            {presets.length > 0 && (
              <label className="nx-group-field">
                <span>Apply Preset</span>
                <select
                  className="nx-group-select"
                  defaultValue=""
                  onChange={(e) => {
                    const chosen = presets.find((p) => p.id === e.target.value);
                    if (chosen) {
                      setDraft((prev) => ({ ...prev, ...chosen.settings, agent_configs: prev.agent_configs }));
                      setStatusMsg(`Loaded preset: ${chosen.name}`);
                    }
                  }}
                >
                  <option value="" disabled>Choose a preset…</option>
                  {presets.map((p) => (
                    <option key={p.id} value={p.id}>{p.name}</option>
                  ))}
                </select>
              </label>
            )}
          </section>

          <section className="nx-group-section">
            <h3 className="nx-group-section-title">Participation</h3>
            {([
              ['auto_participation', 'Automatic participation'],
              ['agent_discussion', 'Agent-to-agent discussion'],
              ['independent_thinking', 'Allow independent thinking'],
              ['suppress_repetitive', 'Suppress repetitive replies'],
              ['allow_disagreements', 'Allow disagreements'],
              ['allow_silence', 'Allow natural silence ([PASS])'],
              ['owner_interruption', 'Owner interruption'],
            ] as const).map(([key, label]) => (
              <label key={key} className="nx-group-field">
                <span>{label}</span>
                <input
                  type="checkbox"
                  checked={Boolean(draft[key])}
                  onChange={(e) => patchField(key, e.target.checked)}
                />
              </label>
            ))}
          </section>

          <section className="nx-group-section">
            <h3 className="nx-group-section-title">Conversation Limits</h3>
            <label className="nx-group-field">
              <span>Automatic follow-ups</span>
              <input
                type="number"
                min={0}
                max={8}
                className="nx-group-input"
                style={{ width: 72 }}
                value={draft.auto_followups}
                onChange={(e) => patchField('auto_followups', Math.max(0, Math.min(8, Number(e.target.value) || 0)))}
              />
            </label>
            <label className="nx-group-field">
              <span>Maximum discussion rounds</span>
              <input
                type="number"
                min={1}
                max={10}
                className="nx-group-input"
                style={{ width: 72 }}
                value={draft.max_rounds}
                onChange={(e) => patchField('max_rounds', Math.max(1, Math.min(10, Number(e.target.value) || 1)))}
              />
            </label>
            <label className="nx-group-field">
              <span>Response delay</span>
              <select
                className="nx-group-select"
                value={draft.response_delay}
                onChange={(e) => patchField('response_delay', e.target.value)}
              >
                <option value="adaptive">Adaptive</option>
                <option value="instant">Instant</option>
                <option value="paced">Paced</option>
              </select>
            </label>
            <label className="nx-group-field">
              <span>Participation balance</span>
              <select
                className="nx-group-select"
                value={draft.participation_balance}
                onChange={(e) => patchField('participation_balance', e.target.value)}
              >
                <option value="balanced">Balanced</option>
                <option value="expertise_first">Expertise First</option>
                <option value="free">Free</option>
              </select>
            </label>
          </section>

          <section className="nx-group-section">
            <h3 className="nx-group-section-title">Memory</h3>
            <label className="nx-group-field">
              <span>Shared room history</span>
              <input
                type="checkbox"
                checked={draft.shared_room_history}
                onChange={(e) => patchField('shared_room_history', e.target.checked)}
              />
            </label>
            <label className="nx-group-field">
              <span>Individual agent memory (private unless shared)</span>
              <input
                type="checkbox"
                checked={draft.individual_agent_memory}
                onChange={(e) => patchField('individual_agent_memory', e.target.checked)}
              />
            </label>
            <label className="nx-group-field">
              <span>Shared project knowledge</span>
              <input
                type="checkbox"
                checked={draft.shared_project_knowledge}
                onChange={(e) => patchField('shared_project_knowledge', e.target.checked)}
              />
            </label>
            <label className="nx-group-field">
              <span>Cross-room memory</span>
              <select
                className="nx-group-select"
                value={draft.cross_room_memory}
                onChange={(e) => patchField('cross_room_memory', e.target.value)}
              >
                <option value="opt_in">Configurable (Follow Global Recall)</option>
                <option value="on">Enabled for Room Members</option>
                <option value="off">Isolated to This Room</option>
              </select>
            </label>
          </section>

          <section className="nx-group-section">
            <h3 className="nx-group-section-title">Advanced · Per-Agent Controls</h3>
            {members.map((m) => {
              const cfg = draft.agent_configs?.[m.id.toLowerCase()] ?? {};
              return (
                <div key={m.id} className="nx-group-agent-row">
                  <div className="nx-group-agent-row-top">
                    <div style={{ display: 'flex', alignItems: 'center', gap: 7, minWidth: 0 }}>
                      <AgentBlobAvatar agentId={m.id} name={m.name} isPrimary={m.id === 'jaeger'} size={20} />
                      <strong style={{ fontSize: 13 }}>{m.name}</strong>
                    </div>
                    <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                      <button
                        type="button"
                        className="nx-group-ctrl-btn"
                        aria-label={cfg.muted ? `Unmute ${m.name}` : `Mute ${m.name}`}
                        onClick={() => patchAgentCfg(m.id, { muted: !cfg.muted })}
                      >
                        {cfg.muted ? <VolumeX size={13} /> : <Volume2 size={13} />}
                        <span>{cfg.muted ? 'Muted' : 'Active'}</span>
                      </button>
                      {members.length > 2 && (
                        <button
                          type="button"
                          className="nx-group-ctrl-btn"
                          data-danger="true"
                          aria-label={`Remove ${m.name} from group`}
                          onClick={() => void handleRemoveMember(m.id)}
                        >
                          <Trash2 size={13} />
                        </button>
                      )}
                    </div>
                  </div>

                  <div className="nx-group-agent-grid">
                    <label className="nx-group-field-stack">
                      <span style={{ fontSize: 11, color: 'var(--nx-chat-dim)' }}>Model</span>
                      <select
                        className="nx-group-select"
                        value={cfg.model ?? ''}
                        onChange={(e) => patchAgentCfg(m.id, { model: e.target.value })}
                      >
                        <option value="">Agent / Room Default</option>
                        {models.map((mod) => (
                          <option key={mod.id} value={mod.id}>{mod.label || mod.id}</option>
                        ))}
                      </select>
                    </label>

                    <label className="nx-group-field-stack">
                      <span style={{ fontSize: 11, color: 'var(--nx-chat-dim)' }}>Personality</span>
                      <select
                        className="nx-group-select"
                        value={cfg.personality ?? 'balanced'}
                        onChange={(e) => patchAgentCfg(m.id, { personality: e.target.value })}
                      >
                        <option value="balanced">Balanced</option>
                        <option value="talkative">Talkative</option>
                        <option value="reserved">Reserved</option>
                        <option value="analytical">Analytical</option>
                        <option value="inquisitive">Inquisitive</option>
                      </select>
                    </label>

                    <label className="nx-group-field-stack">
                      <span style={{ fontSize: 11, color: 'var(--nx-chat-dim)' }}>Tool permissions</span>
                      <select
                        className="nx-group-select"
                        value={cfg.tool_permission ?? 'default'}
                        onChange={(e) => patchAgentCfg(m.id, { tool_permission: e.target.value })}
                      >
                        <option value="default">Agent Default</option>
                        <option value="read_only">Read Only</option>
                        <option value="disabled">No Tools (Text Only)</option>
                      </select>
                    </label>

                    <label className="nx-group-field-stack">
                      <span style={{ fontSize: 11, color: 'var(--nx-chat-dim)' }}>Speaking weight</span>
                      <input
                        type="number"
                        step="0.1"
                        min={0.2}
                        max={2.5}
                        className="nx-group-input"
                        value={cfg.speaking_weight ?? 1.0}
                        onChange={(e) => patchAgentCfg(m.id, { speaking_weight: Number(e.target.value) || 1.0 })}
                      />
                    </label>
                  </div>
                </div>
              );
            })}

            {nonMembers.length > 0 && (
              <div style={{ display: 'flex', gap: 6, alignItems: 'center' }}>
                <select
                  aria-label="Add agent to group"
                  className="nx-group-select"
                  style={{ flex: 1 }}
                  value={addAgentId}
                  onChange={(e) => setAddAgentId(e.target.value)}
                >
                  <option value="">Add an agent to room…</option>
                  {nonMembers.map((a) => (
                    <option key={a.id} value={a.id}>{a.name}</option>
                  ))}
                </select>
                <button type="button" className="nx-group-ctrl-btn" disabled={!addAgentId} onClick={() => void handleAddMember()}>
                  <UserPlus size={13} />
                  <span>Add</span>
                </button>
              </div>
            )}

            <label className="nx-group-field">
              <span>Turn token budget (0 = adaptive)</span>
              <input
                type="number"
                min={0}
                step={500}
                className="nx-group-input"
                style={{ width: 96 }}
                value={draft.token_budget}
                onChange={(e) => patchField('token_budget', Math.max(0, Number(e.target.value) || 0))}
              />
            </label>

            <label className="nx-group-field-stack">
              <span>Conversation rules</span>
              <textarea
                className="nx-group-textarea"
                value={draft.custom_rules}
                onChange={(e) => patchField('custom_rules', e.target.value)}
                placeholder="Optional room rules (e.g., always cite file paths, challenge assumptions before agreeing)…"
              />
            </label>

            <label className="nx-group-field">
              <span>Routing diagnostics (show why speaker was selected)</span>
              <input
                type="checkbox"
                checked={draft.routing_diagnostics}
                onChange={(e) => patchField('routing_diagnostics', e.target.checked)}
              />
            </label>

            <div style={{ display: 'flex', gap: 6, alignItems: 'center', flexWrap: 'wrap' }}>
              <input
                aria-label="Preset name"
                className="nx-group-input"
                style={{ flex: 1, minWidth: 140 }}
                placeholder="Preset name…"
                value={presetName}
                onChange={(e) => setPresetName(e.target.value)}
              />
              <button type="button" className="nx-group-ctrl-btn" onClick={() => void handleSavePreset(false)}>
                Save Preset
              </button>
              <button type="button" className="nx-group-ctrl-btn" onClick={() => void handleSavePreset(true)}>
                Set Default
              </button>
            </div>
          </section>

          {statusMsg ? <div role="status" style={{ fontSize: 12, color: 'var(--nx-chat-ok)' }}>{statusMsg}</div> : null}
        </div>

        <footer className="nx-group-drawer-foot">
          <button type="button" className="nx-group-ctrl-btn" onClick={onClose}>Close</button>
          <button type="button" className="nx-group-primary-btn" disabled={saving} onClick={() => void handleSave()}>
            {saving ? 'Saving…' : 'Save Room Settings'}
          </button>
        </footer>
      </aside>
    </div>
  );
}
