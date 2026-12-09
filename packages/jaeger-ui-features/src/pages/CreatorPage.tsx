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

async function creatorRequest<T>(url: string, fallback: string, body?: object): Promise<T> {
  const response = await fetch(url, body && {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  const data = await response.json().catch(() => null);
  if (!response.ok || data?.ok !== true) {
    throw new Error(data?.error || data?.reason || fallback);
  }
  return data as T;
}

export function CreatorPage({
  baseUrl,
  episodes,
  mediaArchive,
  onEpisodeSaved,
}: {
  baseUrl: string;
  episodes: YouTubeEpisode[];
  mediaArchive: MediaArchiveItem[];
  onEpisodeSaved: (episode: YouTubeEpisode) => void;
}) {
  const [subTab, setSubTab] = useState<"pipeline" | "outputs">("pipeline");
  const [title, setTitle] = useState("");
  const [channel, setChannel] = useState<string>("YouTube");
  const [topic, setTopic] = useState("");
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");
  const [error, setError] = useState("");

  async function act(action: () => Promise<void>) {
    if (busy) return;
    setBusy(true);
    setNotice("");
    setError("");
    try {
      await action();
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "Creator request failed. Try again.");
    } finally {
      setBusy(false);
    }
  }

  const createProject = (e: React.FormEvent) => {
    e.preventDefault();
    const projectTitle = title.trim();
    if (!projectTitle) return;
    void act(async () => {
      const { episode } = await creatorRequest<{ episode?: YouTubeEpisode }>(
        `${baseUrl}/v1/youtube/episodes`, "Gateway did not confirm the new project.",
        { title: projectTitle, topic: `[${channel}] ${topic.trim()}`.trim(), target_duration_s: 480 },
      );
      if (!episode?.episode_id || episode.title !== projectTitle || episode.stage !== "idea") {
        throw new Error("Gateway did not confirm the new project.");
      }
      onEpisodeSaved(episode);
      setTitle(current => current === title ? "" : current);
      setTopic(current => current === topic ? "" : current);
      setNotice(`Created "${projectTitle}" in Idea stage.`);
    });
  };

  const advanceStage = (ep: YouTubeEpisode, targetStage: string, approve = false) => act(async () => {
    const { episode } = await creatorRequest<{ episode?: YouTubeEpisode }>(
      `${baseUrl}/v1/youtube/episodes/${encodeURIComponent(ep.episode_id)}/advance`,
      "Gateway did not confirm the project stage.",
      {
        stage: targetStage,
        ...(approve ? { owner_approved: true, approval_note: "Approved in Creator Pipeline" } : {}),
      },
    );
    if (episode?.episode_id !== ep.episode_id || episode.stage !== targetStage || (approve && episode.owner_approved !== true)) {
      throw new Error("Gateway did not confirm the project stage.");
    }
    onEpisodeSaved(episode);
    setNotice(approve
      ? `Approved "${ep.title}" — ready to publish.`
      : `Moved "${ep.title}" to ${STAGES.find(s => s.id === targetStage)?.label ?? targetStage}.`);
  });

  const exportOtio = (ep: YouTubeEpisode) => act(async () => {
    const failure = "Gateway did not return a handoff timeline.";
    const { otio } = await creatorRequest<{ otio?: object }>(
      `${baseUrl}/v1/youtube/episodes/${encodeURIComponent(ep.episode_id)}/otio?fps=24`, failure,
    );
    if (!otio || typeof otio !== "object") throw new Error(failure);
    const blob = new Blob([JSON.stringify(otio, null, 2)], { type: "application/json" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `${ep.episode_id}.otio`;
    a.click();
    URL.revokeObjectURL(url);
    setNotice(`Exported ${ep.episode_id}.otio — ready to open in Aether Studio or DaVinci Resolve.`);
  });

  const linkToWorkGoal = (ep: YouTubeEpisode) => act(async () => {
    const goalTitle = `Publish: ${ep.title}`;
    const failure = "Gateway did not confirm the Work goal.";
    const { goal } = await creatorRequest<{ goal?: { goal_id: string; title: string } }>(
      `${baseUrl}/v1/memory/goals`, failure, { domain: "youtube", title: goalTitle, priority: 1 },
    );
    if (!goal?.goal_id || goal.title !== goalTitle) throw new Error(failure);
    setNotice(`Linked "${ep.title}" as an active goal in your Work tab.`);
  });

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

      {(notice || error) && (
        <div className="jg-card jg-glass-card" role={error ? "alert" : "status"} style={{ padding: "10px 14px" }}>
          <span className="jg-muted">{error || notice}</span>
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
          <form className="jg-inline-form" onSubmit={createProject} style={{ flexWrap: "wrap" }}>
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
                          disabled={busy}
                          aria-label={`Stage for ${ep.title}`}
                          onChange={(e) => {
                            const next = e.target.value;
                            void advanceStage(ep, next);
                          }}
                        >
                          {STAGES.map((s) => (
                            <option key={s.id} value={s.id} disabled={s.id === "ready_to_publish" && !ep.owner_approved}>
                              {s.label}
                            </option>
                          ))}
                        </select>
                        <button
                          type="button"
                          className="jg-btn-ghost"
                          disabled={busy}
                          onClick={() => void linkToWorkGoal(ep)}
                        >
                          <Target size={13} aria-hidden="true" />
                          <span>Track in Work</span>
                        </button>
                        <button
                          type="button"
                          className="jg-btn-ghost"
                          disabled={busy}
                          onClick={() => void exportOtio(ep)}
                        >
                          <Download size={13} aria-hidden="true" />
                          <span>Handoff .otio</span>
                        </button>
                        {!ep.owner_approved ? (
                          <button
                            type="button"
                            className="jg-btn"
                            disabled={busy}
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
