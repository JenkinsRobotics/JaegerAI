import {useState} from 'react';
import {api} from '../api';
import {SettingsPage} from '../SettingsPage';
type Report = {
  ok: boolean;
  checks: { name: string; ok: boolean; detail: string; count: number }[];
};
export function Maintenance() {
  const [report,setReport]=useState<Report>(), [busy,setBusy]=useState(false), [error,setError]=useState('');
  async function run() {
    setBusy(true);setError('');
    try {setReport(await api('/api/diagnostics',{}));}
    catch(e) {setError(String(e));}
    finally {setBusy(false);}
  }
  return <SettingsPage title="Diagnostics" hint="Run the same model-free health checks as jaeger_agent selfcheck.">
    <button disabled={busy} onClick={()=>void run()}>{busy?'Checking…':'Run selfcheck'}</button>
    {error && <p role="alert">{error}</p>}
    <section className="settings-section">
      <p>Checks tool schemas, skill references, adapters and installed dependencies. This does not load a model or operate hardware.</p>
      {report && <><p role="status">{report.ok?'All checks passed.':'Some checks need attention.'}</p>
      {report.checks.map(c=><div key={c.name} className="settings-check"><span>{c.ok?'✓':'!'}</span><div>{c.name}<small>{c.detail}</small></div></div>)}</>}
    </section>
  </SettingsPage>;
}
