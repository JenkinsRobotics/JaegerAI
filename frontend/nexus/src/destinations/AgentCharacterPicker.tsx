import { useEffect, useState } from 'react';
import {
  activateCharacter,
  characterVisualLabel,
  listCharacters,
  type CharacterProfile,
} from '../gateway/characters.ts';

/**
 * Clean bridge between Agents (who do work) and Characters (reusable personality/voice/face profiles).
 * Swapping a character never touches agent history, memory, or tool permissions.
 */
export function AgentCharacterPicker({
  onOpenHome,
}: {
  onOpenHome: () => void;
}) {
  const [characters, setCharacters] = useState<CharacterProfile[]>([]);
  const [activeId, setActiveId] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState('');

  useEffect(() => {
    const controller = new AbortController();
    setLoading(true);
    void listCharacters(controller.signal)
      .then((res) => {
        setCharacters(res.characters ?? []);
        setActiveId(res.active_character_id ?? null);
      })
      .catch(() => {
        setCharacters([]);
      })
      .finally(() => setLoading(false));
    return () => controller.abort();
  }, []);

  async function handleChange(nextId: string) {
    setBusy(true);
    setNotice('');
    try {
      const target = nextId === '__default__' ? null : nextId;
      const res = await activateCharacter(target);
      setActiveId(res.active_character_id ?? null);
      setNotice('Updated active personality profile. Memory, tools, and history remain unchanged.');
    } catch (err) {
      setNotice(err instanceof Error ? err.message : 'Could not switch personality profile.');
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="agent-overview-stack" aria-label="Personality and Face">
      <h2>Personality &amp; Face</h2>
      <div className="agent-overview-row">
        <span>Active profile</span>
        <span style={{ display: 'inline-flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
          <select
            aria-label="Assigned personality profile"
            value={activeId ?? '__default__'}
            disabled={loading || busy}
            onChange={(e) => void handleChange(e.target.value)}
          >
            <option value="__default__">Jaeger · Default (Droid Face)</option>
            {characters.map((c) => (
              <option key={c.character_id} value={c.character_id}>
                {c.name} · {characterVisualLabel(c)}
              </option>
            ))}
          </select>
          <button type="button" onClick={onOpenHome}>
            Customize on Home →
          </button>
        </span>
      </div>
      {notice && <p role="status">{notice}</p>}
    </section>
  );
}
