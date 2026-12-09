import { useEffect, useState, type Dispatch, type FormEvent, type SetStateAction } from "react";
import { Brain, Plus, Trash2 } from "lucide-react";
import { EmptyState, PageHeader, SectionCard, StatGrid, StatusBadge } from "./WorkspaceChrome";

export interface LearningEntry {
  entry_id: string;
  scope: string;
  subject: string;
  content: string;
  importance: number;
  recall_count: number;
}

export interface FactEntry {
  subject: string;
  key: string;
  value: string;
}

async function readResult<T>(response: Response, fallback: string): Promise<T> {
  const result = await response.json().catch(() => null);
  if (!response.ok || !result || result.ok === false) throw new Error(result?.error || fallback);
  return result;
}

export function MemoryPage({
  baseUrl,
  learning,
  facts,
  onLearningChange,
  onFactsChange,
}: {
  baseUrl: string;
  learning: LearningEntry[];
  facts: FactEntry[];
  onLearningChange: Dispatch<SetStateAction<LearningEntry[]>>;
  onFactsChange: Dispatch<SetStateAction<FactEntry[]>>;
}) {
  const [learningQuery, setLearningQuery] = useState("");
  const [searchResults, setSearchResults] = useState<LearningEntry[] | null>(null);
  const [learningError, setLearningError] = useState("");
  const [forgetting, setForgetting] = useState(false);
  const [factDraft, setFactDraft] = useState({ key: "", value: "" });
  const [factError, setFactError] = useState("");
  const [savingFact, setSavingFact] = useState(false);
  const query = learningQuery.trim();
  const visibleLearning = query ? searchResults : learning;

  useEffect(() => {
    if (!query) return;
    const controller = new AbortController();
    void fetch(`${baseUrl}/v1/memory/learning?q=${encodeURIComponent(query)}`, { signal: controller.signal })
      .then(response => readResult<{ entries: LearningEntry[] }>(response, "Could not search learned memories."))
      .then(({ entries }) => {
        if (!controller.signal.aborted) setSearchResults(entries);
      })
      .catch(error => {
        if (!controller.signal.aborted) setLearningError(error.message);
      });
    return () => controller.abort();
  }, [baseUrl, query, learning]);

  async function forget(entryId: string) {
    setForgetting(true);
    setLearningError("");
    try {
      const response = await fetch(`${baseUrl}/v1/memory/learning/${encodeURIComponent(entryId)}?cascade=true`, { method: "DELETE" });
      const { ok, removed } = await readResult<{ ok?: boolean; removed?: string[] }>(response, "Could not forget that memory.");
      if (ok !== true || !Array.isArray(removed) || !removed.includes(entryId)) {
        throw new Error("Gateway did not confirm that this memory was forgotten.");
      }
      const deleted = new Set(removed);
      const remaining = (entries: LearningEntry[]) => entries.filter(entry => !deleted.has(entry.entry_id));
      onLearningChange(remaining);
      setSearchResults(entries => entries && remaining(entries));
    } catch (error) {
      setLearningError(String(error instanceof Error ? error.message : error));
    } finally {
      setForgetting(false);
    }
  }

  async function remember(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const key = factDraft.key.trim();
    const value = factDraft.value.trim();
    if (!key || savingFact) return;
    setSavingFact(true);
    setFactError("");
    try {
      const response = await fetch(`${baseUrl}/v1/memory/facts`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ key, value }),
      });
      const saved = await readResult<{ ok?: boolean; key?: string; value?: string }>(response, "Could not save the fact.");
      if (saved.ok !== true || saved.key !== key || saved.value !== value) {
        throw new Error("Gateway did not confirm the submitted fact.");
      }
      const fact = { subject: "user", key, value };
      onFactsChange(current => [fact, ...current.filter(item => item.subject !== fact.subject || item.key !== key)].slice(0, 200));
      setFactDraft(current => current === factDraft ? { key: "", value: "" } : current);
    } catch (error) {
      setFactError(String(error instanceof Error ? error.message : error));
    } finally {
      setSavingFact(false);
    }
  }
  return (
    <div className="jg-content jg-workspace-page">
      <PageHeader
        eyebrow="Knowledge & Recall"
        icon={<Brain size={14} />}
        title="Memory 2.0 Inspector"
        subtitle="Search learned memories with cascading forget and manage structured owner facts."
      />

      <StatGrid
        items={[
          { label: "Learned Memories", value: learning.length, tone: learning.length > 0 ? "accent" : "default" },
          { label: "Structured Facts", value: facts.length, tone: facts.length > 0 ? "ok" : "default" },
        ]}
      />

      <SectionCard
        title="Learned Memories (Cascading Forget)"
        subtitle="Memories recalled automatically into Jaeger's context window."
        right={
          <input
            className="jg-input jg-page-search"
            type="search"
            aria-label="Search learned memories"
            placeholder="Recall search..."
            value={learningQuery}
            onChange={(e) => {
              if (e.target.value.trim() !== query) {
                setSearchResults(null);
                setLearningError("");
              }
              setLearningQuery(e.target.value);
            }}
          />
        }
      >
        {learningError && <p role="alert">{learningError}</p>}
        {visibleLearning === null ? (
          !learningError && <p role="status">Searching learned memories…</p>
        ) : visibleLearning.length === 0 ? (
          <EmptyState
            icon={<Brain size={22} />}
            title="No learned memories matched"
            description="As you work with Jaeger, durable preferences, lessons, and project context are indexed here."
          />
        ) : (
          <div className="jg-list-stack">
            {visibleLearning.map((entry) => (
              <div key={entry.entry_id} className="jg-list-row">
                <div className="jg-list-row-copy">
                  <div className="jg-row-meta">
                    <StatusBadge tone="accent">{entry.scope}</StatusBadge>
                    <span>{entry.content}</span>
                  </div>
                </div>
                <button
                  type="button"
                  className="jg-btn-ghost"
                  disabled={forgetting}
                  onClick={() => void forget(entry.entry_id)}
                >
                  <Trash2 size={13} aria-hidden="true" />
                  <span>Forget</span>
                </button>
              </div>
            ))}
          </div>
        )}
      </SectionCard>

      <SectionCard title="Structured Facts" subtitle="Explicit key-value facts pinned for Jaeger across sessions.">
        <form className="jg-inline-form" onSubmit={remember}>
          <input className="jg-input" aria-label="Fact key" placeholder="Fact key" value={factDraft.key} onChange={(e) => setFactDraft({ ...factDraft, key: e.target.value })} />
          <input className="jg-input" aria-label="Fact value" placeholder="Fact value" value={factDraft.value} onChange={(e) => setFactDraft({ ...factDraft, value: e.target.value })} />
          <button type="submit" className="jg-btn jg-btn-primary" disabled={savingFact || !factDraft.key.trim()}>
            <Plus size={14} aria-hidden="true" />
            <span>Remember</span>
          </button>
        </form>
        {factError && <p role="alert">{factError}</p>}

        {facts.length > 0 && (
          <div className="jg-list-stack">
            {facts.map((f) => (
              <div key={`${f.subject}:${f.key}`} className="jg-list-row">
                <div className="jg-list-row-copy">
                  <strong>{f.key}</strong>
                  <span className="jg-muted">{f.value}</span>
                </div>
                <StatusBadge>{f.subject}</StatusBadge>
              </div>
            ))}
          </div>
        )}
      </SectionCard>
    </div>
  );
}
