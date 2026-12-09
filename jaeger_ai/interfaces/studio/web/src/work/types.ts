import type { State } from "../types";
import type { CurrentStatus } from "./CurrentWork";
export type Task = {
  id: string;
  task: string;
  status: string;
  result: string;
  kind: string;
  session: string;
  goal_id: string;
  parent_task: string;
  created: number;
  updated: number;
};
export type Goal = {
  id: string;
  title: string;
  description: string;
  status: string;
  domain?: string;
};
export type Work = {
  current?: CurrentStatus;
  state: State;
  tasks: Task[];
  goals: Goal[];
  helpers_enabled: boolean;
  helper_limit: number;
  helper_active: number;
  helper_counts: Record<string, number>;
};
export type Card = {
  id: string;
  title: string;
  description: string;
  column: string;
  priority: string;
  source: string;
  category?: string;
  readonly?: boolean;
  target?: string;
  receipt?: Task;
  auto_run?: boolean;
  created_by: string;
  tags: string[];
  notes: string;
  result: string;
  goal_id: string;
  request_id: string;
  session: string;
  due_at: number | null;
  review_required: boolean;
  updated_at: number;
  attempts: number;
};
export type Cadence = {
  config: {
    enabled: boolean;
    dispatch_ready?: boolean;
    cooldown_s: number;
    max_actions_per_hour: number;
    steps_per_goal: number;
  };
  goals: Record<string, { enabled: number; steps: number; reason: string }>;
  actions: {
    request_id: string;
    goal_id: string;
    created: number;
    status: string;
    result: string;
    source: string;
  }[];
  actions_last_hour: number;
  next_eligible_in_s: number;
  waiting_for: string;
};
export type DeepThink = {
  config: {
    enabled: boolean;
    cooldown_s: number;
    max_actions_per_hour: number;
    model: string;
    model_path: string;
  };
  stage: string;
  active: boolean;
  card_id: string;
  waiting_for: string;
  next_eligible_in_s: number;
  actions_last_hour: number;
};
export type BoardData = {
  reviews?: Record<string, boolean>;
  cards: Card[];
  items?: Card[];
  dispatch?: {
    waiting_for: string;
    error: string;
    ready_cards_enabled: boolean;
    schedules_enabled: boolean;
    goals_enabled: boolean;
    deepthink_enabled: boolean;
    policy: string;
  };
  cadence: Cadence;
  deepthink?: DeepThink;
};
export type Act = (fn: () => Promise<void>) => Promise<void>;
export const running = (t: Task) => ["queued", "running"].includes(t.status);
export const when = (n: number) =>
  new Date(n * 1000).toLocaleString([], {
    month: "short",
    day: "numeric",
    hour: "numeric",
    minute: "2-digit",
  });
export const columns = [
  ["backlog", "Inbox"],
  ["ready", "Next"],
  ["in_progress", "In progress"],
  ["blocked", "Waiting"],
  ["done", "Done"],
] as const;
