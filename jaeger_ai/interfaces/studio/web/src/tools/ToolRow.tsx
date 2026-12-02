import type { AgentSettings, Tool } from "../types";
import { Toggle } from "../operator-pages/controls";
import { accessLabel, blockedReason, toolState } from "./catalog";

export function ToolRow({
  tool,
  settings,
  change,
}: {
  tool: Tool;
  settings: AgentSettings;
  change: (enabled: boolean) => void;
}) {
  const blocked = blockedReason(tool, settings);
  const state = toolState(tool, settings);
  return (
    <li className="tool-row">
      <details>
        <summary>
          <code>{tool.name}</code>
          {tool.category && tool.category !== "general" && (
            <span className="tool-source">{tool.category}</span>
          )}
          <span className="tool-access">{accessLabel(tool)}</span>
          {state !== "Enabled" && <span className="tool-state">{state}</span>}
        </summary>
        <div className="tool-description">
          <p>{tool.description || "No description provided."}</p>
          <dl>
            <div>
              <dt>Permission tier</dt>
              <dd>{tool.permission || "Not declared by this tool"}</dd>
            </div>
            <div>
              <dt>Toolset</dt>
              <dd>{tool.category || "general"}</dd>
            </div>
          </dl>
          {tool.side_effect !== "read" &&
            !["write", "external", "hardware"].includes(tool.side_effect) && (
              <p>
                Access is not classified by this tool. It is excluded when
                read-only admission is on.
              </p>
            )}
          {blocked && (
            <p>{blocked} Your individual tool preference is retained.</p>
          )}
          {!tool.available && (
            <p>
              This tool’s dependencies or connection are unavailable. Its switch
              saves your preference for when it becomes available.
            </p>
          )}
        </div>
      </details>
      <div className="tool-switch" title={blocked || `Enable ${tool.name}`}>
        <Toggle
          label={`Enable ${tool.name}`}
          disabled={Boolean(blocked)}
          checked={!blocked && !settings.disabled_tools.includes(tool.name)}
          onChange={change}
        />
      </div>
    </li>
  );
}
