import type { ReactNode } from "react";
import type { ShellSection } from "./app-shell/AppShell";
import { productPages, type ProductPageId } from "./product/registry";
import { SETTINGS_ALIASES, SETTINGS_ITEMS } from "./settings/catalog";

const item = (id: string, label: string, icon: string, group?: string) => ({ id, label, icon, group });
const product = (id: ProductPageId, icon: string, group?: string) =>
  item(id, productPages[id].title, icon, group);
const setting = (entry: typeof SETTINGS_ITEMS[number]) => ({ ...entry, searchText: entry.hint });

export function sections(history: (close: () => void, floating: boolean) => ReactNode): ShellSection[] {
  return [
    {
      id: "chat", title: "Chat", icon: "comment", controls: "conversation-history", panel: history,
      items: [
        { ...item("chat", "Conversation", "comment"), hidden: true },
        item("rooms", "Group rooms", "comment"),
      ],
    },
    {
      id: "chat-v2", title: "Chat v2", icon: "sparkles",
      items: [
        { ...item("chat-v2", "Chat v2", "sparkles"), hidden: true },
      ],
    },
    {
      id: "work", title: "Work", icon: "tasks",
      items: [
        item("board", "Work board", "tasks"),
        item("tasks", "Tasks", "workflow"),
        item("goals", "Goals", "tasks"),
        product("ai-work", "workflow", "Planning"),
        product("ai-goals", "tasks", "Planning"),
        item("proposals", "Proposals", "sparkles", "Planning"),
        item("scheduled", "Scheduled tasks", "history", "Planning"),
        item("cadence", "Autonomy", "gauge", "Planning"),
        item("workspace", "Workspace", "folder", "Files & research"),
        item("pages", "Live pages", "edit", "Files & research"),
        product("ai-research", "sparkles", "Files & research"),
      ],
    },
    {
      id: "agents", title: "Agents", icon: "workflow",
      items: [
        product("ai-office", "workflow"),
        product("ai-assignments", "tasks"),
        item("subagents", "Sub-agents", "workflow"),
        product("ai-roster", "brain", "Team"),
        product("ai-agents", "character", "Team"),
        item("routines", "Bot routines & ACP", "history", "Team"),
        product("ai-logs", "history", "Activity"),
        item("efficiency", "Agent OEE", "gauge", "Activity"),
      ],
    },
    {
      id: "studio", title: "Studio", icon: "film", divider: true,
      items: [
        product("ai-studio", "edit"),
        product("ai-creator", "film"),
        product("ai-feed", "history", "Media"),
        product("ai-youtube", "play", "Media"),
        product("ai-media", "folder", "Media"),
        item("avatars", "Avatar library", "library", "Avatars"),
        item("character", "Character", "character", "Avatars"),
        item("demo", "Pack demo", "play", "Avatars"),
        item("assets", "Assets", "folder", "Avatars"),
        item("perform", "Stage & cues", "play", "Animatronics"),
        item("scenes", "Scenes & interactions", "film", "Animatronics"),
        item("sequences", "Motion sequences", "workflow", "Animatronics"),
        item("bitmaps", "Bitmap editor", "edit", "Animatronics"),
        { ...item("editors", "All editors", "tools"), hidden: true },
      ],
    },
    {
      id: "robot", title: "Robot", icon: "hardware",
      items: [
        item("droid", "Droid & Live Voice", "audio"),
        product("ai-droid", "hardware"),
        product("ai-live", "mic"),
        item("device", "This robot", "hardware", "Hardware"),
        item("outputs", "Outputs", "display", "Hardware"),
        item("system", "System", "gauge", "Hardware"),
        ...SETTINGS_ITEMS.filter(entry => entry.group === "Robot & Avatar").map(setting),
      ],
    },
    {
      id: "settings", title: "Settings", icon: "settings", bottom: true, searchable: true,
      items: [
        item("settings-home", "All settings", "settings"),
        ...SETTINGS_ITEMS.filter(entry => entry.group !== "Robot & Avatar").map(setting),
        product("ai-memory", "brain", "Gateway"),
        product("ai-tools", "wrench", "Gateway"),
        product("ai-skills", "sparkles", "Gateway"),
        { ...product("ai-settings", "settings", "Gateway"), id: "ai-settings-settings" },
        { ...product("ai-models", "hardware", "Gateway"), id: "ai-models-settings" },
        { ...product("ai-integrations", "plug", "Gateway"), id: "ai-integrations-settings" },
        item("tools", "Tools", "wrench", "Gateway"),
        // Select Settings for existing links to pages that share a menu entry.
        { ...item("integrations", "Plugins & integrations", "plug"), hidden: true },
        { ...item("skills", "Skills", "sparkles"), hidden: true },
        { ...product("ai-integrations", "plug"), hidden: true },
        ...Object.keys(SETTINGS_ALIASES)
          .filter(id => !SETTINGS_ITEMS.some(entry => entry.id === id))
          .map(id => ({ ...item(id, id, "settings"), hidden: true })),
      ],
    },
  ];
}
