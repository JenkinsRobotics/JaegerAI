import { useEffect, useState } from 'react';
import { api } from '../api';
import { SettingsPage } from '../SettingsPage';

type Credential = { name: string };

export function Credentials() {
  const [rows, setRows] = useState<Credential[]>();
  const [name, setName] = useState('');
  const [value, setValue] = useState('');
  const [busy, setBusy] = useState(false);
  const [listError, setListError] = useState('');
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');

  async function load() {
    try {
      setRows(await api<Credential[]>('/api/settings/credentials'));
      setListError('');
    } catch (failure) {
      setListError(String(failure));
    }
  }

  useEffect(() => { void load(); }, []);

  async function update(removedName?: string) {
    if (busy || (!removedName && (!name || !value))) return;
    setBusy(true);
    setError('');
    setNotice('');
    try {
      if (removedName) {
        await api('/api/settings/credentials/delete', { name: removedName });
        setRows(current => current?.filter(credential => credential.name !== removedName));
        setNotice('Credential removed. Restart the agent to disconnect loaded clients.');
      } else {
        await api('/api/credentials', { name, value });
        setValue('');
        setNotice('Credential saved. Select its environment variable name in Models or Integrations.');
      }
      await load();
    } catch (failure) {
      setError(String(failure));
    } finally {
      setBusy(false);
    }
  }

  return <SettingsPage title="Credentials" hint="Stored on this device. Secret values are never returned to the UI.">
    {error && <p role="alert">{error}</p>}
    {notice && <p role="status">{notice}</p>}
    <form className="settings-section" onSubmit={event => { event.preventDefault(); void update(); }}>
      <div className="setting-row">
        <label htmlFor="secret-name">Environment variable</label>
        <input id="secret-name" required pattern="[A-Za-z_][A-Za-z0-9_]*" maxLength={64} placeholder="OPENAI_API_KEY"
          disabled={busy} value={name} onChange={event => setName(event.target.value)} />
      </div>
      <div className="setting-row">
        <label htmlFor="secret-value">Secret</label>
        <input id="secret-value" required type="password" autoComplete="new-password"
          disabled={busy} value={value} onChange={event => setValue(event.target.value)} />
      </div>
      <div className="settings-buttons"><button disabled={busy || !name || !value}>Store credential</button></div>
    </form>
    <section className="settings-section">
      <h2>Stored credentials</h2>
      {listError && <p role="alert">{listError} <button disabled={busy} onClick={() => void load()}>Reload credentials</button></p>}
      {rows?.map(row => <div className="setting-row" key={row.name}>
        <span>{row.name}</span>
        <button disabled={busy} aria-label={`Remove ${row.name}`}
          onClick={() => { if (confirm(`Remove ${row.name} from this device?`)) void update(row.name); }}>Remove</button>
      </div>)}
      {rows?.length === 0 && <p>No credentials stored. Local models do not require a cloud API key.</p>}
    </section>
  </SettingsPage>;
}
