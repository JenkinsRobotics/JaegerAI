import { useEffect, useState } from 'react';

type Identity = Record<string, string>;
const labels = {
  callsign: 'Callsign',
  expertise: 'Expertise',
  backstory: 'Backstory · fictional',
  personality: 'Personality & humor',
  values: 'Values',
  blind_spot: 'Blind spot',
  ambition: 'Ambition',
  relationships: 'Team relationships',
  pronouns: 'Pronouns',
  voice: 'Speaking style',
  appearance: 'Appearance description',
};

export function IdentityFields({
  data,
  change,
  busy,
}: {
  data: Identity;
  change: (value: Identity) => void;
  busy: boolean;
}) {
  return (
    <div className="native-identity-fields">
      {Object.entries(labels).map(([key, label]) => (
        <label key={key}>
          {label}
          <textarea
            disabled={busy}
            rows={key === 'backstory' ? 4 : 2}
            maxLength={key === 'callsign' ? 80 : 480}
            value={data[key] ?? ''}
            onChange={(e) => change({ ...data, [key]: e.target.value })}
          />
        </label>
      ))}
    </div>
  );
}

export function IdentityEditor({
  id,
  request,
}: {
  id: string;
  request: (id: string, data?: Identity) => Promise<Identity>;
}) {
  const [saved, setSaved] = useState<Identity | undefined>(undefined);
  const [draft, edit] = useState<Identity | undefined>(undefined);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState('');
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState('');
  const [attempt, retry] = useState(0);

  useEffect(() => {
    let active = true;
    setSaved(undefined);
    edit(undefined);
    setLoading(true);
    setLoadError('');
    setNotice('');
    request(id).then(
      (data) => {
        if (!active) return;
        setSaved(data);
        setLoading(false);
      },
      () => {
        if (!active) return;
        setLoadError('Identity unavailable.');
        setLoading(false);
      },
    );
    return () => {
      active = false;
    };
  }, [request, id, attempt]);

  async function save() {
    if (!draft || busy) return;
    setBusy(true);
    setNotice('');
    try {
      setSaved(await request(id, draft));
      edit(undefined);
      setNotice('Saved for the next message.');
    } catch {
      setNotice('Could not confirm save. Check the text length and connection.');
    } finally {
      setBusy(false);
    }
  }

  if (loading) {
    return <p role="status">Loading identity…</p>;
  }

  if (loadError || !saved) {
    return (
      <p role="alert">
        {loadError || 'Identity unavailable.'}{' '}
        <button type="button" onClick={() => retry((n) => n + 1)}>
          Retry
        </button>
      </p>
    );
  }

  const populatedEntries = Object.entries(labels).filter(
    ([key]) => key !== 'callsign' && key !== 'pronouns' && Boolean(saved[key]),
  );

  return (
    <section className="native-identity">
      <h3>Teammate identity</h3>
      {draft ? (
        <form
          onSubmit={(e) => {
            e.preventDefault();
            void save();
          }}
        >
          <IdentityFields data={draft} change={edit} busy={busy} />
          <div className="jg-agents-actions">
            <button
              type="button"
              className="jg-agents-btn"
              disabled={busy}
              onClick={() => {
                edit(undefined);
                setNotice('');
              }}
            >
              Cancel
            </button>
            <button type="submit" className="jg-agents-btn jg-agents-btn-primary" disabled={busy}>
              {busy ? 'Saving…' : 'Save identity'}
            </button>
          </div>
        </form>
      ) : (
        <>
          <h4>
            {saved.callsign || id} {saved.pronouns ? <small>· {saved.pronouns}</small> : null}
          </h4>
          {populatedEntries.length === 0 ? (
            <p className="jg-agents-subtitle">No custom identity details saved yet.</p>
          ) : (
            <dl>
              {populatedEntries.map(([key, label]) => (
                <div key={key}>
                  <dt>{label}</dt>
                  <dd>{saved[key]}</dd>
                </div>
              ))}
            </dl>
          )}
          <button
            type="button"
            className="jg-agents-btn"
            onClick={() => {
              edit(saved);
              setNotice('');
            }}
          >
            Edit identity
          </button>
        </>
      )}
      {notice ? <p role="status">{notice}</p> : null}
    </section>
  );
}
