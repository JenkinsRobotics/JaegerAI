/** Commands are operator actions. They never become model prompts implicitly. */
export const GATEWAY_COMMANDS = [
  { name: 'reset', group: 'JaegerAI', hint: 'Reset Gateway context; preserve archived messages', args: '[chat]' },
  { name: 'health', group: 'JaegerAI', hint: 'Diagnose the Gateway, or request its existing repair routine', args: '[repair]' },
  { name: 'find', group: 'JaegerAI', hint: 'Use the Gateway file finder', args: '<query>' },
  { name: 'audit', group: 'JaegerAI', hint: 'Run the existing credential audit', args: '[folder]' },
  { name: 'connect', group: 'JaegerAI', hint: 'Use the authorized device connection workflow', args: '<device>' },
  { name: 'recover', group: 'JaegerAI', hint: 'Use the authorized access recovery workflow', args: '<target>' },
];
export const COMMANDS = [
  ...GATEWAY_COMMANDS,
  { name: "help", group: "Chat", hint: "List commands", args: "" },
  {
    name: "new",
    group: "Chat",
    hint: "Start a new conversation; keep the old one",
    args: "",
  },
  {
    name: "clear",
    group: "Chat",
    hint: "Hide earlier messages in this window only",
    args: "",
  },
  {
    name: "history",
    group: "Chat",
    hint: "Show messages hidden by /clear",
    args: "",
  },
  {
    name: "sessions",
    group: "Chat",
    hint: "Choose a saved conversation",
    args: "",
  },
  { name: "copy", group: "Chat", hint: "Copy the last reply", args: "" },
  {
    name: "save",
    group: "Chat",
    hint: "Download this conversation as Markdown",
    args: "",
  },
  {
    name: "stop",
    group: "Work",
    hint: "Stop agent work and queued messages",
    args: "",
  },
  {
    name: "queue",
    group: "Work",
    hint: "Queue a follow-up, or show pending messages",
    args: "[message]",
  },
  {
    name: "steer",
    group: "Work",
    hint: "Apply a message at the next model boundary",
    args: "<message>",
  },
  {
    name: "busy",
    group: "Work",
    hint: "Choose what Send does while working",
    args: "[queue|steer]",
  },
  {
    name: "status",
    group: "Inspect",
    hint: "Show agent, model and queue status",
    args: "",
  },
  {
    name: "usage",
    group: "Inspect",
    hint: "Show reported tokens and saved turn counts",
    args: "",
  },
  {
    name: "peek",
    group: "Inspect",
    hint: "Inspect the current turn and tool activity",
    args: "",
  },
  {
    name: "model",
    group: "Configure",
    hint: "Open model controls here",
    args: "",
  },
  {
    name: "models",
    group: "Configure",
    hint: "List locally discovered models",
    args: "",
  },
  {
    name: "voice",
    group: "Configure",
    hint: "Voice controls, or turn spoken replies on/off",
    args: "[on|off]",
  },
  { name: "tools", group: "Configure", hint: "Choose tools here", args: "" },
  {
    name: "permissions",
    group: "Configure",
    hint: "Open agent access controls here",
    args: "",
  },
  {
    name: "skills",
    group: "Workspace",
    hint: "Open installed skills",
    args: "",
  },
  { name: "facts", group: "Workspace", hint: "Open saved memory", args: "" },
  {
    name: "plugins",
    group: "Workspace",
    hint: "Open integrations and their status",
    args: "",
  },
  { name: "goal", group: "Workspace", hint: "Open persistent goals", args: "" },
  {
    name: "board",
    group: "Workspace",
    hint: "Open the Kanban board",
    args: "",
  },
  {
    name: "deepthink",
    group: "Workspace",
    hint: "Open proposals and review",
    args: "",
  },
  { name: "settings", group: "Workspace", hint: "Open settings", args: "" },
] as const;
export type CommandName = (typeof COMMANDS)[number]["name"];
export const ALIASES: Record<string, CommandName> = {
  reset: "new",
  memory: "facts",
  integrations: "plugins",
};
export function parseCommand(text: string) {
  const value = text.trim();
  if (!value.startsWith("/") || value.startsWith("//")) return null;
  const [, raw = "", args = ""] =
    /^\/(\S*)(?:\s+([\s\S]*))?$/.exec(value) || [];
  const name = ALIASES[raw.toLowerCase()] || raw.toLowerCase();
  return {
    name,
    args: args.trim(),
    command: COMMANDS.find((c) => c.name === name),
  };
}
/** // sends a literal leading slash instead of an operator command. */
export const messageText = (text: string) =>
  text.trimStart().startsWith("//") ? text.trimStart().slice(1) : text;
export function suggestions(draft: string) {
  const value = draft.trimStart();
  if (!/^\/[^\s/]*$/.test(value)) return [];
  return COMMANDS.filter((c) =>
    c.name.startsWith(value.slice(1).toLowerCase()),
  );
}
export const LEGACY_GAPS: Record<string, string> = {
  undo: "Undo is not connected yet. Editing a message sends a new turn; it does not rewind context or undo tool effects.",
  retry:
    "Retry with conversation rewind is not connected yet. You can edit and resend a message as a new turn.",
  download:
    "Model downloads are not connected yet. /models lists discovered local models.",
  instance:
    "Live instance switching is not connected. Conversations share this robot’s primary agent.",
  instances:
    "Live instance switching is not connected. Use /sessions for saved conversations.",
  runtime: "Use /model for the existing provider and model controls.",
  factoryreset:
    "Factory reset is not available in chat. Use Settings → Data & storage to review your data.",
  shutdown:
    "Use Quit Jaeger AI in the native menu to shut down the desktop.",
  quit: "Use the native menu to quit, or close this window.",
  reboot: "Use This robot → Software & runtime to restart the agent.",
};
