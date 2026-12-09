import type { StudioClip } from "@jaeger/ui-kit";
import type { LibraryCharacter } from "./characters";

export interface GatewayRuntimeSnapshot {
  model?: string;
  profile?: string;
  autonomy_mode?: "ask_on_write" | "workspace_sandbox" | "full_access";
  elevated?: boolean;
  sandbox?: string;
  tools_count?: number;
  uptime_s?: number;
  all_green?: boolean;
  workspace?: string;
  state_dir?: string;
}

export type ApprovalModeId = "ask_on_write" | "workspace_sandbox" | "full_access";

export const APPROVAL_MODES: ReadonlyArray<{
  id: ApprovalModeId;
  label: string;
  description: string;
  icon: string;
}> = [
  {
    id: "ask_on_write",
    label: "Ask for approval",
    description: "Always ask to edit files, run commands, and use the internet",
    icon: "✋",
  },
  {
    id: "workspace_sandbox",
    label: "Approve for me",
    description: "Only ask for actions detected as potentially unsafe",
    icon: "🛡️",
  },
  {
    id: "full_access",
    label: "Full access",
    description: "Unrestricted access to the internet and any file on your computer",
    icon: "⚠️",
  },
];

export interface ResourceSnapshot {
  host_total_gb?: number;
  host_available_gb?: number;
  memory_cap_gb?: number;
  active_owner_runs?: number;
  idle_life_enabled?: boolean;
  idle_life_allowed_now?: boolean;
  idle_life_status?: string;
  estop_active?: boolean;
  preemption_count?: number;
  active_heavy_model?: { model_id: string; tier: string; estimated_gb: number } | null;
}

export interface CognitionSnapshot {
  mode?: string;
  emotion?: string;
  focus?: string;
  tick_count?: number;
  uptime_s?: number;
  last_action?: string;
}

export interface DroidDevices {
  gimbal_camera?: { name: string } | null;
  cameras?: Array<{ name: string }>;
  microphones?: Array<{ name: string }>;
  speakers?: Array<{ name: string }>;
}

export interface DroidPose {
  pan_deg?: number;
  tilt_deg?: number;
  zoom?: number;
  tracking?: boolean;
}

export interface SkillRow {
  name: string;
  path: string;
  security_verdict?: string;
}

export interface McpServerRow {
  name: string;
  transport: string;
  connected: boolean;
  tools_count: number;
  error?: string;
}

export interface WorkflowRow {
  run_id: string;
  name: string;
  status: string;
  total_steps: number;
  next_ready: string[];
  steps?: Array<{ id: string; name: string; record?: { status: string } }>;
}

export interface EpisodeRow {
  episode_id: string;
  title: string;
  stage: string;
  assigned_role: string;
  owner_approved: boolean;
  timeline_clips: StudioClip[];
}

export interface LearningRow {
  entry_id: string;
  scope: string;
  subject: string;
  content: string;
  importance: number;
  recall_count: number;
}

export interface GoalRow {
  goal_id: string;
  domain: string;
  title: string;
  status: string;
  priority: number;
  checkpoint?: Record<string, unknown>;
}

export interface FactRow {
  subject: string;
  key: string;
  value: string;
}

export interface MediaArchiveRow {
  asset_id: string;
  kind: string;
  scene_description: string;
  source_path: string;
  is_reconstructed: boolean;
}

export interface IdentitySnapshot {
  ai_name?: string;
  owner_name?: string;
  mission?: string;
  active_character_id?: string | null;
  characters?: Record<string, LibraryCharacter>;
}
