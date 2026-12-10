import { PAGES } from '../robot/pages/registry';
import { SETTINGS_ITEMS, SETTINGS_ALIASES } from '../settings/catalog';
import { sections } from '../navigation';
export const TITLES: Record<string, string> = {
  ...Object.fromEntries(sections(() => null).flatMap(section => section.items.map(item => [item.id, item.label]))),
  ...Object.fromEntries(SETTINGS_ITEMS.map(p => [p.id, p.label])),
  "settings-home": "Settings", goals: "Goals", scheduled: "Scheduled tasks", scenes: "Scenes & interactions", sequences: "Motion sequences", bitmaps: "Bitmap editor",
  ...Object.fromEntries(PAGES.map(p => [p.id, p.label])),
  chat: "Conversation",
  "chat-v2": "Chat v2",
  rooms: "Group rooms", pages: "Live pages", routines: "Bot routines & ACP",
  efficiency: "Agent OEE", tasks: "Tasks", board: "Work board", subagents: "Sub-agents", cadence: "Autonomy", proposals: "Proposals",
  device: "This robot",
  models: "Models",
  memory: "Memory",
  tools: "Tools",
  skills: "Skills",
  integrations: "Integrations",
  workspace: "Workspace",
  voice: "Voice",
  appearance: "App icon",
  menubar: "Menu bar",
  settings: "Identity",
  instructions: "Instructions",
  helpers: "Helpers",
};
for (const [alias,target] of Object.entries(SETTINGS_ALIASES)) {
  if (!TITLES[alias]) TITLES[alias] = TITLES[target] || target;
}
export const HINTS: Record<string, string> = {
  instructions: "What the agent is told at the start of every conversation.",
  helpers: "Bounded helpers for research and optional private file work.",
  menubar: "The icon in the macOS menu bar and what it opens.",
  models: "Choose where the robot thinks and how much work each turn can do.",
  voice: "Configure the robot’s speech and hearing.",
  appearance: "The icon in the Dock and in the app.",
  settings: "Your agent’s name, profile image and robot type.",
};
