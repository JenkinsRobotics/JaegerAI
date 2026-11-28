import { Film } from "lucide-react";
import { EmptyState, PageHeader, SectionCard, StatGrid, StatusBadge } from "./WorkspaceChrome";

export interface MediaArchiveItem {
  asset_id: string;
  kind: string;
  scene_description?: string;
  source_path?: string;
  is_reconstructed?: boolean;
}

export function MediaPage({ items }: { items: MediaArchiveItem[] }) {
  const genuineCount = items.filter((i) => !i.is_reconstructed).length;
  const reconstructedCount = items.length - genuineCount;

  return (
    <div className="jg-content jg-workspace-page">
      <PageHeader
        eyebrow="Library & Captures"
        icon={<Film size={14} />}
        title="Timestamped Media Archive"
        subtitle="Capture → Archive → Edit index for camera feeds, screen recordings, CAD renders, and Minecraft clips."
        actions={<StatusBadge tone="accent">{items.length} clips</StatusBadge>}
      />

      <StatGrid
        items={[
          { label: "Total Clips", value: items.length },
          { label: "Genuine Captures", value: genuineCount, tone: genuineCount > 0 ? "ok" : "default" },
          { label: "Reconstructed", value: reconstructedCount },
        ]}
      />

      <SectionCard title="Archived Assets" subtitle="Indexed automatically via /v1/media/archive.">
        {items.length === 0 ? (
          <EmptyState
            icon={<Film size={22} />}
            title="No archived clips yet"
            description="Camera, screen, and Minecraft captures indexed via /v1/media/archive will appear here ready for Media Studio."
          />
        ) : (
          <div className="jg-list-stack">
            {items.map((item) => (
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
                  {item.is_reconstructed ? "Reconstructed" : "Genuine"}
                </StatusBadge>
              </div>
            ))}
          </div>
        )}
      </SectionCard>
    </div>
  );
}
