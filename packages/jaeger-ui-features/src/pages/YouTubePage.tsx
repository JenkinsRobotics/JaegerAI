import { useState, type Dispatch, type SetStateAction } from "react";
import { CheckCircle2, Clapperboard, Download, Plus } from "lucide-react";
import { EmptyState, PageHeader, SectionCard, StatGrid, StatusBadge } from "./WorkspaceChrome";

export interface YouTubeEpisode {
  episode_id: string;
  title: string;
  stage: string;
  assigned_role?: string;
  owner_approved?: boolean;
  timeline_clips?: Array<Record<string, any>>;
}

export function YouTubePage({
  baseUrl,
  episodes,
  onEpisodesChange,
}: {
  baseUrl: string;
  episodes: YouTubeEpisode[];
  onEpisodesChange: Dispatch<SetStateAction<YouTubeEpisode[]>>;
}) {
  const [newEpTitle, setNewEpTitle] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const reloadEpisodes = async () => {
    const r = await fetch(`${baseUrl}/v1/youtube/episodes`);
    if (r.ok) {
      const d = await r.json();
      onEpisodesChange(d.episodes ?? []);
    }
  };

  const approvedCount = episodes.filter((ep) => ep.owner_approved).length;
  const totalClips = episodes.reduce((sum, ep) => sum + (ep.timeline_clips?.length ?? 0), 0);

  return (
    <div className="jg-content jg-workspace-page">
      <PageHeader
        eyebrow="Jenkins Robotics Studio"
        icon={<Clapperboard size={14} />}
        title="YouTube Channel Episodes"
        subtitle="32 GB phased production pipeline with OpenTimelineIO (.otio) export and mandatory owner publish sign-off."
        actions={<StatusBadge tone="warn">Owner Approval Required to Publish</StatusBadge>}
      />

      <StatGrid
        items={[
          { label: "Episodes", value: episodes.length },
          { label: "Approved", value: approvedCount, tone: approvedCount > 0 ? "ok" : "default" },
          { label: "Timeline Clips", value: totalClips, tone: totalClips > 0 ? "accent" : "default" },
        ]}
      />

      <SectionCard
        title="Episode Pipeline"
        subtitle="Create a new episode concept, export editable DaVinci Resolve .otio timelines, and gate publishing."
      >
        <form
          className="jg-inline-form"
          onSubmit={async (e) => {
            e.preventDefault();
            const title = newEpTitle.trim();
            if (!title || busy) return;
            setBusy(true);
            setError("");
            try {
              const response = await fetch(`${baseUrl}/v1/youtube/episodes`, {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ title, target_duration_s: 480 }),
              });
              const data = await response.json().catch(() => null) as { ok?: boolean; error?: string; episode?: YouTubeEpisode } | null;
              if (!response.ok || data?.ok === false) throw new Error(data?.error || "Could not create the episode.");
              const episode = data?.episode;
              if (data?.ok !== true || typeof episode?.episode_id !== "string" || !episode.episode_id ||
                  episode.title !== title || typeof episode.stage !== "string") {
                throw new Error("Gateway did not confirm the submitted episode.");
              }
              onEpisodesChange(current => [episode, ...current.filter(item => item.episode_id !== episode.episode_id)]);
              setNewEpTitle(current => current === newEpTitle ? "" : current);
            } catch (failure) {
              setError(failure instanceof Error ? failure.message : "Could not create the episode.");
            } finally {
              setBusy(false);
            }
          }}
        >
          <input
            className="jg-input"
            value={newEpTitle}
            placeholder="New YouTube episode title (e.g. Ep 01: 24/7 Local Autonomous Droid)..."
            onChange={(e) => setNewEpTitle(e.target.value)}
          />
          <button type="submit" className="jg-btn jg-btn-primary" disabled={busy || !newEpTitle.trim()}>
            <Plus size={14} aria-hidden="true" />
            <span>+ Create Episode</span>
          </button>
        </form>
        {error && <p role="alert">{error}</p>}

        {episodes.length === 0 ? (
          <EmptyState
            icon={<Clapperboard size={22} />}
            title="No episodes drafted yet"
            description="Create your first episode above to start tracking research, scripting, Kokoro voiceover, and timeline assembly."
          />
        ) : (
          <div className="jg-list-stack">
            {episodes.map((ep) => (
              <div key={ep.episode_id} className="jg-list-row">
                <div className="jg-list-row-copy">
                  <strong>{ep.title}</strong>
                  <span className="jg-muted">
                    Stage: {ep.stage} · Lead: {ep.assigned_role || "producer"} · Clips: {ep.timeline_clips?.length ?? 0}
                  </span>
                </div>
                <div className="jg-list-row-actions">
                  <button
                    type="button"
                    className="jg-btn-ghost"
                    onClick={async () => {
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
                      }
                    }}
                  >
                    <Download size={13} aria-hidden="true" />
                    <span>Export .otio</span>
                  </button>
                  {!ep.owner_approved ? (
                    <button
                      type="button"
                      className="jg-btn"
                      onClick={async () => {
                        await fetch(`${baseUrl}/v1/youtube/episodes/${encodeURIComponent(ep.episode_id)}/advance`, {
                          method: "POST",
                          headers: { "Content-Type": "application/json" },
                          body: JSON.stringify({ stage: "ready_to_publish", owner_approved: true, approval_note: "Approved in Studio UI" }),
                        });
                        await reloadEpisodes();
                      }}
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
            ))}
          </div>
        )}
      </SectionCard>
    </div>
  );
}
