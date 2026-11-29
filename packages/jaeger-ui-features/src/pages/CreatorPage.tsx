import { useState } from "react";
import {
  ArrowRight,
  CheckCircle2,
  Clapperboard,
  Download,
  Film,
  FolderOpen,
  Plus,
  ShieldCheck,
  Target,
} from "lucide-react";
import type { MediaArchiveItem } from "./MediaPage";
import type { YouTubeEpisode } from "./YouTubePage";
import { EmptyState, PageHeader, SectionCard, StatGrid, StatusBadge } from "./WorkspaceChrome";

const STAGES: Array<{ id: string; label: string }> = [
  { id: "idea", label: "Idea" },
  { id: "research", label: "Research" },
  { id: "script", label: "Script" },
  { id: "storyboard", label: "Outline" },
  { id: "edit", label: "In Aether Studio" },
  { id: "approval_gate", label: "Review" },
  { id: "ready_to_publish", label: "Ready" },
];

const CHANNELS = ["YouTube", "X / Social", "Instagram", "TikTok", "Newsletter", "Multi-Platform"] as const;

export function CreatorPage({
  baseUrl,
  episodes,
  mediaArchive,
  onEpisodesChange,
}: {
  baseUrl: string;
  episodes: YouTubeEpisode[];
  mediaArchive: MediaArchiveItem[];
  onEpisodesChange: (next: YouTubeEpisode[]) => void;
}) {
  const [subTab, setSubTab] = useState<"pipeline" | "outputs">("pipeline");
  const [title, setTitle] = useState("");
  const [channel, setChannel] = useState<string>("YouTube");
  const [topic, setTopic] = useState("");
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");

  const reloadEpisodes = async () => {
    const r = await fetch(`${baseUrl}/v1/youtube/episodes`);
    if (r.ok) {
      const d = await r.json();
      onEpisodesChange(d.episodes ?? []);
    }
  };

  const createProject = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!title.trim() || busy) return;
    setBusy(true);
    setNotice("");
    try {
      const r = await fetch(`${baseUrl}/v1/youtube/episodes`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          title: title.trim(),
          topic: `[${channel}] ${topic.trim()}`.trim(),
          target_duration_s: 480,
        }),
      });
      if (r.ok) {
        setTitle("");
        setTopic("");
        setNotice(`Created "${title.trim()}" in Idea stage.`);
        await reloadEpisodes();
      }
    } finally {
      setBusy(false);
    }
  };

  const advanceStage = async (ep: YouTubeEpisode, targetStage: string, approve = false) => {
    setNotice("");
    const r = await fetch(`${baseUrl}/v1/youtube/episodes/${encodeURIComponent(ep.episode_id)}/advance`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        stage: targetStage,
        ...(approve ? { owner_approved: true, approval_note: "Approved in Creator Pipeline" } : {}),
      }),
    });
    if (r.ok) {
      await reloadEpisodes();
      setNotice(
        approve
          ? `Approved "${ep.title}" — ready to publish.`
          : `Moved "${ep.title}" to ${STAGES.find((s) => s.id === targetStage)?.label ?? targetStage}.`,
      );
    } else {
      const d = await r.json().catch(() => ({}));
      setNotice(d.reason || "Could not advance stage (owner approval required before Ready).");
    }
  };

  const exportOtio = async (ep: YouTubeEpisode) => {
    const r = await fetch(`${baseUrl}/v1/youtube/episodes/${encodeURIComponent(ep.episode_id)}/otio?fps=24`);
    if (!r.ok) return;
    const d = await r.json();
    if (d.otio) {
      const blob = new Blob([JSON.stringify(d.otio, null, 2)], { type: "application/json" });
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `${ep.episode_id}.otio`;
      a.click();
      URL.revokeObjectURL(url);
      setNotice(`Exported ${ep.episode_id}.otio — ready to open in Aether Studio or DaVinci Resolve.`);
    }
  };

  const linkToWorkGoal = async (ep: YouTubeEpisode) => {
    const r = await fetch(`${baseUrl}/v1/memory/goals`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        domain: "youtube",
        title: `Publish: ${ep.title}`,
        priority: 1,
      }),
    });
    if (r.ok) {
      setNotice(`Linked "${ep.title}" as an active goal in your Work tab.`);
    }
  };

  const inProgressCount = episodes.filter((e) => e.stage !== "ready_to_publish").length;
  const approvedCount = episodes.filter((e) => e.owner_approved).length;

  return (
    <div className="jg-content jg-workspace-page">
      <PageHeader
        eyebrow="Creator Pipeline · Aether Studio Handoff"
        icon={<Clapperboard size={14} />}
        title="Creator"
        subtitle="Track content projects from idea and script to external editing in Aether Studio or DaVinci Resolve, with fail-closed publish approval."
        actions={
          <StatusBadge tone="warn">
            <ShieldCheck size={12} aria-hidden="true" /> Owner Approval Required to Publish
          </StatusBadge>
        }
      />

      <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
        <button
          type="button"
          className={subTab === "pipeline" ? "jg-btn jg-btn-primary" : "jg-btn-ghost"}
          onClick={() => setSubTab("pipeline")}
        >
          <Clapperboard size={14} aria-hidden="true" />
          <span>Projects ({episodes.length})</span>
        </button>
        <button
          type="button"
          className={subTab === "outputs" ? "jg-btn jg-btn-primary" : "jg-btn-ghost"}
          onClick={() => setSubTab("outputs")}
        >
          <Film size={14} aria-hidden="true" />
          <span>Outputs &amp; Assets ({mediaArchive.length})</span>
        </button>
      </div>

      <StatGrid
        items={[
          { label: "Active Projects", value: inProgressCount, tone: inProgressCount > 0 ? "accent" : "default" },
          { label: "Approved & Ready", value: approvedCount, tone: approvedCount > 0 ? "ok" : "default" },
          { label: "Archived Assets", value: mediaArchive.length },
        ]}
      />

      <SectionCard
        title="How Jaeger AI + Aether Studio Work Together"
        subtitle="Jaeger AI owns ideation, research, scripts, Work-goal tracking, metadata, and publish sign-off. Heavy video timeline cutting, color, and 3D authoring hand off cleanly via .otio and project assets to Aether Studio or your preferred NLE."
      >
        <div style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "center", fontSize: 12.5 }}>
          <StatusBadge tone="accent">1. Idea &amp; Research (Jaeger)</StatusBadge>
          <ArrowRight size={13} aria-hidden="true" />
          <StatusBadge tone="accent">2. Script &amp; Outline (Jaeger)</StatusBadge>
          <ArrowRight size={13} aria-hidden="true" />
          <StatusBadge tone="default">3. Edit in Aether Studio / NLE (.otio)</StatusBadge>
          <ArrowRight size={13} aria-hidden="true" />
          <StatusBadge tone="ok">4. Owner Approval &amp; Publish</StatusBadge>
        </div>
      </SectionCard>

      {notice && (
        <div className="jg-card jg-glass-card" style={{ padding: "10px 14px" }}>
          <span className="jg-muted">{notice}</span>
        </div>
      )}

      {subTab === "outputs" ? (
        <SectionCard
          title="Outputs & Captured Assets"
          subtitle="Camera feeds, screen captures, renders, and drafts indexed via /v1/media/archive ready to hand off to Aether Studio."
        >
          {mediaArchive.length === 0 ? (
            <EmptyState
              icon={<FolderOpen size={22} />}
              title="No archived outputs yet"
              description="Screen recordings, captures, scripts, and exported assets indexed by Jaeger will appear here ready for handoff."
            />
          ) : (
            <div className="jg-list-stack">
              {mediaArchive.map((item) => (
                <div key={item.asset_id} className="jg-list-row">
                  <div className="jg-list-row-copy">
                    <strong>
                      [{item.kind}] {item.scene_description || item.source_path}
                    </strong>
                    {item.source_path && item.scene_description && (
                      <span className="jg-muted">{item.source_path}</span>
                    )}
                  </div>
                  <StatusBadge tone={item.is_reconstructed ? "warn" : "ok"}>
                    {item.is_reconstructed ? "Generated" : "Captured"}
                  </StatusBadge>
                </div>
              ))}
            </div>
          )}
        </SectionCard>
      ) : (
        <SectionCard
          title="Content Pipeline"
          subtitle="Add a video, post, or series concept. Link directly to your Work tab goals and export .otio timelines when handing off to edit."
        >
          <form className="jg-inline-form" onSubmit={(e) => void createProject(e)} style={{ flexWrap: "wrap" }}>
            <input
              className="jg-input"
              value={title}
              placeholder="New project title (e.g. Ep 04: Local AI Home Hub Build)..."
              onChange={(e) => setTitle(e.target.value)}
            />
            <select
              className="jg-input"
              style={{ maxWidth: 165 }}
              value={channel}
              onChange={(e) => setChannel(e.target.value)}
              aria-label="Target channel"
            >
              {CHANNELS.map((c) => (
                <option key={c} value={c}>
                  {c}
                </option>
              ))}
            </select>
            <input
              className="jg-input"
              value={topic}
              placeholder="Optional brief / hook..."
              onChange={(e) => setTopic(e.target.value)}
            />
            <button type="submit" className="jg-btn jg-btn-primary" disabled={busy || !title.trim()}>
              <Plus size={14} aria-hidden="true" />
              <span>Add Project</span>
            </button>
          </form>

          {episodes.length === 0 ? (
            <EmptyState
              icon={<Clapperboard size={22} />}
              title="No content projects yet"
              description="Add a project above — or click 'To Creator Idea' on any item in your Feed tab to start tracking a production."
            />
          ) : (
            <div className="jg-list-stack">
              {episodes.map((ep) => {
                const stageLabel = STAGES.find((s) => s.id === ep.stage)?.label ?? ep.stage;
                return (
                  <div key={ep.episode_id} className="jg-list-row" style={{ alignItems: "flex-start", gap: 12 }}>
                    <div className="jg-list-row-copy" style={{ flex: 1 }}>
                      <div style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap" }}>
                        <strong>{ep.title}</strong>
                        <StatusBadge tone={ep.owner_approved ? "ok" : "accent"}>{stageLabel}</StatusBadge>
                      </div>
                      <span className="jg-muted">
                        Lead: {ep.assigned_role || "producer"} · Clips: {ep.timeline_clips?.length ?? 0}
                      </span>
                      <div style={{ display: "flex", gap: 6, flexWrap: "wrap", marginTop: 8, alignItems: "center" }}>
                        <select
                          className="jg-input"
                          style={{ width: "auto", padding: "4px 8px", fontSize: 12 }}
                          value={ep.stage}
                          aria-label={`Stage for ${ep.title}`}
                          onChange={(e) => {
                            const next = e.target.value;
                            void advanceStage(ep, next, next === "ready_to_publish");
                          }}
                        >
                          {STAGES.map((s) => (
                            <option key={s.id} value={s.id}>
                              {s.label}
                            </option>
                          ))}
                        </select>
                        <button
                          type="button"
                          className="jg-btn-ghost"
                          onClick={() => void linkToWorkGoal(ep)}
                        >
                          <Target size={13} aria-hidden="true" />
                          <span>Track in Work</span>
                        </button>
                        <button
                          type="button"
                          className="jg-btn-ghost"
                          onClick={() => void exportOtio(ep)}
                        >
                          <Download size={13} aria-hidden="true" />
                          <span>Handoff .otio</span>
                        </button>
                        {!ep.owner_approved ? (
                          <button
                            type="button"
                            className="jg-btn"
                            onClick={() => void advanceStage(ep, "ready_to_publish", true)}
                          >
                            Approve to Publish
                          </button>
                        ) : (
                          <StatusBadge tone="ok">
                            <CheckCircle2 size={12} aria-hidden="true" /> Approved
                          </StatusBadge>
                        )}
                      </div>
                    </div>
                  </div>
                );
              })}
            </div>
          )}
        </SectionCard>
      )}
    </div>
  );
}
