/** memory page: owns its catalog queries and form state. */
import { useState } from 'react';
import { api } from '../api';
import { SettingsPage } from '../SettingsPage';
import { Card, Field } from './controls';
import { useDraft, usePageControls, usePageQuery, type PageProps } from './usePageControls';
export function MemoryPage(props: PageProps) {
  const { act, setError } = props;
  const { search, matches } = usePageControls(props);
  const [facts, setFacts] = useState<Record<string, string>>({});
  const [factKey, setFactKey] = useDraft('agent-memory-factKey');
  const [factValue, setFactValue] = useDraft('agent-memory-factValue');
  usePageQuery('/api/memory', setFacts, setError, 30000);
  return (
    <SettingsPage title="Memory" hint="Review and edit the facts saved by the agent.">
      <Card title="Remember a fact">
        <form
          onSubmit={(e) => {
            e.preventDefault();
            void act(async () => {
              await api("/api/memory", { key: factKey, value: factValue });
              setFacts(await api("/api/memory"));
              setFactKey("");
              setFactValue("");
            }, "Fact saved.");
          }}
        >
          <div className="form-grid">
            <Field label="Key">
              <input
                required
                value={factKey}
                onChange={(e) => setFactKey(e.target.value)}
              />
            </Field>
            <Field label="Value">
              <input
                required
                value={factValue}
                onChange={(e) => setFactValue(e.target.value)}
              />
            </Field>
          </div>
          <button className="primary" disabled={!factKey || !factValue}>
            Save fact
          </button>
        </form>
      </Card>
      <Card title="Saved facts">
        {search}
        {Object.entries(facts)
          .filter(([k, v]) => matches(k + " " + v))
          .map(([k, v]) => (
            <div className="list-row" key={k}>
              <div>
                <strong>{k}</strong>
                <span>{v}</span>
              </div>
              <button
                onClick={() => {
                  setFactKey(k);
                  setFactValue(v);
                }}
              >
                Edit
              </button>
              <button
                onClick={() =>
                  act(async () => {
                    await api("/api/memory", { key: k, delete: true });
                    setFacts(await api("/api/memory"));
                  }, "Fact forgotten.")
                }
              >
                Forget
              </button>
            </div>
          ))}
        {!Object.keys(facts).length && <p className="dim">No saved facts.</p>}
      </Card>
    </SettingsPage>
  );
}
