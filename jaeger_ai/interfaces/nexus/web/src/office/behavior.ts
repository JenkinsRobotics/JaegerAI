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
  sleeping: 'Resting · available',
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
  return idleMs >= REST_AFTER_MS ? 'sleeping' : 'idle';
}
// Floor-level destinations and the shared clear aisle. All times are seconds.
export const STATIONS = {
  desk: { x: -0.9, z: 0.7, facing: Math.PI },
  shelf: { x: -2.05, z: -1.35, facing: Math.PI },
  rest: { x: 1.75, z: 0.25, facing: Math.PI },
  front: { x: 0.6, z: 1.25, facing: 0 },
};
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
  get inTransit() {
    return this.path.length > 0;
  }
  update(action: Action, now: number, dt: number, reduced = false): Pose {
    if (action !== this.action) {
      this.action = action;
      this.since = now;
    }
    // Research is represented as shelf visits followed by reading at the desk.
    const station =
      action === 'sleeping'
        ? 'rest'
        : action === 'researching' && (now - this.since) % 26 < 12
          ? 'shelf'
          : action === 'waiting'
            ? 'front'
            : action === 'idle'
              ? this.standby
              : 'desk';
    if (action === 'offline' || action === 'stopped') {
      this.path = [];
      this.destination = '';
      this.pose = { ...this.pose, action, walking: false };
      return this.pose;
    }
    const target = this.stations[station as keyof typeof STATIONS];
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
        action,
        walking: false,
        seated: station === 'desk' || (station === 'rest' && this.stations.rest === this.stations.desk),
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
        step = Math.min(dt, 0.1) * 1.7;
      facing = Math.atan2(dx, dz);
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
      action,
      walking,
      seated:
        !this.path.length && (station === 'desk' || (station === 'rest' && this.stations.rest === this.stations.desk)),
    };
    return this.pose;
  }
}
