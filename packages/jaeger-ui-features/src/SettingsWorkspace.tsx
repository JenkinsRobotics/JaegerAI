import { useState, type ReactNode } from "react";
import {
  Activity,
  Bell,
  Box,
  Cable,
  ChevronDown,
  CircleUserRound,
  Cpu,
  Download,
  Gauge,
  Laptop,
  ListFilter,
  Mic,
  PanelTop,
  Search,
  Settings,
  Shield,
  Sun,
} from "lucide-react";
import { BrowserSettings } from "./BrowserSettings";
import {
  AgentImporterSettings,
  AutonomyGovernorSettings,
  PermissionsSafetySettings,
  ProfileIdentitySettings,
  RemoteDevicesSettings,
  SystemHealthSettings,
} from "./GatewaySettingsPages";
import { GeneralSettings, NotificationSettings } from "./PersonalSettings";
import { AppearanceSettings, VoiceSettings } from "./PreferencePages";
import "./settings.css";

const core = [
  ["General", Settings, "composer predictions shortcut wake notifications alerts sound licenses runtime"],
  ["Appearance", Sun, "theme light dark contrast colors accent background foreground font"],
  ["Profile & Identity", CircleUserRound, "owner name ai name personality mission voice prompt identity.json"],
] as const;

const safety = [
  ["Permissions & Safety", Shield, "approval mode sandbox full access plan build direct chat owner autonomy folder grants estop emergency stop"],
  ["Autonomy & Governor", Gauge, "initiative schedule cooldown quiet hours active hours idle life minecraft 32gb ram memory governor"],
] as const;

const modelsAndBody = [
  ["Models & JEV", Cpu, "provider ollama cloud openrouter anthropic openai gemini pull cost benchmark tester jev router fallback"],
  ["Voice & Droid", Mic, "microphone speaker tts language droid camera auto park reflex wake sleep privacy"],
  ["Avatar", Box, "vrm glb portrait viseme kokoro"],
] as const;

const system = [
  ["Browser & Vault", PanelTop, "supervised browser grant url stop passwords encrypted vault"],
  ["Remote Devices", Laptop, "ssh tailscale rack pc hosts discover connect"],
  ["Notifications & Channels", Bell, "email delivery telegram discord slack imessage channels"],
  ["Connections (MCP)", Cable, "mcp tools servers aether studio rea"],
  ["Import from Agents", Download, "claude code cursor codex openhands skills importer migrate"],
  ["System Health", Activity, "health audit self heal restart gateway diagnostics memory activity history"],
] as const;

const groups = [
  { name: "Core", items: core },
  { name: "Safety & Autonomy", items: safety },
  { name: "Models & Embodiment", items: modelsAndBody },
  { name: "Connections & System", items: system },
];

export function SettingsWorkspace({
  panels,
  baseUrl,
  sessionId,
}: {
  baseUrl: string;
  sessionId: string;
  panels: Record<string, ReactNode>;
}) {
  const [selected, setSelected] = useState("General");
  const [query, setQuery] = useState("");
  const [filter, setFilter] = useState("All");
  const [filterOpen, setFilterOpen] = useState(false);
  const [navOpen, setNavOpen] = useState(false);

  const matches = groups
    .filter((g) => filter === "All" || filter === g.name)
    .map((g) => ({
      name: g.name,
      items: g.items.filter(([name, , terms]) =>
        (name + " " + terms).toLowerCase().includes(query.trim().toLowerCase()),
      ),
    }))
    .filter((g) => g.items.length);

  const active = matches.some((g) => g.items.some(([name]) => name === selected))
    ? selected
    : matches[0]?.items[0]?.[0];

  const pages: Record<string, ReactNode> = {
    General: <GeneralSettings>{panels.General}</GeneralSettings>,
    Appearance: <AppearanceSettings>{panels.Appearance}</AppearanceSettings>,
    "Profile & Identity": <ProfileIdentitySettings baseUrl={baseUrl} />,
    "Permissions & Safety": <PermissionsSafetySettings baseUrl={baseUrl} />,
    "Autonomy & Governor": <AutonomyGovernorSettings baseUrl={baseUrl} />,
    "Models & JEV": panels.Models,
    "Voice & Droid": <VoiceSettings baseUrl={baseUrl} />,
    Avatar: (
      <div className="jg-browser-settings">
        <header className="jg-browser-intro">
          <h1>Avatar</h1>
        </header>
        {panels.Avatar}
      </div>
    ),
    "Browser & Vault": <BrowserSettings baseUrl={baseUrl} sessionId={sessionId} />,
    "Remote Devices": <RemoteDevicesSettings baseUrl={baseUrl} />,
    "Notifications & Channels": <NotificationSettings baseUrl={baseUrl} />,
    "Connections (MCP)": (
      <div className="jg-browser-settings">
        <header className="jg-browser-intro">
          <h1>Connections (MCP)</h1>
        </header>
        {panels.Connections}
      </div>
    ),
    "Import from Agents": <AgentImporterSettings baseUrl={baseUrl} />,
    "System Health": <SystemHealthSettings baseUrl={baseUrl} />,
  };

  return (
    <div className="jg-settings">
      <nav className="jg-settings-nav" aria-label="Settings categories" data-expanded={navOpen}>
        <div className="jg-settings-nav-title">
          <h1>Settings</h1>
          <button
            type="button"
            className="jg-category-toggle"
            onClick={() => setNavOpen(!navOpen)}
            aria-expanded={navOpen}
          >
            {active || "Categories"} <ChevronDown size={14} />
          </button>
          <button
            type="button"
            className="jg-filter-button"
            aria-label="Filter settings categories"
            aria-expanded={filterOpen}
            onClick={() => setFilterOpen(!filterOpen)}
          >
            <ListFilter size={17} />
          </button>
        </div>
        {filterOpen && (
          <select aria-label="Category group" value={filter} onChange={(e) => setFilter(e.target.value)}>
            {["All", ...groups.map((g) => g.name)].map((g) => (
              <option key={g}>{g}</option>
            ))}
          </select>
        )}
        <label className="jg-settings-search">
          <Search size={16} />
          <input
            type="search"
            aria-label="Search settings"
            placeholder="Search real settings"
            value={query}
            onChange={(e) => {
              setQuery(e.target.value);
              setNavOpen(true);
            }}
          />
        </label>
        <div className="jg-settings-groups">
          {matches.map((g) => (
            <div key={g.name}>
              <h2>{g.name}</h2>
              {g.items.map(([name, Icon]) => (
                <button
                  type="button"
                  key={name}
                  aria-current={active === name ? "page" : undefined}
                  onClick={() => {
                    setSelected(name);
                    setNavOpen(false);
                  }}
                >
                  <Icon size={16} strokeWidth={1.65} />
                  {name}
                </button>
              ))}
            </div>
          ))}
        </div>
      </nav>
      <section className="jg-settings-detail" aria-label={active ?? "Search results"} key={active}>
        {active ? pages[active] : <p role="status">No settings match “{query}”.</p>}
      </section>
    </div>
  );
}
