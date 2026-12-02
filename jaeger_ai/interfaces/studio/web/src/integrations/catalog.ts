import type { Connection } from "../types";
export type Preset = {
  id: string;
  title: string;
  description: string;
  transport: Connection["transport"];
  url?: string;
  command?: string;
  args?: string[];
  token_env?: string;
  allowed_targets?: string[];
};
export type IntegrationRow = {
  id: string;
  title: string;
  subtitle: string;
  transport: string;
  status: string;
  grants: number;
  preset?: Preset;
  index?: number;
  enabled?: boolean;
  dirty?: boolean;
};
export function rows(
  presets: Preset[],
  draft: Connection[],
  original: Connection[],
  health: Connection[],
): IntegrationRow[] {
  const configured = draft.map((c, index) => {
    const p = presets.find((p) => p.id === c.preset),
      h = health.find((h) => h.name === c.name);
    const dirty =
      JSON.stringify(c) !==
      JSON.stringify(original.find((o) => o.name === c.name));
    return {
      id: `connection:${index}`,
      title: c.name,
      subtitle: p?.title || c.url || c.command || "Custom connection",
      transport: c.transport || "streamable_http",
      status: dirty
        ? "Unsaved changes"
        : c.enabled && c.receive_messages && h?.listener
          ? h.listener.paused
            ? "Chat paused"
            : h.listener.state
          : h?.error
            ? "Connection failed"
            : h?.connected
              ? "Tested successfully"
              : "Not tested",
      grants: c.allowed_tools.length,
      index,
      enabled: c.enabled,
      dirty,
    };
  });
  return [
    ...configured,
    ...presets.map((p) => ({
      id: `preset:${p.id}`,
      title: p.title,
      subtitle: p.description,
      transport: p.transport || "streamable_http",
      status: "Available",
      grants: 0,
      preset: p,
    })),
  ];
}
export const transportName = (transport: string) =>
  (
    ({
      streamable_http: "HTTP MCP",
      stdio: "Local MCP",
      discord: "Discord bot",
      telegram: "Telegram bot",
      slack: "Slack bot",
      homeassistant: "Home Assistant",
      fal: "fal.ai",
    }) as Record<string, string>
  )[transport] || transport;
