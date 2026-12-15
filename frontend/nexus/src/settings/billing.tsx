import { useEffect, useState } from 'react';
import type { TabProps } from './shared';

type Allowance = { provider: string; remaining: number; reset?: string };
const display = (value: unknown) => typeof value === 'string' ? value.trim() : '';

// Provider allowance is shared across models. It is not a Jaeger credit balance.
async function allowances(gateway: TabProps['gateway']) {
  const rows = new Map<string, Allowance>();
  for (const model of await gateway.listModels()) {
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
  const client = (gateway as TabProps['gateway'] & { settings?: {
    read(tab: string): Promise<Record<string, unknown>>;
    action(tab: string, action: string, input?: Record<string, unknown>): Promise<Record<string, unknown>>;
  } })?.settings;
  const [account, setAccount] = useState<Record<string, unknown>>({});
  const [usage, setUsage] = useState<Allowance[]>([]);
  const [loading, setLoading] = useState(true);
  const [revision, refresh] = useState(0);
  const [pending, setPending] = useState('');
  const [feedback, setFeedback] = useState('');

  useEffect(() => {
    let active = true;
    let reading = false;
    async function read() {
      if (reading) return;
      reading = true;
      const [billing, models] = await Promise.allSettled([
        Promise.resolve().then(() => client?.read('billing')), allowances(gateway)
      ]);
      reading = false;
      if (!active) return;
      const data = billing.status === 'fulfilled' && billing.value;
      setAccount(data && data.ok !== false && !data.error && data.available !== false ? data : {});
      setUsage(models.status === 'fulfilled' ? models.value : []);
      setLoading(false);
    }
    const onFocus = () => { if (!document.hidden) void read(); };
    setLoading(true);
    void read();
    window.addEventListener('focus', onFocus);
    const timer = window.setInterval(onFocus, 30_000);
    return () => {
      active = false;
      window.removeEventListener('focus', onFocus);
      window.clearInterval(timer);
    };
  }, [gateway, client, revision]);

  // Only request provider-managed screens. Never submit a purchase or payment details.
  async function request(action: string, label: string, input?: Record<string, unknown>) {
    if (pending) return;
    setPending(action);
    setFeedback('');
    try {
      const result = await client?.action('billing', action, input);
      if (!result || result.error || result.ok === false || result.available === false ||
          (result.opened !== true && result.applied !== true)) {
        setFeedback(`${label} is unavailable through Jaeger.`);
      } else {
        refresh(value => value + 1);
      }
    } catch {
      setFeedback(`Jaeger couldn’t confirm “${label}”. Check your provider before retrying.`);
    } finally {
      setPending('');
    }
  }

  const fallback = loading && client ? 'Loading…' : 'Unavailable';
  const keepGoing = account.keep_going_on_credits;
  const rows = [
    ['Current plan', display(account.plan), 'view_plans', 'View plans'],
    ['Credit balance', display(account.balance), 'open_top_up', 'Buy credits'],
    ['Auto-refill', typeof account.auto_refill === 'boolean' ? (account.auto_refill ? 'On' : 'Off') : '', 'open_auto_refill', 'Manage auto-refill'],
    ['Payment method', display(account.payment_method_label), 'open_payment_method', 'Manage payment']
  ];

  return <>
    <section>
      <h2>Plan &amp; credits</h2>
      <div className="ns-card">
        {rows.map(([title, value, action, label]) => <div className="ns-line" key={action}>
          <div><strong>{title}</strong><p>{value || fallback}</p></div>
          <button type="button" disabled={!!pending} onClick={() => void request(action, label)}>
            {pending === action ? 'Opening…' : label}
          </button>
        </div>)}
        {typeof keepGoing === 'boolean' && <div className="ns-line">
          <div><strong>Keep going on credits</strong><p>Use paid credits when the plan allowance runs out.</p></div>
          <input type="checkbox" aria-label="Keep going on credits" checked={keepGoing} disabled={!!pending || loading}
            onChange={() => {
              if (!keepGoing && !window.confirm('Allow Jaeger to spend paid credits when your plan allowance runs out?')) return;
              void request('keep_going_on_credits', 'Changing credit use', { enabled: !keepGoing });
            }} />
        </div>}
      </div>
      {feedback && <p role="status">{feedback}</p>}
    </section>
    <section>
      <h2>Provider usage</h2>
      <div className="ns-card">
        {usage.map(row => <div className="ns-line" key={row.provider}>
          <div><strong>{row.provider}</strong><p>{row.remaining}% remaining{row.reset && ` · Resets ${row.reset}`}</p></div>
          <progress aria-label={`${row.provider} allowance remaining`} max={100} value={row.remaining} />
        </div>)}
        <div className="ns-line">
          <div><strong>Jaeger providers</strong><p>{usage.length ? 'Allowances may be shared with other apps.' : loading ? 'Checking allowances…' : 'Provider usage is unavailable.'}</p></div>
          <button type="button" onClick={() => open('usage')}>View usage</button>
          <button type="button" disabled={loading || !!pending} onClick={() => refresh(value => value + 1)}>Refresh</button>
        </div>
      </div>
    </section>
  </>;
}
