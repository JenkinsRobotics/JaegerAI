import { useMemo, useState } from "react";
import { ShieldCheck, Sparkles } from "lucide-react";
import { EmptyState, PageHeader, SectionCard, StatGrid, StatusBadge } from "./WorkspaceChrome";

export interface SkillItem {
  name: string;
  path: string;
  security_verdict?: string;
}

export function SkillsPage({ skills }: { skills: SkillItem[] }) {
  const [query, setQuery] = useState("");
  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return skills;
    return skills.filter((s) => s.name.toLowerCase().includes(q) || s.path.toLowerCase().includes(q));
  }, [skills, query]);

  const cleanCount = skills.filter((s) => (s.security_verdict || "scanned").toLowerCase() !== "blocked").length;

  return (
    <div className="jg-content jg-workspace-page">
      <PageHeader
        eyebrow="Capabilities"
        icon={<Sparkles size={14} />}
        title="Installed Skills"
        subtitle="Modular instruction packs verified by Hermes Skills Guard before activation."
        actions={
          <input
            className="jg-input jg-page-search"
            type="search"
            placeholder="Filter skills…"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
          />
        }
      />

      <StatGrid
        items={[
          { label: "Discovered Skills", value: skills.length },
          { label: "Verified Safe", value: cleanCount, tone: cleanCount > 0 ? "ok" : "default" },
        ]}
      />

      <SectionCard title="Skill Registry" subtitle="Skills loaded from your Jaeger workspace and global config.">
        {filtered.length === 0 ? (
          <EmptyState
            icon={<ShieldCheck size={22} />}
            title={skills.length === 0 ? "No skills discovered yet" : "No matching skills"}
            description="Drop SKILL.md folders into your Jaeger skills directory and they will be scanned and listed here."
          />
        ) : (
          <div className="jg-list-stack">
            {filtered.map((s) => {
              const verdict = s.security_verdict || "scanned";
              const tone = verdict.toLowerCase().includes("block") || verdict.toLowerCase().includes("warn") ? "warn" : "ok";
              return (
                <div key={s.path} className="jg-list-row">
                  <div className="jg-list-row-copy">
                    <strong>{s.name}</strong>
                    <span className="jg-muted">{s.path}</span>
                  </div>
                  <StatusBadge tone={tone}>{verdict}</StatusBadge>
                </div>
              );
            })}
          </div>
        )}
      </SectionCard>
    </div>
  );
}
