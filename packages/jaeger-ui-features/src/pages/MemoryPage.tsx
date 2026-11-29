import { useState } from "react";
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
  onLearningChange: (next: LearningEntry[]) => void;
  onFactsChange: (next: FactEntry[]) => void;
}) {
  const [learningQuery, setLearningQuery] = useState("");
  const [factKey, setFactKey] = useState("");
  const [factVal, setFactVal] = useState("");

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
            placeholder="Recall search..."
            value={learningQuery}
            onChange={async (e) => {
              const q = e.target.value;
              setLearningQuery(q);
              const r = await fetch(`${baseUrl}/v1/memory/learning?q=${encodeURIComponent(q)}`);
              if (r.ok) onLearningChange((await r.json()).entries ?? []);
            }}
          />
        }
      >
        {learning.length === 0 ? (
          <EmptyState
            icon={<Brain size={22} />}
            title="No learned memories matched"
            description="As you work with Jaeger, durable preferences, lessons, and project context are indexed here."
          />
        ) : (
          <div className="jg-list-stack">
            {learning.map((entry) => (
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
                  onClick={async () => {
                    await fetch(`${baseUrl}/v1/memory/learning/${encodeURIComponent(entry.entry_id)}?cascade=true`, {
                      method: "DELETE",
                    });
                    onLearningChange(learning.filter((x) => x.entry_id !== entry.entry_id));
                  }}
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
        <form
          className="jg-inline-form"
          onSubmit={async (e) => {
            e.preventDefault();
            if (!factKey.trim()) return;
            await fetch(`${baseUrl}/v1/memory/facts`, {
              method: "POST",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify({ key: factKey.trim(), value: factVal.trim() }),
            });
            setFactKey("");
            setFactVal("");
            const r = await fetch(`${baseUrl}/v1/memory/facts`);
            if (r.ok) onFactsChange((await r.json()).facts ?? []);
          }}
        >
          <input className="jg-input" placeholder="Fact key" value={factKey} onChange={(e) => setFactKey(e.target.value)} />
          <input className="jg-input" placeholder="Fact value" value={factVal} onChange={(e) => setFactVal(e.target.value)} />
          <button type="submit" className="jg-btn jg-btn-primary">
            <Plus size={14} aria-hidden="true" />
            <span>Remember</span>
          </button>
        </form>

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
