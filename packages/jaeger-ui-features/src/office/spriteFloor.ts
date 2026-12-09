import {
  Direction,
  TILE_SIZE,
  drawFurnitureItem,
  drawOfficePet,
  drawPixelBubble,
  drawPixelCharacter,
} from "@jaeger/ui-office";
import type { Pose } from "./behavior";
import type { FloorPlan } from "./floor";
import type { OfficeTheme } from "./theme";

export const UNIT = TILE_SIZE;
export const PALETTE: Record<string, number> = {
  chief: 0,
  jaeger: 0,
  coder: 4,
  ops: 7,
  researcher: 3,
  creator: 2,
};
export type PaintedAgent = { id: string; botId: string; pose: Pose };
export type Point = { x: number; z: number };

export function spriteDirection(facing: number) {
  if (Math.abs(Math.sin(facing)) > Math.abs(Math.cos(facing))) {
    return Math.sin(facing) > 0 ? Direction.RIGHT : Direction.LEFT;
  }
  return Math.cos(facing) > 0 ? Direction.DOWN : Direction.UP;
}

export function drawSpriteFloor(
  ctx: CanvasRenderingContext2D,
  floor: FloorPlan,
  theme: OfficeTheme,
  agents: PaintedAgent[],
  selectedId: string | undefined,
  tick: number,
  pet?: { point: Point; facing: number; heart: boolean; sleeping: boolean },
) {
  const { left, right, top, bottom } = floor.bounds;
  const obs = theme === "observatory";
  const rect = (x: number, z: number, w: number, d: number, color: string) => {
    ctx.fillStyle = color;
    ctx.fillRect(Math.round(x * UNIT), Math.round(z * UNIT), Math.round(w * UNIT), Math.round(d * UNIT));
  };
  rect(left - 0.15, top - 0.22, right - left + 0.3, bottom - top + 0.45, obs ? "#726453" : "#485960");
  for (let z = top; z < bottom; z++) {
    for (let x = left; x < right; x++) {
      const alt = (x - left + z - top) % 2;
      rect(
        x,
        z,
        Math.min(1, right - x),
        Math.min(1, bottom - z),
        obs ? (alt ? "#53515a" : "#5a5761") : alt ? "#ccc2aa" : "#d9cfb6",
      );
    }
  }
  const zones = [
    [-8.15, -5.15, 5.0, 3.1, "Library", obs ? "#7e6051" : "#83928a"],
    [-3.0, -5.15, 7.2, 3.1, "Meeting", obs ? "#805351" : "#b29a79"],
    [4.45, -5.15, 3.7, 3.1, "Break room", obs ? "#4a6768" : "#7a9a8e"],
    [5.35, 1.35, 2.8, 3.1, "Quiet room", obs ? "#625c79" : "#9d98ae"],
  ] as const;
  for (const [x, z, w, d, label, color] of zones) {
    rect(x, z, w, d, color);
    ctx.font = "bold 6px monospace";
    ctx.fillStyle = obs ? "#fff0d7" : "#1c343a";
    ctx.fillText(label, (x + 0.14) * UNIT, (z + d + 0.35) * UNIT);
  }
  for (const fixture of floor.fixtures) {
    const { x, z, width, depth, id, kind } = fixture;
    const l = x - width / 2;
    const t = z - depth / 2;
    const activity = agents.find((a) => a.id === id)?.pose.action;
    if (kind === "workstation") {
      ctx.save();
      ctx.translate(Math.round(l * UNIT), Math.round(t * UNIT) - 4);
      ctx.scale(width / 2, 1);
      drawFurnitureItem(ctx, "desk_dual", 0, 0, 2, 1, tick, activity === "typing" ? "typing" : null, activity === "stopped");
      ctx.restore();
    } else if (kind === "shelves") {
      for (let offset = 0; offset < 4; offset++) {
        ctx.save();
        ctx.translate(Math.round((l + offset) * UNIT), Math.round(t * UNIT) - 3);
        ctx.scale(1, 0.55);
        drawFurnitureItem(ctx, "bookshelf", 0, 0, 1, 1.65, tick, null, false);
        ctx.restore();
      }
    } else if (kind === "table") {
      rect(l, t, width, depth, obs ? "#4b302d" : "#744d38");
      rect(l + 0.1, t + 0.1, width - 0.2, depth - 0.2, obs ? "#cb8c45" : "#ab805b");
      rect(x - 0.23, z - 0.14, 0.46, 0.28, obs ? "#ffe394" : "#447775");
    } else if (kind === "bed") {
      rect(l, t, width, depth, "#68596a");
      rect(l + 0.12, t + 0.18, width - 0.24, depth - 0.3, "#ddd7cd");
      rect(l + 0.12, t + 0.72, width - 0.24, depth - 0.83, obs ? "#6e517e" : "#747c96");
    } else if (kind === "sofa") {
      rect(l, t, width, depth, "#335f58");
      for (let i = 0; i < 3; i++) rect(l + i * 0.89 + 0.1, t + 0.25, 0.77, 0.36, "#679184");
    } else {
      rect(l, t, width, depth, obs ? "#a08168" : "#596766");
    }
  }
  for (const agent of [...agents].sort((a, b) => a.pose.z - b.pose.z)) {
    const { pose } = agent;
    const x = pose.x * UNIT;
    const y = pose.z * UNIT;
    const poseName = pose.walking ? "walk" : pose.action === "typing" ? "type" : pose.action === "researching" ? "read" : "stand";
    const frozen = pose.action === "offline" || pose.action === "stopped";
    ctx.save();
    if (frozen) ctx.globalAlpha = 0.55;
    if (pose.action === "sleeping") {
      ctx.translate(x, y - 2);
      ctx.rotate(Math.PI / 2);
      drawPixelCharacter(ctx, 2, 4, PALETTE[agent.botId] ?? 5, Direction.DOWN, "stand", 0, true, false, false);
    } else {
      drawPixelCharacter(
        ctx,
        x,
        y,
        PALETTE[agent.botId] ?? 5,
        spriteDirection(pose.facing),
        poseName,
        tick % 4,
        tick % 64 === 63,
        selectedId === agent.id,
        agent.id === "jaeger",
      );
    }
    ctx.restore();
    if (pose.action === "waiting" || pose.action === "thinking" || pose.action === "meeting") {
      drawPixelBubble(ctx, x, y - 22, pose.action === "thinking" ? "thinking" : pose.action === "waiting" ? "permission" : "waiting", tick);
    }
  }
  if (pet) {
    const x = pet.point.x * UNIT;
    const y = pet.point.z * UNIT;
    drawOfficePet(ctx, x, y, spriteDirection(pet.facing), tick % 4, pet.sleeping);
    if (pet.heart) drawPixelBubble(ctx, x, y - 11, "heart", tick);
  }
}
