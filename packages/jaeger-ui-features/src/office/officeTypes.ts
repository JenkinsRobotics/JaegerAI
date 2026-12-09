import type { OfficePresence } from "./floor";
import type { Activity as SceneActivity } from "./useSceneDesks";

export type QueuePreview = {
  itemId: string;
  title: string;
  state: string;
  humanStatus: string;
};

export type RecentOutput = {
  title: string;
  summary: string;
  status: string;
  at: number;
  verification?: string;
  verifiedFiles?: string[];
};

export type RosterDesk = {
  id: string;
  botId: string;
  name: string;
  role: string;
  zone: "command" | "engineering" | "research" | "studio";
  state: "working" | "check_back" | "needs_you" | "up_next" | "idle" | "estop";
  statusLabel: string;
  currentTask: string;
  agentId: string;
  boardItemId: string;
  question: string;
  laterNote: string;
  steps: number;
  startedAt: number;
  model: string;
  upNext: QueuePreview[];
  recentOutputs: RecentOutput[];
};

export type ActivityItem = {
  id: string;
  timestamp: number;
  agentName: string;
  kind: string;
  summary: string;
};

export type OfficePayload = {
  officePresence?: OfficePresence;
  activePresetId?: string | null;
  agents?: SceneActivity[];
  rosterDesks?: RosterDesk[];
  activityFeed?: ActivityItem[];
  activeSubagents?: number;
  pendingApprovals?: number;
  estopActive?: boolean;
  autonomyEnabled?: boolean;
  minecraftConnected?: boolean;
  minecraftSummary?: string;
  droidAwake?: boolean;
  updatedAt?: number;
};

export type SysMonSnapshot = {
  current?: {
    cpu_pct?: number;
    gpu_utilization_pct?: number;
    ram_used_pct?: number;
    ram_used_gb?: number;
    ram_total_gb?: number;
    swap_used_gb?: number;
    pressure_level?: string;
  };
};

export const ROOM_NAMES: Record<string, string> = {
  jaeger: "Command HQ",
  chief: "Command HQ",
  coder: "Coding Lab",
  ops: "GPU & Fleet Ops",
  researcher: "Research Library",
  creator: "Media Studio",
};

export const DESTINATION_NAMES: Record<string, string> = {
  desk: "Workstation",
  library: "Library",
  lounge: "Break room",
  quiet: "Quiet room",
  meeting: "Meeting table",
  front: "Desk entrance",
  rest: "Break room",
  shelf: "Library",
};

export function relTime(ts?: number): string {
  if (!ts) return "—";
  const diff = Math.max(0, Math.round(Date.now() / 1000 - ts));
  if (diff < 60) return `${diff}s ago`;
  if (diff < 3600) return `${Math.floor(diff / 60)}m ago`;
  if (diff < 86400) return `${Math.floor(diff / 3600)}h ago`;
  return `${Math.floor(diff / 86400)}d ago`;
}
