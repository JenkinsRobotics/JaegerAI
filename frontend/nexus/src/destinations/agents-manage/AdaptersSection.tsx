import { useEffect, useRef, useState } from 'react';
import type { Gateway } from '../../gateway/types.ts';
import './agents-manage.css';

type AdapterRow = {
  adapter_type: string;
  label: string;
  billing_type?: string;
  description?: string;
  probe?: { available?: boolean; binary_or_url?: string; detail?: string };
};

export interface AdaptersSectionProps {
  gateway?: Gateway | null;
}

/**
 * External agent adapters panel (moved from Agents tab to Settings > Integrations).
 * Probe status explicitly communicates binary/endpoint availability only — not proof that an agent works.
 */
export function AdaptersSection({ gateway }: AdaptersSectionProps) {
  const [adapters, setAdapters] = useState<AdapterRow[] | null>(null);
  const [probing, setProbing] = useState('');
  const [importNote, setImportNote] = useState('');
  const fileRef = useRef<HTMLInputElement>(null);

  async function loadAdapters() {
    try {
      const d = await gateway?.listAdapters?.();
      if (d && Array.isArray(d.adapters)) setAdapters(d.adapters as AdapterRow[]);
      else setAdapters([]);
    } catch {
      setAdapters([]);
    }
  }

  useEffect(() => {
    void loadAdapters();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [gateway]);

  async function reprobe(adapterType: string) {
    setProbing(adapterType);
    try {
      await gateway?.probeAdapter?.(adapterType);
      await loadAdapters();
    } finally {
      setProbing('');
    }
  }

  async function handleImportFile(file: File) {
    setImportNote('');
    try {
      const raw = JSON.parse(await file.text()) as Record<string, unknown>;
      const d = await gateway?.importAgentProfile?.(raw);
      const profile = d?.profile as { name?: string } | undefined;
      setImportNote(
        d?.ok
          ? `Imported profile "${profile?.name || 'ok'}".`
          : String(d?.error || '') || 'Import failed.',
      );
    } catch {
      setImportNote('Invalid JSON profile file.');
    }
  }

  if (!adapters || adapters.length === 0) return null;

  return (
    <section className="jg-agents-form" aria-label="External agent adapters">
      <div className="jg-agents-toolbar">
        <div>
          <h3>External Agent Adapters ({adapters.length})</h3>
          <p className="jg-agents-subtitle">
            Probe checks show binary or endpoint availability only — not proof that an agent will succeed on a task.
          </p>
        </div>
        <div>
          <input
            ref={fileRef}
            type="file"
            accept=".json"
            style={{ display: 'none' }}
            onChange={(e) => {
              const f = e.target.files?.[0];
              if (f) void handleImportFile(f);
              e.target.value = '';
            }}
          />
          <button
            type="button"
            className="jg-agents-btn"
            onClick={() => fileRef.current?.click()}
          >
            Import JSON profile…
          </button>
        </div>
      </div>

      {importNote ? <p role="status">{importNote}</p> : null}

      <div className="jg-agents-list">
        {adapters.map((a) => {
          const ok = a.probe?.available === true;
          return (
            <div key={a.adapter_type} className="jg-adapter-row">
              <div>
                <strong>{a.label || a.adapter_type}</strong>
                <div className="jg-agents-subtitle">
                  {a.probe?.binary_or_url || a.description || a.adapter_type}
                </div>
              </div>
              <div className="jg-agents-actions">
                <span className={ok ? 'jg-adapter-status-ok' : 'jg-adapter-status-off'}>
                  {ok ? 'Available (not verified end-to-end)' : 'Unavailable'}
                </span>
                <button
                  type="button"
                  className="jg-agents-btn"
                  disabled={probing === a.adapter_type}
                  onClick={() => void reprobe(a.adapter_type)}
                >
                  {probing === a.adapter_type ? 'Checking…' : 'Check availability'}
                </button>
              </div>
            </div>
          );
        })}
      </div>
    </section>
  );
}
