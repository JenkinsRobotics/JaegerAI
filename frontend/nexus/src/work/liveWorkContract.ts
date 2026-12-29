export const LIVE_WORK_SCHEMA = 'jaeger.work.live.v1' as const;
export type WorkHealth = 'up' | 'degraded' | 'down' | 'off' | 'unknown';
export interface WorkModuleHealth { module: string; health: WorkHealth; status_health: string; maturity: string; open_defects: string[]; last_evidence_at: number | null }
export interface WorkHealthSummary { enabled: boolean; up: number; degraded: number; down: number; off: number; unknown: number; modules: WorkModuleHealth[]; open_defect_count: number }
export interface WorkToolCall { call_id: string; tool: string; file: string; summary: string; started_at: number; progress: string; fraction: number | null }
export interface WorkRun { run_id: string; kind: 'turn' | 'subagent'; agent: string; session_id: string; generation: number; status: 'running' | 'waiting_approval' | 'queued'; task: string; plan_id: string; step_id: string; current_tool: WorkToolCall | null; started_at: number; step_title?: string; tool_name?: string; file_path?: string }
export type WorkVerification = 'unverified' | 'verified' | 'failed' | 'pending';
export interface WorkStep { step_id: string; plan_id: string; project_id: string; key: string; title: string; state: string; owner: string; holder: string; deliverables: string[]; verification: WorkVerification; verification_detail: Record<string, unknown>; result: string; active: boolean; updated_at: number }
export interface WorkPlan { plan_id: string; project_id: string; title: string; state: string; steps: WorkStep[]; done: number; verified: number; total: number }
export interface WorkReceipt { receipt_id: string; kind: 'self_repair_verify' | 'self_repair_peer' | 'self_repair_apply' | 'step_verify' | 'turn_verification'; subject: string; outcome: 'pass' | 'fail'; verifier: string; checks: Record<string, unknown>[]; recorded_at: number }
export interface LiveWorkSnapshot { schema: typeof LIVE_WORK_SCHEMA; cursor: number; generated_at: number; health: WorkHealthSummary; runs: WorkRun[]; plans: WorkPlan[]; receipts: WorkReceipt[] }
export type LiveWorkDelta =
  | { event: 'work.health.changed'; module: WorkModuleHealth }
  | { event: 'work.run.started' | 'work.run.updated'; run: WorkRun }
  | { event: 'work.run.finished'; run_id: string; session_id: string; status: string }
  | { event: 'work.tool.started'; run_id: string; session_id: string; tool: WorkToolCall }
  | { event: 'work.tool.progress'; run_id: string; call_id: string; progress: string; fraction: number | null }
  | { event: 'work.tool.finished'; run_id: string; call_id: string; ok: boolean; output_preview: string; file: string }
  | { event: 'work.step.changed'; step: WorkStep }
  | { event: 'work.plan.changed'; plan_id: string; state: string; done: number; verified: number; total: number }
  | { event: 'work.receipt.recorded'; receipt: WorkReceipt };
