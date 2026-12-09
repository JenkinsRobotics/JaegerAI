export const needs = [
  { id: "growth", name: "Growth & purpose" },
  { id: "mastery", name: "Mastery" },
  { id: "connection", name: "Connection" },
  { id: "stability", name: "Stability" },
  { id: "essentials", name: "Essentials" },
] as const;

export type WorkSource = { kind: "capture" | "reminder" | "goal" | "task" | "plan"; source_id: string; title: string; due?: string };
export type WorkItem = WorkSource & {
  state: string;
  area: string;
  need: string;
  next_action: string;
  due: string;
  risk: string;
  project: string;
  reviewed_at: number | null;
};
export type Focus = { area: string; need: string; minutes: number; recorded_at: number };
export type Coaching = { style: "adaptive" | "guided" | "brief"; areas: string[]; instructions: string; reviewed_at: number | null };
export type ReviewData = { items: WorkItem[]; focus: Focus[]; coaching: Coaching };

export const sourceKey = (item: WorkSource) => item.kind + ":" + item.source_id;

export function combineWork(sources: WorkSource[], saved: WorkItem[]) {
  const items = new Map(saved.map((item) => [sourceKey(item), item]));
  for (const source of sources) {
    const key = sourceKey(source);
    const previous = items.get(key);
    items.set(
      key,
      previous
        ? { ...previous, title: source.title }
        : {
            ...source,
            state: ["capture", "reminder"].includes(source.kind) ? "inbox" : "unfiled",
            area: "",
            need: "",
            next_action: "",
            due: source.due ?? "",
            risk: "",
            project: "",
            reviewed_at: null,
          },
    );
  }
  return [...items.values()];
}

export function summarizeFocus(entries: Focus[], days: number, now = Date.now() / 1000) {
  const areas = new Map<string, number>();
  const tiers = new Map<string, number>(needs.map((need) => [need.id, 0]));
  let total = 0;
  for (const entry of entries) {
    if (entry.recorded_at < now - days * 86400 || entry.recorded_at > now) continue;
    total += entry.minutes;
    areas.set(entry.area, (areas.get(entry.area) ?? 0) + entry.minutes);
    tiers.set(entry.need, (tiers.get(entry.need) ?? 0) + entry.minutes);
  }
  return { tiers, areas: [...areas].sort((a, b) => b[1] - a[1]), total };
}

export function localDate(now = new Date()) {
  return new Date(now.getTime() - now.getTimezoneOffset() * 60_000).toISOString().slice(0, 10);
}

export function matchesView(item: WorkItem, view: string, today: string) {
  if (view === "all") return true;
  if (view === "today") return Boolean(item.due) && item.due <= today && !["done", "archived", "reference"].includes(item.state);
  return item.state === view;
}
