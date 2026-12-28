import { useEffect, useMemo, useState } from 'react';
import type { TabProps } from './shared.ts';
import {
  listSkillImporters,
  listSkillsCatalog,
  runSkillImporter,
  type SkillCatalogEntry,
  type SkillImporterEntry,
} from '../gateway/agentConfig.ts';

export default function Skills(_props: TabProps) {
  const [skills, setSkills] = useState<SkillCatalogEntry[]>([]);
  const [importers, setImporters] = useState<SkillImporterEntry[]>([]);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [query, setQuery] = useState('');
  const [notice, setNotice] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  async function load() {
    setLoading(true);
    setError(null);
    try {
      const [sk, imp] = await Promise.allSettled([listSkillsCatalog(), listSkillImporters()]);
      if (sk.status === 'fulfilled') setSkills(sk.value);
      else setError('Unable to load skills catalog.');
      if (imp.status === 'fulfilled') setImporters(imp.value);
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    void load();
  }, []);

  async function handleImport(importerId: string) {
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      await runSkillImporter(importerId, { dryRun: false });
      setNotice('Imported skills from ' + importerId + '.');
      await load();
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : 'Skill import failed');
    } finally {
      setBusy(false);
    }
  }

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return skills;
    return skills.filter(
      (s) =>
        (s.name || s.id).toLowerCase().includes(q) ||
        (s.description ?? '').toLowerCase().includes(q) ||
        (s.source ?? '').toLowerCase().includes(q),
    );
  }, [skills, query]);

  return (
    <section>
      {notice ? <p role="status" className="ns-line">{notice}</p> : null}
      {error ? <p role="alert" className="ns-line">{error}</p> : null}

      {importers.length > 0 ? (
        <>
          <h2>Skill Importers</h2>
          <div className="ns-card">
            {importers.map((imp) => (
              <div className="ns-line" key={imp.id} style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 12 }}>
                <div>
                  <strong>{imp.label || imp.id}</strong>
                  {imp.description ? <div style={{ fontSize: 12, opacity: 0.75 }}>{imp.description}</div> : null}
                </div>
                <button type="button" disabled={busy} onClick={() => void handleImport(imp.id)}>
                  Import
                </button>
              </div>
            ))}
          </div>
        </>
      ) : null}

      <h2>Installed Skills ({skills.length})</h2>
      <div style={{ display: 'flex', gap: 8, marginBottom: 10 }}>
        <input
          type="search"
          placeholder="Filter skills by name or description…"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          style={{ flex: 1, padding: '6px 10px' }}
        />
        <button type="button" onClick={() => void load()} disabled={loading || busy}>Refresh</button>
      </div>
      <div className="ns-card">
        {loading && skills.length === 0 ? (
          <div className="ns-line">Loading skills…</div>
        ) : filtered.length === 0 ? (
          <div className="ns-line">No skills found.</div>
        ) : (
          filtered.map((s) => (
            <div className="ns-line" key={s.id || s.name} style={{ display: 'flex', justifyContent: 'space-between', gap: 12 }}>
              <div style={{ minWidth: 0 }}>
                <strong>{s.name || s.id}</strong>
                {s.description ? <div style={{ fontSize: 12, opacity: 0.75 }}>{s.description}</div> : null}
              </div>
              <span style={{ fontSize: 11, opacity: 0.7, whiteSpace: 'nowrap' }}>
                {s.enabled === false ? 'disabled' : 'active'}
                {s.source ? ' · ' + s.source : ''}
              </span>
            </div>
          ))
        )}
      </div>
    </section>
  );
}
