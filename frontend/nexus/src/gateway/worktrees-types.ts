export type WorktreeLeaseState = 'active' | 'idle' | 'snapshotted' | 'released';
export type WorktreeMergeStrategy = 'cherry-pick' | 'apply-patch' | 'rebase';

export interface WorktreeLease {
  lease_id: string;
  repo: string;
  path: string;
  branch: string;
  base_sha: string;
  owner_run: string;
  created_at: number;
  heartbeat_at: number;
  state: WorktreeLeaseState | string;
  snapshot_ref: string | null;
  metadata: Record<string, unknown>;
}

export interface WorktreeCounts {
  active: number;
  idle: number;
  snapshotted: number;
  released: number;
  [state: string]: number;
}

export interface WorktreeListQuery {
  state?: WorktreeLeaseState;
  repo?: string;
  limit?: number;
}

export interface WorktreeListResult {
  base_dir: string;
  db_path: string;
  total: number;
  counts: WorktreeCounts;
  leases: WorktreeLease[];
}

export interface WorktreeDetailQuery {
  include_diff?: boolean;
  max_chars?: number;
}

export interface WorktreeDetailResult {
  lease: WorktreeLease;
  diff?: string;
}

export interface WorktreeSnapshotResult {
  lease_id: string;
  snapshot_ref: string;
  lease: WorktreeLease | null;
}

export interface WorktreeRestoreResult {
  lease: WorktreeLease;
}

export interface WorktreeMergeInput {
  strategy?: WorktreeMergeStrategy;
  target_ref?: string;
}

export interface WorktreeMergeResult {
  ok: boolean;
  strategy: WorktreeMergeStrategy | string;
  applied_commits: string[];
  conflicts: string[];
  patch_preview: string;
  error: string;
}

export interface WorktreeMergeResponse {
  ok: boolean;
  result: WorktreeMergeResult;
  lease: WorktreeLease | null;
}

export interface WorktreeReleaseInput {
  discard?: boolean;
  delete_branch?: boolean;
}

export interface WorktreeReleaseOutcome {
  lease_id: string;
  removed: boolean;
  preserved: boolean;
  snapshot_ref: string | null;
  branch: string;
  branch_deleted: boolean;
  reason: string;
}

export interface WorktreeReleaseResponse {
  outcome: WorktreeReleaseOutcome;
  lease: WorktreeLease | null;
}

export interface WorktreeGcInput {
  idle_days?: number;
  keep_max?: number;
}

export interface WorktreeGcResult {
  removed_ids: string[];
  removed_count: number;
}

export interface SubagentResumeAssignment {
  assignment_id: string;
  root_id: string;
  parent_id: string;
  depth: number;
  origin: string;
  requester: string;
  assignee: string;
  title: string;
  brief: string;
  mode: string;
  status: string;
  outcome: string;
  outcome_detail: string;
  result: string;
  executions: number;
  continuations: number;
  restarts: number;
  last_error_text: string;
  agent_id: string;
  created_at: number;
  updated_at: number;
  started_at: number | null;
  finished_at: number | null;
}

export interface SubagentContinuationEntry {
  at: number | null;
  requester: string;
  from_status: string;
  instruction: string;
}

export interface SubagentResumeSpec {
  output_schema: Record<string, unknown> | null;
  max_schema_retries: number;
  schema_retries: number;
  keeps_worktree: boolean;
  worktree_path: string;
  worktree_lease_id: string;
  auto_resume_enabled: boolean;
  max_auto_resumes: number;
  checkpoint_step: number;
  checkpoint_summary: string;
  checkpoint_artifacts: string[];
  checkpoint_updated_at: number | null;
  last_stop_reason: string;
  last_validation_errors: string[];
  parsed_output: unknown;
  continuation_history: SubagentContinuationEntry[];
}

export interface SubagentResumeItem {
  assignment: SubagentResumeAssignment;
  resume_spec: SubagentResumeSpec;
  continuable: boolean;
}

export interface SubagentResumeCounts {
  by_status: Record<string, number>;
  resumable: number;
  with_schema: number;
  with_worktree: number;
  auto_resume_enabled: number;
}

export interface SubagentResumeListQuery {
  status?: string;
  resumable_only?: boolean;
  with_schema?: boolean;
  with_worktree?: boolean;
  limit?: number;
}

export interface SubagentResumeListResult {
  total: number;
  counts: SubagentResumeCounts;
  items: SubagentResumeItem[];
}

export interface SubagentResumeDetailQuery {
  include_brief?: boolean;
  include_events?: boolean;
}

export interface SubagentResumeEvent {
  id?: number;
  event_type: string;
  detail: string;
  created_at: number | null;
}

export interface SubagentResumeDetailResult {
  assignment: SubagentResumeAssignment;
  resume_spec: SubagentResumeSpec;
  continuable: boolean;
  brief?: string;
  events?: SubagentResumeEvent[];
}

export interface SubagentResumeSpecInput {
  output_schema?: Record<string, unknown> | null;
  max_schema_retries?: number;
  keeps_worktree?: boolean;
  worktree_path?: string;
  worktree_lease_id?: string;
  auto_resume_enabled?: boolean;
  max_auto_resumes?: number;
}

export interface SubagentResumeSpecResult {
  assignment_id: string;
  resume_spec: SubagentResumeSpec;
}

export interface SubagentCheckpointInput {
  step: number;
  summary?: string;
  artifacts?: string[];
  evidence?: Record<string, unknown>;
}

export interface SubagentResumeStopInput {
  reason?: string;
  keeps_worktree?: boolean;
  pause?: boolean;
}

export interface SubagentResumeStopResult {
  assignment_id: string;
  status: string;
  keeps_worktree: boolean;
  worktree_path: string;
  worktree_lease_id: string;
}

export interface SubagentContinueInput {
  instruction?: string;
  reset_schema_retries?: boolean;
  requester?: string;
  dispatch?: boolean;
}

export interface SubagentContinueResult {
  ok: boolean;
  assignment_id: string;
  status: string;
  continuations?: number;
  keeps_worktree?: boolean;
  worktree_path?: string;
  worktree_lease_id?: string;
  brief?: string;
  dispatched?: boolean;
  dispatch_error?: string;
  error?: string;
}

export interface SubagentValidateInput {
  result_text: string;
  verdict?: string;
  evidence?: Record<string, unknown>;
}

export interface SubagentValidateResult {
  ok: boolean;
  status: string;
  valid: boolean;
  retrying: boolean;
  attempt?: number;
  max_retries?: number;
  retry_message?: string;
  parsed_output?: unknown;
  raw_json?: string;
  errors: string[];
}

export interface SubagentAutoResumeDispatchError {
  assignment_id: string;
  error: string;
}

export interface SubagentAutoResumeResult {
  reconciled: Record<string, unknown>;
  resumed: string[];
  deferred_manual: string[];
  skipped_outward: string[];
  dispatch_errors: SubagentAutoResumeDispatchError[];
}
