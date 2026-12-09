import { CLIPS, motionClip, type Action, type Desk, type MotionRules, type Pose } from "./behavior";

type Point = { x: number; z: number };
type Spot = Point & { facing: number; seated: boolean };
export type FloorDesk = Pick<Desk, "id" | "botId"> & { sceneAction: Action };
export type Handoff = { id: string; participants: [string, string]; expiresAt: number };
export type OfficePresence = { unread?: Record<string, number>; handoffs?: Handoff[] };
export type FloorPlan = ReturnType<typeof makeFloor>;
export type FloorOrder = { spot: Spot; visual: Action; destination: string; speed: number };
export type Fixture = Point & {
  id: string;
  kind: "workstation" | "shelves" | "sofa" | "bed" | "table" | "partition";
  width: number;
  depth: number;
};

const STEP = 0.5;
const spot = (x: number, z: number, facing = 0, seated = true): Spot => ({ x, z, facing, seated });
export const TABLE_POSITIONS = { center: 0, east: 2 } as const;
export type TablePosition = keyof typeof TABLE_POSITIONS;

export function makeFloor(ids: readonly string[], tablePosition: TablePosition = "center") {
  const desk = new Map(ids.map((id, i) => [id, spot(-7 + (i % 6) * 2, 3 + Math.floor(i / 6) * 2.5)]));
  const table = { x: TABLE_POSITIONS[tablePosition], z: -3 };
  const bounds = {
    left: -8.5,
    right: 8.5,
    top: -5.5,
    bottom: Math.max(5, 5 + (Math.ceil(ids.length / 6) - 1) * 2.5),
  };
  const fixtures: Fixture[] = [
    ...[...desk].map(([id, point]): Fixture => ({
      ...point,
      id,
      kind: "workstation",
      z: point.z + 1,
      width: 1.55,
      depth: 0.65,
    })),
    { id: "books", kind: "shelves", x: -6, z: -4.75, width: 4, depth: 0.6 },
    { id: "lounge", kind: "sofa", x: 6.5, z: -4.75, width: 2.75, depth: 0.75 },
    { id: "quiet", kind: "bed", x: 6.75, z: 3.25, width: 1.4, depth: 1.8 },
    { id: "meeting", kind: "table", ...table, width: 1.6, depth: 1.25 },
    { id: "library-divider", kind: "partition", x: -3.5, z: -4.5, width: 0.2, depth: 1.6 },
    { id: "quiet-divider", kind: "partition", x: 5, z: 3.5, width: 0.2, depth: 2 },
  ];
  const blocked = (p: Point) =>
    fixtures.some((f) => Math.abs(f.x - p.x) < f.width / 2 + 0.22 && Math.abs(f.z - p.z) < f.depth / 2 + 0.22);
  const inside = (p: Point) => p.x >= bounds.left && p.x <= bounds.right && p.z >= bounds.top && p.z <= bounds.bottom;
  const walkable = (p: Point) => inside(p) && !blocked(p);
  const adjacent = (p: Point) => [
    { x: p.x + STEP, z: p.z },
    { x: p.x - STEP, z: p.z },
    { x: p.x, z: p.z + STEP },
    { x: p.x, z: p.z - STEP },
  ];
  const key = (p: Point) => `${p.x},${p.z}`;
  function nearest(p: Point): Point | undefined {
    const rounded = { x: Math.round(p.x / STEP) * STEP, z: Math.round(p.z / STEP) * STEP };
    if (walkable(rounded)) return rounded;
    const queue = [rounded];
    const seen = new Set([key(rounded)]);
    for (const point of queue) {
      for (const next of adjacent(point)) {
        if (seen.has(key(next)) || !inside(next)) continue;
        if (walkable(next)) return next;
        seen.add(key(next));
        queue.push(next);
      }
    }
    return undefined;
  }
  function route(from: Point, to: Point): Point[] | null {
    const start = nearest(from);
    if (!start || !walkable(to)) return null;
    const queue = [start];
    const parent = new Map<string, Point | null>([[key(start), null]]);
    for (const p of queue) {
      if (key(p) === key(to)) {
        const path: Point[] = [p];
        while (parent.get(key(path[path.length - 1]))) {
          path.push(parent.get(key(path[path.length - 1]))!);
        }
        return path
          .reverse()
          .filter((point, index) => index > 0 || Math.hypot(point.x - from.x, point.z - from.z) > 0.001);
      }
      for (const next of adjacent(p)) {
        if (!walkable(next) || blocked({ x: (p.x + next.x) / 2, z: (p.z + next.z) / 2 }) || parent.has(key(next))) {
          continue;
        }
        parent.set(key(next), p);
        queue.push(next);
      }
    }
    return null;
  }
  return {
    bounds,
    fixtures,
    table,
    desk,
    walkable,
    route,
    tablePosition,
    revision: JSON.stringify([tablePosition, ids]),
  };
}

const resting = (action: Action) => action === "idle" || action === "sleeping";

export function selectHandoff(rows: FloorDesk[], presence: OfficePresence, now: number) {
  const available = new Set(rows.filter((row) => resting(row.sceneAction)).map((row) => row.id));
  return presence.handoffs?.find((h) => h.expiresAt > now && h.participants.every((id) => available.has(id)));
}

export function orderFor(floor: FloorPlan, row: FloorDesk, rules: MotionRules, handoff?: Handoff): FloorOrder {
  const desk = floor.desk.get(row.id) ?? spot(0, 0);
  const index = [...floor.desk.keys()].indexOf(row.id);
  const library =
    index >= 0 && index < 8 ? spot(-7.5 + (index % 4), -3.5 + Math.floor(index / 4), Math.PI, false) : desk;
  const lounge =
    index >= 0 && index < 8 ? spot(5 + (index % 4), -3.5 + Math.floor(index / 4), Math.PI, false) : desk;
  const quiet = spot(6.5, 2, 0);
  const porch = spot(desk.x, desk.z - 0.5, 0, false);
  const side = handoff?.participants.indexOf(row.id) ?? -1;
  const id = motionClip(rules, row, side >= 0 ? "meeting" : row.sceneAction);
  const preset = id ? CLIPS[id as keyof typeof CLIPS] : undefined;
  if (preset) {
    const options = { desk, shelf: library, rest: lounge, front: porch, library, lounge, quiet };
    const dest = options[preset.station];
    return {
      spot: { ...dest, seated: "seated" in preset ? preset.seated : dest.seated },
      visual: preset.action,
      destination: preset.station === "shelf" ? "library" : preset.station,
      speed: "speed" in preset ? preset.speed : 2.4,
    };
  }
  if (side >= 0) {
    return {
      spot: spot(floor.table.x + (side === 0 ? -1.5 : 1.5), floor.table.z, side === 0 ? Math.PI / 2 : -Math.PI / 2, false),
      visual: "meeting",
      destination: "meeting",
      speed: 2.4,
    };
  }
  switch (row.sceneAction) {
    case "dreaming":
      return { spot: quiet, visual: "sleeping", destination: "quiet", speed: 2.4 };
    case "researching":
      return {
        spot: library,
        visual: "researching",
        destination: library === desk ? "desk" : "library",
        speed: 2.4,
      };
    case "sleeping":
      return { spot: lounge, visual: "idle", destination: lounge === desk ? "desk" : "lounge", speed: 2.4 };
    case "waiting":
      return { spot: porch, visual: "waiting", destination: "front", speed: 2.4 };
    default:
      return { spot: desk, visual: row.sceneAction, destination: "desk", speed: 2.4 };
  }
}

export function initialFloorPose(floor: FloorPlan, id: string): Pose {
  return { ...(floor.desk.get(id) ?? spot(0, 0)), action: "idle", walking: false };
}
