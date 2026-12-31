import { useEffect, useRef, useState } from 'react';
import {
  Bot,
  Check,
  Image as ImageIcon,
  Pencil,
  Plus,
  Sparkles,
  Trash2,
  Upload,
  Volume2,
  X,
} from 'lucide-react';
import {
  activateCharacter,
  attachCharacterPortrait,
  attachCharacterVrm,
  characterVisualLabel,
  deleteCharacter,
  readFileAsBase64,
  saveCharacter,
  type CharacterAvatarKind,
  type CharacterProfile,
  type CharactersCatalogResponse,
} from '../gateway/characters.ts';
import './character-drawer.css';

const VOICE_PRESETS = [
  { id: 'af_heart', label: 'Heart (Warm)' },
  { id: 'am_adam', label: 'Adam (Clear)' },
  { id: 'am_michael', label: 'Michael (Calm)' },
  { id: 'af_bella', label: 'Bella (Expressive)' },
  { id: 'bf_emma', label: 'Emma (British)' },
  { id: 'bm_george', label: 'George (British)' },
] as const;

interface DraftForm {
  character_id?: string;
  name: string;
  role: string;
  personality: string;
  style: string;
  mannerismsText: string;
  voice_id: string;
  avatar_kind: CharacterAvatarKind;
}

const EMPTY_DRAFT: DraftForm = {
  name: '',
  role: '',
  personality: '',
  style: '',
  mannerismsText: '',
  voice_id: 'af_heart',
  avatar_kind: 'droid',
};

function toDraft(card: CharacterProfile): DraftForm {
  return {
    character_id: card.character_id,
    name: card.name,
    role: card.role || '',
    personality: card.personality || '',
    style: card.style || '',
    mannerismsText: (card.mannerisms ?? []).join('; '),
    voice_id: card.voice_id || 'af_heart',
    avatar_kind: card.avatar_kind || 'droid',
  };
}

export function CharacterProfilesDrawer({
  open,
  catalog,
  loading,
  error,
  onClose,
  onRefresh,
  onOpenAgents,
}: {
  open: boolean;
  catalog: CharactersCatalogResponse | null;
  loading: boolean;
  error: string;
  onClose: () => void;
  onRefresh: () => Promise<void>;
  onOpenAgents: () => void;
}) {
  const [editing, setEditing] = useState<DraftForm | null>(null);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [notice, setNotice] = useState('');
  const [formError, setFormError] = useState('');
  const vrmInputRef = useRef<HTMLInputElement>(null);
  const portraitInputRef = useRef<HTMLInputElement>(null);
  const uploadTargetId = useRef<string | null>(null);

  useEffect(() => {
    if (!open) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        e.preventDefault();
        if (editing) {
          setEditing(null);
          setFormError('');
        } else {
          onClose();
        }
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [open, editing, onClose]);

  if (!open) return null;

  const activeId = catalog?.active_character_id ?? null;
  const characters = catalog?.characters ?? [];
  const defaultName = catalog?.identity?.ai_name?.trim() || 'Jaeger';

  async function handleActivate(characterId: string | null) {
    const key = characterId ?? '__default__';
    setBusyId(key);
    setNotice('');
    setFormError('');
    try {
      await activateCharacter(characterId);
      await onRefresh();
      setNotice(
        characterId
          ? 'Personality profile active on Home. Agent memory, tools, and history remain unchanged.'
          : `Switched back to default ${defaultName} Droid Face.`,
      );
    } catch (err) {
      setFormError(err instanceof Error ? err.message : 'Could not activate character profile.');
    } finally {
      setBusyId(null);
    }
  }

  async function handleSave(e: React.FormEvent) {
    e.preventDefault();
    if (!editing) return;
    const cleanName = editing.name.trim();
    if (!cleanName) {
      setFormError('Give this personality profile a name.');
      return;
    }
    setBusyId('__save__');
    setFormError('');
    setNotice('');
    try {
      const mannerisms = editing.mannerismsText
        .split(';')
        .map((s) => s.trim())
        .filter(Boolean);
      const res = await saveCharacter({
        character_id: editing.character_id,
        name: cleanName,
        mode: 'companion',
        role: editing.role.trim(),
        personality: editing.personality.trim(),
        style: editing.style.trim(),
        mannerisms,
        voice_id: editing.voice_id.trim() || 'af_heart',
        avatar_kind: editing.avatar_kind,
        activate: !editing.character_id,
      });
      await onRefresh();
      setEditing(null);
      setNotice(`Saved "${res.character.name}".`);
    } catch (err) {
      setFormError(err instanceof Error ? err.message : 'Could not save personality profile.');
    } finally {
      setBusyId(null);
    }
  }

  async function handleDelete(card: CharacterProfile) {
    if (busyId) return;
    setBusyId(card.character_id);
    setFormError('');
    setNotice('');
    try {
      await deleteCharacter(card.character_id);
      await onRefresh();
      setNotice(`Removed "${card.name}".`);
    } catch (err) {
      setFormError(err instanceof Error ? err.message : 'Could not delete profile.');
    } finally {
      setBusyId(null);
    }
  }

  function pickVrm(characterId: string) {
    uploadTargetId.current = characterId;
    vrmInputRef.current?.click();
  }

  function pickPortrait(characterId: string) {
    uploadTargetId.current = characterId;
    portraitInputRef.current?.click();
  }

  async function handleVrmFile(e: React.ChangeEvent<HTMLInputElement>) {
    const file = e.target.files?.[0];
    e.target.value = '';
    const cid = uploadTargetId.current;
    if (!file || !cid) return;
    setBusyId(cid);
    setFormError('');
    setNotice('');
    try {
      const b64 = await readFileAsBase64(file);
      await attachCharacterVrm(cid, { filename: file.name, vrm_base64: b64 });
      await activateCharacter(cid);
      await onRefresh();
      setNotice(`Attached 3D model "${file.name}" and activated on Home.`);
    } catch (err) {
      setFormError(err instanceof Error ? err.message : 'Could not upload VRM model.');
    } finally {
      setBusyId(null);
    }
  }

  async function handlePortraitFile(e: React.ChangeEvent<HTMLInputElement>) {
    const file = e.target.files?.[0];
    e.target.value = '';
    const cid = uploadTargetId.current;
    if (!file || !cid) return;
    setBusyId(cid);
    setFormError('');
    setNotice('');
    try {
      const b64 = await readFileAsBase64(file);
      await attachCharacterPortrait(cid, { filename: file.name, image_base64: b64 });
      await activateCharacter(cid);
      await onRefresh();
      setNotice(`Attached portrait "${file.name}" and activated on Home.`);
    } catch (err) {
      setFormError(err instanceof Error ? err.message : 'Could not upload portrait.');
    } finally {
      setBusyId(null);
    }
  }

  return (
    <div className="jg-char-backdrop" role="presentation" onClick={onClose}>
      <aside
        className="jg-char-drawer"
        role="dialog"
        aria-modal="true"
        aria-labelledby="jg-char-drawer-title"
        onClick={(e) => e.stopPropagation()}
      >
        <header className="jg-char-head">
          <div>
            <h2 id="jg-char-drawer-title">Personalities &amp; Faces</h2>
            <p className="jg-char-subtitle">
              Choose how Jaeger looks and speaks on Home. Agents keep their own tools, memory, and work.
            </p>
          </div>
          <button type="button" className="jg-char-icon-btn" onClick={onClose} aria-label="Close personalities drawer">
            <X size={18} />
          </button>
        </header>

        <input
          ref={vrmInputRef}
          type="file"
          accept=".vrm,.glb"
          hidden
          onChange={(e) => void handleVrmFile(e)}
        />
        <input
          ref={portraitInputRef}
          type="file"
          accept="image/png,image/jpeg,image/webp"
          hidden
          onChange={(e) => void handlePortraitFile(e)}
        />

        {(notice || formError || error) && (
          <div
            className={`jg-char-banner ${formError || error ? 'is-error' : 'is-ok'}`}
            role="status"
          >
            {formError || error || notice}
          </div>
        )}

        <div className="jg-char-body">
          {editing ? (
            <form className="jg-char-form" onSubmit={(e) => void handleSave(e)}>
              <div className="jg-char-form-head">
                <h3>{editing.character_id ? `Edit ${editing.name || 'Profile'}` : 'New Personality Profile'}</h3>
                <button
                  type="button"
                  className="jg-char-ghost-btn"
                  onClick={() => {
                    setEditing(null);
                    setFormError('');
                  }}
                >
                  Back to list
                </button>
              </div>

              <label className="jg-char-field">
                <span>Profile Name</span>
                <input
                  type="text"
                  required
                  maxLength={80}
                  placeholder="e.g. Ares, Tactical Ops, Calm Coach"
                  value={editing.name}
                  onChange={(e) => setEditing({ ...editing, name: e.target.value })}
                />
              </label>

              <label className="jg-char-field">
                <span>Role / Vibe</span>
                <input
                  type="text"
                  maxLength={140}
                  placeholder="e.g. Direct engineering partner & desk companion"
                  value={editing.role}
                  onChange={(e) => setEditing({ ...editing, role: e.target.value })}
                />
              </label>

              <label className="jg-char-field">
                <span>Personality</span>
                <textarea
                  rows={3}
                  maxLength={600}
                  placeholder="How this profile thinks, reacts, and communicates..."
                  value={editing.personality}
                  onChange={(e) => setEditing({ ...editing, personality: e.target.value })}
                />
              </label>

              <label className="jg-char-field">
                <span>Speaking Style</span>
                <input
                  type="text"
                  maxLength={240}
                  placeholder="e.g. Concise, warm, dry humor, zero filler"
                  value={editing.style}
                  onChange={(e) => setEditing({ ...editing, style: e.target.value })}
                />
              </label>

              <label className="jg-char-field">
                <span>Mannerisms (semicolon separated)</span>
                <input
                  type="text"
                  maxLength={240}
                  placeholder="e.g. Checks assumptions first; Celebrates shipped milestones"
                  value={editing.mannerismsText}
                  onChange={(e) => setEditing({ ...editing, mannerismsText: e.target.value })}
                />
              </label>

              <div className="jg-char-row">
                <label className="jg-char-field">
                  <span>Voice</span>
                  <select
                    value={editing.voice_id}
                    onChange={(e) => setEditing({ ...editing, voice_id: e.target.value })}
                  >
                    {VOICE_PRESETS.map((v) => (
                      <option key={v.id} value={v.id}>
                        {v.label}
                      </option>
                    ))}
                  </select>
                </label>

                <label className="jg-char-field">
                  <span>Visual Face</span>
                  <select
                    value={editing.avatar_kind}
                    onChange={(e) =>
                      setEditing({ ...editing, avatar_kind: e.target.value as CharacterAvatarKind })
                    }
                  >
                    <option value="droid">Droid Visor (B-Bot)</option>
                    <option value="vrm">3D VRM Character</option>
                    <option value="image">2D Living Portrait</option>
                  </select>
                </label>
              </div>

              <div className="jg-char-form-actions">
                <button
                  type="button"
                  className="jg-char-ghost-btn"
                  onClick={() => {
                    setEditing(null);
                    setFormError('');
                  }}
                >
                  Cancel
                </button>
                <button type="submit" className="jg-char-primary-btn" disabled={busyId === '__save__'}>
                  {busyId === '__save__' ? 'Saving…' : 'Save Profile'}
                </button>
              </div>
            </form>
          ) : (
            <>
              <div className="jg-char-toolbar">
                <button
                  type="button"
                  className="jg-char-primary-btn"
                  onClick={() => {
                    setEditing({ ...EMPTY_DRAFT });
                    setFormError('');
                    setNotice('');
                  }}
                >
                  <Plus size={15} />
                  <span>New Profile</span>
                </button>
                <button type="button" className="jg-char-ghost-btn" onClick={onOpenAgents}>
                  <Bot size={15} />
                  <span>Manage Agents</span>
                </button>
              </div>

              {/* Default built-in Droid Visor baseline */}
              <div className={`jg-char-card ${!activeId ? 'is-active' : ''}`}>
                <div className="jg-char-card-top">
                  <div>
                    <div className="jg-char-card-title">
                      <strong>{defaultName} · Default</strong>
                      <span className="jg-char-pill">Droid Face</span>
                    </div>
                    <p className="jg-char-card-desc">
                      Clean B-Bot visor presence using your base identity with zero character overlay.
                    </p>
                  </div>
                  <button
                    type="button"
                    className={!activeId ? 'jg-char-active-btn' : 'jg-char-select-btn'}
                    disabled={!activeId || busyId !== null}
                    onClick={() => void handleActivate(null)}
                  >
                    {!activeId ? (
                      <>
                        <Check size={14} /> Active
                      </>
                    ) : busyId === '__default__' ? (
                      'Switching…'
                    ) : (
                      'Use Default'
                    )}
                  </button>
                </div>
              </div>

              {loading && characters.length === 0 ? (
                <p className="jg-char-empty" role="status">
                  Loading local personality profiles…
                </p>
              ) : characters.length === 0 ? (
                <div className="jg-char-empty-box">
                  <Sparkles size={18} />
                  <p>
                    No custom personality profiles yet. Create one (like <strong>Ares</strong>) and attach a{' '}
                    <code>.vrm</code> model or portrait image to bring it to life on Home.
                  </p>
                </div>
              ) : (
                <div className="jg-char-list">
                  {characters.map((card) => {
                    const isActive = activeId === card.character_id;
                    const busy = busyId === card.character_id;
                    return (
                      <article key={card.character_id} className={`jg-char-card ${isActive ? 'is-active' : ''}`}>
                        <div className="jg-char-card-top">
                          <div className="jg-char-card-info">
                            <div className="jg-char-card-title">
                              <strong>{card.name}</strong>
                              <span className="jg-char-pill">{characterVisualLabel(card)}</span>
                              {card.voice_id && (
                                <span className="jg-char-meta-pill">
                                  <Volume2 size={12} /> {card.voice_id}
                                </span>
                              )}
                            </div>
                            {(card.role || card.personality) && (
                              <p className="jg-char-card-desc">{card.role || card.personality}</p>
                            )}
                          </div>
                          <button
                            type="button"
                            className={isActive ? 'jg-char-active-btn' : 'jg-char-select-btn'}
                            disabled={isActive || busyId !== null}
                            onClick={() => void handleActivate(card.character_id)}
                          >
                            {isActive ? (
                              <>
                                <Check size={14} /> Active
                              </>
                            ) : busy ? (
                              'Switching…'
                            ) : (
                              'Activate'
                            )}
                          </button>
                        </div>

                        <div className="jg-char-card-actions">
                          <button
                            type="button"
                            className="jg-char-mini-btn"
                            disabled={busyId !== null}
                            onClick={() => pickVrm(card.character_id)}
                            title="Attach a .vrm or .glb 3D character model"
                          >
                            <Upload size={13} /> {card.model_url ? 'Replace VRM' : 'Upload VRM'}
                          </button>
                          <button
                            type="button"
                            className="jg-char-mini-btn"
                            disabled={busyId !== null}
                            onClick={() => pickPortrait(card.character_id)}
                            title="Attach a 2D portrait image"
                          >
                            <ImageIcon size={13} /> {card.portrait ? 'Replace Portrait' : 'Portrait'}
                          </button>
                          <button
                            type="button"
                            className="jg-char-mini-btn"
                            disabled={busyId !== null}
                            onClick={() => {
                              setEditing(toDraft(card));
                              setFormError('');
                            }}
                          >
                            <Pencil size={13} /> Edit
                          </button>
                          {card.source !== 'builtin' && (
                            <button
                              type="button"
                              className="jg-char-mini-btn is-danger"
                              disabled={busyId !== null}
                              onClick={() => void handleDelete(card)}
                              aria-label={`Delete ${card.name}`}
                            >
                              <Trash2 size={13} />
                            </button>
                          )}
                        </div>
                      </article>
                    );
                  })}
                </div>
              )}
            </>
          )}
        </div>
      </aside>
    </div>
  );
}
