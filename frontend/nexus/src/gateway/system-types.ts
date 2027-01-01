// ---- P1-4 / M7: Atomic SQLite backups, verification, prune & safe restore ----

export interface SystemBackupDiscoveredDb {
  rel_path: string;
  size_bytes: number;
}

export interface SystemBackupDbEntry {
  rel_path: string;
  size_bytes: number;
  sha256: string;
  integrity_ok: boolean;
  integrity_detail: string;
  journal_mode: string;
  table_count: number;
}

export interface SystemBackupManifest {
  schema_version: number;
  backup_id: string;
  created_at: string;
  label: string;
  source_dir: string;
  total_bytes: number;
  verified: boolean;
  databases: SystemBackupDbEntry[];
}

export interface SystemBackupListQuery {
  limit?: number;
}

export interface SystemBackupListResult {
  state_dir: string;
  backup_root: string;
  discovered_databases: SystemBackupDiscoveredDb[];
  total: number;
  total_bytes: number;
  backups: SystemBackupManifest[];
}

export interface SystemBackupDetailResult {
  backup: SystemBackupManifest;
}

export interface SystemBackupCreateInput {
  label?: string;
  verify?: boolean;
  include_paths?: string[];
}

export interface SystemBackupVerifyReport {
  backup_id: string;
  backup_dir: string;
  ok: boolean;
  checked_count: number;
  errors: string[];
  entries: SystemBackupDbEntry[];
}

export interface SystemBackupVerifyResult {
  valid: boolean;
  verification: SystemBackupVerifyReport;
}

export interface SystemBackupRestoreInput {
  confirm: boolean;
  create_safety_backup?: boolean;
  verify_first?: boolean;
}

export interface SystemBackupRestoreReport {
  backup_id: string;
  target_dir: string;
  restored_paths: string[];
  safety_backup_id: string | null;
  verified: boolean;
}

export interface SystemBackupRestoreResult {
  restore: SystemBackupRestoreReport;
}

export interface SystemBackupPruneInput {
  keep_last?: number;
  keep_labels?: string[];
}

export interface SystemBackupPruneReport {
  kept_ids: string[];
  removed_ids: string[];
  freed_bytes: number;
}

export interface SystemBackupPruneResult {
  prune: SystemBackupPruneReport;
}

export interface OnboardingStatus {
  completed: boolean;
  completed_at: number | null;
  identity: Record<string, unknown>;
  identity_customized: boolean;
  model_routing: {
    primary?: string;
    background?: string;
    vision?: string;
    fallback?: string;
    [key: string]: unknown;
  };
  starter_skills_count: number;
  channels_configured: string[];
  active_goals_count: number;
  droid_available: boolean;
  living_avatar_configured: boolean;
  autonomy_enabled: boolean;
  next_steps: string[];
}

export interface OnboardingCompleteInput {
  owner_name?: string;
  ai_name?: string;
  personality?: string;
  mission?: string;
  custom_instructions?: string;
  voice_id?: string;
  primary_model?: string;
  background_model?: string;
  vision_model?: string;
  fallback_model?: string;
  first_goal?: string;
  first_goal_domain?: string;
  first_goal_priority?: number;
  autonomy_enabled?: boolean;
}

export interface AgentIdentityProfile {
  ai_name: string;
  owner_name: string;
  mission: string;
  personality: string;
  custom_instructions: string;
  start_mode?: string;
  updated_at?: number;
}

export interface AgentIdentityPatch {
  ai_name?: string;
  owner_name?: string;
  mission?: string;
  personality?: string;
  custom_instructions?: string;
}

export interface AgentIdentityResponse {
  identity: AgentIdentityProfile;
  compiled_prompt: string;
}

/** P2-6: unified memory record store kind. */
export type MemoryRecordKind = 'fact' | 'learning' | 'user' | 'wiki';

/** P2-6: memory record visibility scope. */
export type MemoryRecordScope = 'global' | 'project';

/** P2-6: per-project memory isolation mode. */
export type ProjectMemoryScopeMode = 'default' | 'project_only' | 'off';

/** P2-6: unified memory record returned by /v1/memory/records*. */
export interface MemoryRecord {
  id: string;
  kind: MemoryRecordKind;
  key: string;
  text: string;
  scope: MemoryRecordScope;
  project_id: string | null;
  source_session_id: string | null;
  source_turn_id: string | null;
  created_at: number;
  updated_at: number;
  reason: string | null;
  category: string | null;
  tags: string[];
}

export interface MemoryRecordListQuery {
  scope?: MemoryRecordScope | '';
  project_id?: string;
  kind?: MemoryRecordKind | '';
  q?: string;
  limit?: number;
  respect_project_mode?: boolean;
}

export interface MemoryRecordListResult {
  records: MemoryRecord[];
  count: number;
}

export interface MemoryExplanation {
  record: MemoryRecord;
  reason: string;
  source_session_id: string | null;
  source_turn_id: string | null;
  source_excerpt: string | null;
  origin_store: string;
  recall_count: number;
  parent_ids: string[];
}

export interface MemoryRecordUpdateInput {
  text?: string;
  scope?: MemoryRecordScope;
  project_id?: string | null;
  reason?: string;
  session_id?: string;
  turn_id?: string;
}

export interface MemoryForgetOptions {
  cascade?: boolean;
  session_id?: string;
  turn_id?: string;
}

export interface MemoryForgetResult {
  removed: string[];
  count: number;
  cascade: boolean;
}

export interface MemoryCitationInput {
  records: string[];
  turn_id?: string;
  session_id?: string;
}

export interface MemoryCitationResult {
  records: string[];
  turn_id: string | null;
  session_id: string | null;
}

export interface ProjectMemoryScope {
  project_id: string;
  mode: ProjectMemoryScopeMode;
  updated_at: number | null;
}

export interface WorkPlanStepProposal {
  key: string;
  title: string;
  forBot?: string;
  brief?: string;
}

export interface WorkPlanProposal {
  id: string;
  title: string;
  reason?: string;
  state: 'suggested' | 'running' | 'done' | 'failed' | 'dismissed' | 'cancelled' | string;
  sessionId?: string;
  items: WorkPlanStepProposal[];
  itemIds?: string[];
  createdAt?: number;
}

export interface SlashSkillEntry {
  name: string;
  description?: string;
  source?: string;
}
