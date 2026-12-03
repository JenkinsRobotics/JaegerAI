import type { FloorOrder, FloorPlan } from './floor.ts';

/** Visual state only. A resting character never pauses or starts agent work. */
export type Desk = {
  id: string;
  botId: string;
  name: string;
  state: string;
  zone: string;
  statusLabel: string;
  currentTask: string;
  agentId: string;
  activity?: string;
  currentTool?: string | null;
};
export type Action =
  | 'typing'
  | 'researching'
  | 'thinking'
  | 'waiting'
  | 'queued'
  | 'idle'
  | 'sleeping'
  | 'dreaming'
  | 'meeting'
  | 'stopped'
  | 'offline';
export type Pose = {
  x: number;
  z: number;
  facing: number;
  action: Action;
  walking: boolean;
  seated: boolean;
};
export const REST_AFTER_MS = 60_000;
export const LABELS: Record<Action, string> = {
  typing: 'At the computer',
  researching: 'Researching',
  thinking: 'Thinking',
  waiting: 'Waiting for you',
  queued: 'Ready for queued work',
  idle: 'Standing by',
  sleeping: 'Idle · on break',
  dreaming: 'AutoDream running',
  meeting: 'Agent handoff',
  stopped: 'Stopped',
  offline: 'Connection lost',
};
const READ_TOOLS = /(?:web_search|web_fetch|read_file|search_workspace|memory_recall|load_workspace_skill)/;
export function actionFor(desk: Desk, idleMs: number, connected: boolean): Action {
  if (!connected) return 'offline';
  if (desk.state === 'estop' || desk.activity === 'estop') return 'stopped';
  if (desk.state === 'needs_you' || desk.activity === 'waiting_approval') return 'waiting';
  if (desk.state === 'up_next' || desk.state === 'check_back') return 'queued';
  if (desk.state === 'working' || ['typing', 'thinking', 'reading', 'tool_call'].includes(desk.activity || '')) {
    if (desk.activity === 'reading' || READ_TOOLS.test(desk.currentTool || '')) return 'researching';
    if (desk.activity === 'thinking') return 'thinking';
    if (
      !desk.currentTool &&
      (desk.botId === 'researcher' ||
        /\b(research|investigate|read documentation|search the web)\b/i.test(desk.currentTask))
    )
      return 'researching';
    return 'typing';
  }
  if (desk.activity === 'dreaming') return 'dreaming';
  return idleMs >= REST_AFTER_MS ? 'sleeping' : 'idle';
}
// Floor-level destinations and the shared clear aisle. All times are seconds.
export const STATIONS = {
  desk: { x: -0.9, z: 0.7, facing: Math.PI },
  shelf: { x: -2.05, z: -1.35, facing: Math.PI },
  rest: { x: 1.75, z: 0.25, facing: Math.PI },
  front: { x: 0.6, z: 1.25, facing: 0 },
};
export const TRIGGERS = {
  idle: 'Idle',
  queued: 'Work queued',
  working: 'Working',
  reading: 'Reading or researching',
  thinking: 'Thinking',
  waiting: 'Waiting for approval',
  resting: 'Resting',
  dreaming: 'AutoDream running',
  meeting: 'Agent handoff',
} as const;
export type Trigger = keyof typeof TRIGGERS;
const TRIGGER_FOR: Partial<Record<Action, Trigger>> = {
  idle: 'idle', queued: 'queued', typing: 'working', researching: 'reading',
  thinking: 'thinking', waiting: 'waiting', sleeping: 'resting',
  dreaming: 'dreaming', meeting: 'meeting',
};
type Clip = { station: keyof typeof STATIONS | 'library' | 'lounge' | 'quiet'; action: Action; speed?: number; seated?: boolean };
export const CLIPS = {
  'type-at-desk': { label: 'Walk to desk and type', station: 'desk', action: 'typing' },
  'read-at-desk': { label: 'Walk to desk and read', station: 'desk', action: 'researching' },
  'read-at-shelf': { label: 'Walk to shelf and read', station: 'shelf', action: 'researching' },
  'think-at-desk': { label: 'Walk to desk and think', station: 'desk', action: 'thinking' },
  'rest-at-desk': { label: 'Walk to desk and rest', station: 'desk', action: 'sleeping' },
  'stay-seated': { label: 'Sit at the desk', station: 'desk', action: 'idle' },
  'wait-at-front': { label: 'Walk to front and signal', station: 'front', action: 'waiting' },
  'slow-walk-to-front': { label: 'Walk slowly to front and stand', station: 'front', action: 'idle', speed: 0.7 },
  'stand-at-desk': { label: 'Walk to desk and stand', station: 'desk', action: 'idle', seated: false },
  'read-in-library': { label: 'Read in the library', station: 'library', action: 'researching' },
  'break-in-lounge': { label: 'Visit the break room', station: 'lounge', action: 'idle' },
  'sleep-in-quiet-room': { label: 'Sleep in the quiet room', station: 'quiet', action: 'sleeping' },
} as const satisfies Record<string, Clip & { label: string }>;
export type MotionMap = Partial<Record<Trigger, string>>;
export type MotionRules = { motion?: MotionMap; agent_motion?: Record<string, MotionMap> };
export function motionClip(rules: MotionRules, desk: Pick<Desk, 'id' | 'botId'>, action: Action): string | undefined {
  const trigger = TRIGGER_FOR[action];
  if (!trigger) return;
  const ids = [rules.agent_motion?.[desk.id]?.[trigger], rules.agent_motion?.[desk.botId]?.[trigger], rules.motion?.[trigger]]
    .map((id) => id === 'type' ? 'type-at-desk' : id);
  return ids.find((id) => id && Object.hasOwn(CLIPS, id));
}

export class ActorMotion {
  stations: typeof STATIONS;
  aisle: number;
  standby: string;
  constructor(layout?: {
    desk: typeof STATIONS.desk;
    shelf: typeof STATIONS.shelf;
    front: typeof STATIONS.front;
    aisle: number;
    standby?: string;
  }) {
    this.stations = layout ? { ...layout, rest: layout.desk } : STATIONS;
    this.aisle = layout?.aisle ?? 1.35;
    this.standby = layout?.standby ?? 'desk';
    this.facing = this.stations.desk.facing;
    this.pose = { ...this.stations.desk, action: 'idle', walking: false, seated: true };
  }
  pose: Pose = {
    ...STATIONS.desk,
    action: 'idle',
    walking: false,
    seated: true,
  };
  action: Action = 'idle';
  since = 0;
  private destination = 'desk';
  private path: { x: number; z: number }[] = [];
  private facing = Math.PI;
  private standUntil = 0;
  private lastTick: number | undefined;
  private floorIntent = '';
  floorDestination = 'desk';
  advanceOnFloor(action: Action, now: number, reduced: boolean, floor: FloorPlan, order: FloorOrder): Pose {
    const dt = Math.min(0.1, Math.max(0, now - (this.lastTick ?? now)));
    this.lastTick = Math.max(this.lastTick ?? now, now);
    this.action = action;
    if (action === 'offline' || action === 'stopped') {
      this.path = [];
      this.floorIntent = '';
      return (this.pose = { ...this.pose, action, walking: false });
    }
    const intent = JSON.stringify([floor.revision, order, reduced]);
    if (intent !== this.floorIntent) {
      this.floorIntent = intent;
      const path = floor.route(this.pose, order.spot);
      if (path === null) {
        this.path = [];
        this.floorDestination = 'unavailable';
        return (this.pose = { ...this.pose, action: 'idle', walking: false });
      }
      this.path = path;
      this.floorDestination = order.destination;
    }
    if (this.floorDestination === 'unavailable') return this.pose;
    if (reduced) this.path = [];
    let left = dt * order.speed;
    let { x, z, facing } = this.pose;
    while (this.path.length && left > 0) {
      const next = this.path[0];
      const dx = next.x - x, dz = next.z - z, distance = Math.hypot(dx, dz);
      if (distance > 0) facing = Math.atan2(dx, dz);
      const step = Math.min(left, distance);
      if (distance <= step) {
        ({ x, z } = next);
        this.path.shift();
      } else {
        x += dx * step / distance;
        z += dz * step / distance;
      }
      left -= step;
    }
    return (this.pose = this.path.length
      ? { x, z, facing, action: 'idle', walking: true, seated: false }
      : { ...order.spot, action: order.visual, walking: false });
  }
  get inTransit() {
    return this.path.length > 0;
  }
  // Several cameras may observe the same actor on the same animation frame.
  advance(action: Action, now: number, reduced = false, clip?: string): Pose {
    const dt = this.lastTick === undefined ? 0 : Math.max(0, now - this.lastTick);
    this.lastTick = Math.max(now, this.lastTick ?? now);
    return this.update(action, now, dt, reduced, clip);
  }
  update(action: Action, now: number, dt: number, reduced = false, clip?: string): Pose {
    if (action !== this.action) {
      this.action = action;
      this.since = now;
    }
    // Research is represented as shelf visits followed by reading at the desk.
    const custom: Clip | undefined = clip && Object.hasOwn(CLIPS, clip) ? CLIPS[clip as keyof typeof CLIPS] : undefined;
    const localStation = custom?.station === 'library' ? 'shelf' : custom?.station === 'lounge' || custom?.station === 'quiet' ? 'rest' : custom?.station;
    const station = localStation ??
      (action === 'sleeping'
        ? 'rest'
        : action === 'researching' && (now - this.since) % 26 < 12
          ? 'shelf'
          : action === 'waiting'
            ? 'front'
            : action === 'idle'
              ? this.standby
              : 'desk');
    if (action === 'offline' || action === 'stopped') {
      this.path = [];
      this.destination = '';
      this.pose = { ...this.pose, action, walking: false };
      return this.pose;
    }
    const target = this.stations[station as keyof typeof STATIONS];
    const seated = custom?.seated ?? (station === 'desk' || (station === 'rest' && this.stations.rest === this.stations.desk));
    const visualAction = custom?.action ?? action;
    if (station !== this.destination) {
      this.destination = station;
      this.facing = target.facing;
      // First stand up, walk through the clear foreground aisle, then approach.
      this.standUntil = now + (this.pose.seated || this.pose.action === 'sleeping' ? 0.45 : 0);
      this.path =
        Math.hypot(this.pose.x - target.x, this.pose.z - target.z) < 0.025
          ? []
          : [{ x: this.pose.x, z: this.aisle }, { x: target.x, z: this.aisle }, target];
    }
    if (reduced) {
      this.path = [];
      this.pose = {
        ...target,
        action: visualAction,
        walking: false,
        seated,
      };
      return this.pose;
    }
    let { x, z, facing } = this.pose;
    const next = this.path[0];
    const walking = !!next && now >= this.standUntil;
    if (walking) {
      const dx = next.x - x,
        dz = next.z - z,
        distance = Math.hypot(dx, dz),
        step = Math.min(dt, 0.1) * (custom?.speed ?? 1.7);
      if (distance > 0) facing = Math.atan2(dx, dz);
      if (distance <= step) {
        x = next.x;
        z = next.z;
        this.path.shift();
      } else {
        x += (dx / distance) * step;
        z += (dz / distance) * step;
      }
    }
    if (!this.path.length) facing = this.facing;
    this.pose = {
      x,
      z,
      facing,
      action: visualAction,
      walking,
      seated: !this.path.length && seated,
    };
    return this.pose;
  }
}
