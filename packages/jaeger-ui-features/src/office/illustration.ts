import type { Action } from "./behavior";
import { officeAsset } from "./theme";

export type RenderStyle = "standard" | "pixel" | "illustrated" | "sprites";
export const HQ_ART = officeAsset("office/hq-floorplan.jpg");

const ORIGINAL = {
  chief: officeAsset("office/room-chief.jpg"),
  coder: officeAsset("office/room-coder.jpg"),
  ops: officeAsset("office/room-ops.jpg"),
  researcher: officeAsset("office/room-researcher.jpg"),
  creator: officeAsset("office/room-creator.jpg"),
} as const;

type Character = keyof typeof ORIGINAL;

const READING: Record<Character, string> = {
  chief: officeAsset("office/frames/chief-reading.jpg"),
  coder: officeAsset("office/frames/coder-reading.jpg"),
  ops: officeAsset("office/frames/ops-reading.jpg"),
  researcher: officeAsset("office/frames/researcher-reading.jpg"),
  creator: officeAsset("office/frames/creator-reading.jpg"),
};

export function renderStyleOf(value: string | null): RenderStyle {
  return value === "pixel" || value === "illustrated" || value === "sprites" ? value : "standard";
}

export function illustrationFor(botId: string, action: Action) {
  const id = botId === "jaeger" ? "chief" : botId;
  const role = Object.hasOwn(ORIGINAL, id) ? (id as Character) : undefined;
  const original = role ? ORIGINAL[role] : HQ_ART;
  if (role && action === "researching") return { src: READING[role], original, frame: "reading" };
  if (role === "chief" && action === "dreaming") {
    return { src: officeAsset("office/frames/chief-dreaming.jpg"), original, frame: "dreaming" };
  }
  if (role === "ops" && action === "typing") {
    return { src: officeAsset("office/frames/ops-working.jpg"), original, frame: "working" };
  }
  return { src: original, original, frame: role && action === "typing" ? "working" : "original" };
}
