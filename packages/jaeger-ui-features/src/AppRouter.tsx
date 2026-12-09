import type { ReactNode } from "react";
import {
  Bot,
  Brain,
  Building2,
  Clapperboard,
  Compass,
  Cpu,
  Film,
  MessageSquare,
  Plug,
  Rss,
  SlidersHorizontal,
  Sparkles,
  Target,
  Users,
  Workflow,
  Wrench,
} from "lucide-react";

export const workspaceNavigation = [
  { id: "chat", label: "Chat", path: "/", aliases: ["/chat"], group: "Workspace" },
  { id: "office", label: "Office", path: "/office", aliases: ["/agents/team"], group: "Workspace" },
  { id: "tasks", label: "Tasks", path: "/tasks", aliases: ["/work", "/work/tasks"], group: "Workspace" },
  { id: "goals", label: "Goals", path: "/goals", group: "Workspace" },
  { id: "feed", label: "Feed", path: "/feed", aliases: ["/research"], group: "Studio" },
  { id: "creator", label: "Creator", path: "/creator", aliases: ["/youtube", "/work/youtube", "/studio", "/work/studio", "/library"], group: "Studio" },
  { id: "youtube", label: "YouTube", path: "/youtube-legacy", group: "Studio" },
  { id: "studio", label: "Media Studio", path: "/studio-legacy", group: "Studio" },
  { id: "media", label: "Media & Outputs", path: "/library-legacy", group: "Studio" },
  { id: "research", label: "Research", path: "/research-legacy", group: "Studio" },
  { id: "characters", label: "Characters", path: "/characters", aliases: ["/agents/characters"], group: "System" },
  { id: "tools", label: "Tools", path: "/tools", aliases: ["/agents"], group: "System" },
  { id: "skills", label: "Skills", path: "/skills", group: "System" },
  { id: "memory", label: "Memory", path: "/memory", aliases: ["/agents/knowledge"], group: "System" },
  { id: "integrations", label: "Integrations", path: "/integrations", aliases: ["/settings/integrations"], group: "System" },
  { id: "models", label: "Models", path: "/models", aliases: ["/settings/models"], group: "System" },
  { id: "droid", label: "Droid", path: "/droid", aliases: ["/machine", "/settings/machine"], group: "System" },
  { id: "settings", label: "Settings", path: "/settings", group: "System" },
] as const satisfies readonly { id: string; label: string; path: string; aliases?: readonly string[]; group: string }[];

export const NAV_GROUPS = ["Workspace", "Studio", "System"] as const;

export type WorkspaceView = (typeof workspaceNavigation)[number]["id"];

export function navIconFor(id: WorkspaceView): ReactNode {
  const props = { size: 15, strokeWidth: 1.8, "aria-hidden": true as const };
  switch (id) {
    case "chat": return <MessageSquare {...props} />;
    case "office": return <Building2 {...props} />;
    case "tasks": return <Workflow {...props} />;
    case "goals": return <Target {...props} />;
    case "feed": return <Rss {...props} />;
    case "creator": return <Clapperboard {...props} />;
    case "youtube": return <Clapperboard {...props} />;
    case "studio": return <SlidersHorizontal {...props} />;
    case "media": return <Film {...props} />;
    case "research": return <Compass {...props} />;
    case "characters": return <Users {...props} />;
    case "tools": return <Wrench {...props} />;
    case "skills": return <Sparkles {...props} />;
    case "memory": return <Brain {...props} />;
    case "integrations": return <Plug {...props} />;
    case "models": return <Cpu {...props} />;
    case "droid": return <Bot {...props} />;
    default: return null;
  }
}

export function readWorkspaceView(): WorkspaceView {
  if (typeof window === "undefined") return "chat";
  const params = new URLSearchParams(window.location.search);
  const viewParam = params.get("view")?.toLowerCase();
  if (viewParam) {
    if (viewParam === "assignments" || viewParam === "logs") return "tasks";
    const matched = workspaceNavigation.find((item) => item.id === viewParam);
    if (matched) return matched.id;
  }
  const path = window.location.pathname.replace(/^\/ai(?=\/|$)/, "").replace(/\/+$/, "") || "/";
  if (path === "/library" && params.get("section") === "knowledge") return "memory";
  return workspaceNavigation.find((item) => item.path === path
    || ("aliases" in item && item.aliases.some((alias) => path === alias)))?.id ?? "chat";
}

export function pushWorkspaceView(view: WorkspaceView): void {
  if (typeof window === "undefined") return;
  const path = workspaceNavigation.find((item) => item.id === view)?.path ?? "/";
  if (readWorkspaceView() !== view) {
    const prefix = new URLSearchParams(window.location.search).has("foundation") ? "/ai" : "";
    window.history.pushState(null, "", prefix + path + window.location.search);
  }
}

export function readPreference(key: string): string | null {
  try { return window.localStorage.getItem(key); } catch { return null; }
}

export function savePreference(key: string, value: string): void {
  try { window.localStorage.setItem(key, value); } catch { /* Storage can be disabled. */ }
}

export function isCompactViewport(): boolean {
  return typeof window !== "undefined" && window.innerWidth < 860;
}
