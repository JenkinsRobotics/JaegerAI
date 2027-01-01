import { useEffect, useState } from 'react';
import type { TabProps } from './shared';

type Allowance = { provider: string; remaining: number; reset?: string };
const display = (value: unknown) => typeof value === 'string' ? value.trim() : '';

// Provider allowance is shared across models. It is not a Jaeger credit balance.
async function allowances(gateway: TabProps['gateway']) {
  const rows = new Map<string, Allowance>();
  for (const model of await gateway.listModels(true)) {
    const provider = model.providerLabel || model.provider;
    const usage = model.usage;
    if (!provider || !usage || !Number.isFinite(usage.remaining_percent) ||
        usage.remaining_percent < 0 || usage.remaining_percent > 100) continue;
    const reset = usage.resets_at && Date.parse(usage.resets_at);
    const id = model.provider || provider;
    rows.set(id, { provider, remaining: usage.remaining_percent,
      reset: typeof reset === 'number' && Number.isFinite(reset) ? new Date(reset).toLocaleString() : undefined });
  }
  return [...rows.values()];
}

export default function Page({gateway, open}: TabProps) {
  const [usage,setUsage]=useState<Allowance[]>([])
  const [loading,setLoading]=useState(true)
  const [revision,refresh]=useState(0)
  const [error,setError]=useState(false)
  useEffect(()=>{
    let live=true
    setLoading(true);setError(false);setUsage([])
    allowances(gateway).then(rows=>{if(live)setUsage(rows)}).catch(()=>{if(live)setError(true)})
      .finally(()=>{if(live)setLoading(false)})
    return ()=>{live=false}
  },[gateway,revision])
  return <>
    <section><h2>Connected plans</h2><div className="ns-card">
      <div className="ns-line"><div><strong>Subscription accounts</strong>
        <p>Each provider manages its own billing. This page shows the balances reported to Jaeger.</p></div>
        <button onClick={()=>open('providers')}>Manage accounts</button>
      </div>
    </div></section>
    <section>
      <h2>Provider usage</h2>
      <div className="ns-card">
        {usage.map(row => <div className="ns-line" key={row.provider}>
          <div><strong>{row.provider}</strong><p>{row.remaining}% remaining{row.reset && ` · Resets ${row.reset}`}</p></div>
          <progress aria-label={`${row.provider} allowance remaining`} max={100} value={row.remaining} />
        </div>)}
        <div className="ns-line">
          <div><strong>Jaeger providers</strong><p>{usage.length ? 'Allowances may be shared with other apps.' : loading ? 'Checking allowances…' : error ? 'Could not load provider usage.' : 'No provider has reported a balance.'}</p></div>
          <button type="button" onClick={() => open('usage')}>View usage</button>
          <button type="button" disabled={loading} onClick={() => refresh(value => value + 1)}>Refresh</button>
        </div>
      </div>
    </section>
  </>;
}
