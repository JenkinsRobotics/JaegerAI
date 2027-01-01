import type {
  TaskBoardItem,
} from './tasks-types.ts';

export type PermissionTier =
  | 'read_only'
  | 'local_safe'
  | 'workspace_write'
  | 'external_write'
  | 'actuation'
  | 'privileged';

export type GateDecisionKind = 'auto_execute' | 'require_approval' | 'simulate_only';

export type ObjectiveMode = 'plan' | 'agent' | 'chat' | 'build';

export type ObjectiveRollupStatus =
  | 'empty'
  | 'running'
  | 'waiting_approval'
  | 'completed'
  | 'failed'
  | 'cancelled';

export interface ObjectiveStepInput {
  key?: string;
  title: string;
  brief?: string;
  needs?: string[];
  tier?: PermissionTier;
  for_bot?: string;
  priority?: number;
  is_hardware?: boolean;
  action?: string;
}

export interface ObjectiveStepRecord {
  key: string;
  title: string;
  brief: string;
  needs: string[];
  tier: PermissionTier;
  for_bot: string;
  priority: number;
  is_hardware: boolean;
  action: string;
}

export interface ObjectiveGateDecision {
  step_key: string;
  tier: PermissionTier;
  decision: GateDecisionKind;
  simulation_only: boolean;
  reason: string;
}

export interface ObjectiveDryRunReport {
  summary: string;
  risk_level: string;
  reversible: boolean;
  steps_count: number;
  raw: Record<string, unknown>;
}

export interface ObjectivePlanRecord {
  objective_id: string;
  title: string;
  objective: string;
  cleared_tiers: PermissionTier[];
  created_at: number;
  steps: ObjectiveStepRecord[];
  decisions: ObjectiveGateDecision[];
  dry_run: ObjectiveDryRunReport;
}

export interface ObjectivePlanInput {
  objective: string;
  title?: string;
  objective_id?: string;
  mode?: ObjectiveMode;
  cleared_tiers?: PermissionTier[];
  steps?: ObjectiveStepInput[];
}

export interface ObjectiveRollupCounts {
  total: number;
  done: number;
  simulated: number;
  working: number;
  ready: number;
  waiting: number;
  needs_approval: number;
  for_review: number;
  failed: number;
  cancelled: number;
}

export interface ObjectiveRollupJob {
  item_id: string;
  step_key: string;
  title: string;
  state: string;
  ledger_status: string;
  permission_tier: PermissionTier;
  gate_decision: GateDecisionKind;
  simulation_only: boolean;
  needs: string[];
  question: string;
  result: string;
}

export interface ObjectiveRollup {
  objective_id: string;
  title: string;
  status: ObjectiveRollupStatus;
  all_settled: boolean;
  updated_at: number;
  counts: ObjectiveRollupCounts;
  summary: string;
  jobs: ObjectiveRollupJob[];
}

export interface ObjectivePlanResult {
  mode: string;
  enqueued: boolean;
  objective_id: string;
  plan: ObjectivePlanRecord;
  items: TaskBoardItem[];
  rollup: ObjectiveRollup | null;
}

export interface ObjectiveAdvanceResult {
  mutated_count: number;
  rollup: ObjectiveRollup;
}

// ── P1-2 / M4: Gateway reliability (idle restart, runtime lock, delivery ledger) ──

export type IdleRestartState = 'running' | 'draining' | 'drained' | 'timed_out' | string;

export type IdleRestartActiveMap = Record<string, string[]>;

export interface IdleRestartStatus {
  state: IdleRestartState;
  accepting_work: boolean;
  reason: string | null;
  active: IdleRestartActiveMap;
  active_counts: Record<string, number>;
  active_total: number;
}

export interface RuntimeLockOwner {
  pid: number;
  hostname: string;
  instance_id: string;
  state_dir: string;
  started_at: number;
}

export type DeliveryObligationStatus = 'pending' | 'in_flight' | 'delivered' | 'dead_letter';

export interface DeliveryLedgerStats {
  pending: number;
  in_flight: number;
  delivered: number;
  dead_letter: number;
  total: number;
}

export interface DeliveryObligationRecord {
  obligation_id: string;
  channel: string;
  target: string;
  direction: string;
  dedupe_key: string;
  payload: Record<string, unknown>;
  status: DeliveryObligationStatus | string;
  attempt_count: number;
  max_attempts: number;
  retry_not_before: number;
  last_error: string | null;
  claimed_by: string | null;
  created_at: number;
  updated_at: number;
  delivered_at: number | null;
}

export interface GatewayReliabilityStatus {
  idle_restart: IdleRestartStatus;
  delivery_ledger: DeliveryLedgerStats;
  runtime_lock: RuntimeLockOwner | null;
}

export interface RestartDrainInput {
  reason?: string;
  drain_timeout_seconds?: number;
}

export interface RestartDrainResult {
  ok: boolean;
  drained: boolean;
  timed_out: boolean;
  reason: string;
  elapsed_seconds: number;
  remaining: IdleRestartActiveMap;
  status: IdleRestartStatus;
}

export interface RestartCancelResult {
  cancelled: boolean;
  status: IdleRestartStatus;
}

export interface DeliveryLedgerQuery {
  status?: DeliveryObligationStatus;
  channel?: string;
  limit?: number;
}

export interface DeliveryLedgerListResult {
  stats: DeliveryLedgerStats;
  obligations: DeliveryObligationRecord[];
}

export interface DeliveryLedgerRecoverResult {
  recovered: number;
  stats: DeliveryLedgerStats;
}
