import type { AgentSettings, Tool } from "../types";

export type AccessFilter =
  "all" | "read" | "write" | "external" | "hardware" | "unclassified";
export const category = (tool: Tool) =>
  tool.display_category ||
  (tool.category !== "general" && tool.category) ||
  "Other tools";
export const accessLabel = (tool: Tool) =>
  ({
    read: "Read only",
    write: "Local changes",
    external: "External action",
    hardware: "Hardware action",
  })[tool.side_effect] || "Unspecified access";

export function blockedReason(tool: Tool, settings: AgentSettings) {
  if (!settings.tools_enabled) return "Agentic tools are turned off.";
  if (settings.read_only_tools && tool.side_effect !== "read")
    return "Blocked by read-only tool admission.";
  return "";
}

export function toolState(tool: Tool, settings: AgentSettings) {
  if (!tool.available) return "Unavailable";
  return blockedReason(tool, settings) ||
    settings.disabled_tools.includes(tool.name)
    ? "Disabled"
    : "Enabled";
}
