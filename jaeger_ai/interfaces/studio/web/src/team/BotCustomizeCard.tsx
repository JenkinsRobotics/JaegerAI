import { useState } from "react";
import {
  teamApi,
  type AcpAgentInfo,
  type BotProfile,
  type ModelOption,
} from "./teamApi";

const OMLX_QWEN4_PRESET = "omlx:mlx-community/Qwen4-35B-A3B-oQ3e-mtp";

function botBackendLabel(bot: BotProfile): string {
  if (bot.backend === "acp") {
    return `ACP · ${bot.acp_agent || "auto"}`;
  }
  const ov = (bot.model_override || "").trim();
  if (!ov) return "Default model";
  if (ov.startsWith("omlx:")) return `oMLX · ${ov.slice(5).split("/").pop() || ov}`;
  if (ov.startsWith("ollama:")) return `Ollama · ${ov.slice(7)}`;
  return ov;
}

export function BotCustomizeCard({
  bots,
  acpAgents,
  models,
  busy,
  onBusy,
  onReload,
  onError,
  onOpenBot,
}: {
  bots: BotProfile[];
  acpAgents: AcpAgentInfo[];
  models: ModelOption[];
  busy: boolean;
  onBusy: (next: boolean) => void;
  onReload: () => Promise<void>;
  onError: (msg: string) => void;
  onOpenBot?: (botId: string) => void;
}) {
  const [editing, setEditing] = useState(false);
  const [botId, setBotId] = useState("");
  const [name, setName] = useState("");
  const [specialty, setSpecialty] = useState("");
  const [instructions, setInstructions] = useState("");
  const [backend, setBackend] = useState<"jaeger_loop" | "acp">("jaeger_loop");
  const [modelOverride, setModelOverride] = useState("");
  const [acpAgent, setAcpAgent] = useState("gemini");
  const [useWorktree, setUseWorktree] = useState(true);
  const [approvalLevel, setApprovalLevel] = useState("full_access");
  const [enabled, setEnabled] = useState(true);

  const [handoffOpen, setHandoffOpen] = useState(false);
  const [handoffSrc, setHandoffSrc] = useState("chief");
  const [handoffDst, setHandoffDst] = useState("");
  const [handoffText, setHandoffText] = useState("");
  const [handoffMaxHops, setHandoffMaxHops] = useState(3);
  const [handoffNotice, setHandoffNotice] = useState("");

  const startNewBot = () => {
    setBotId("");
    setName("");
    setSpecialty("");
    setInstructions("");
    setBackend("jaeger_loop");
    setModelOverride("");
    setAcpAgent("gemini");
    setUseWorktree(true);
    setApprovalLevel("full_access");
    setEnabled(true);
    setEditing(true);
    setHandoffOpen(false);
  };

  const startEditBot = (bot: BotProfile) => {
    setBotId(bot.bot_id);
    setName(bot.name);
    setSpecialty(bot.specialty || bot.role || "");
    setInstructions(bot.instructions || "");
    setBackend(bot.backend === "acp" ? "acp" : "jaeger_loop");
    setModelOverride(bot.model_override || "");
    setAcpAgent(bot.acp_agent || "gemini");
    setUseWorktree(bot.use_worktree !== false);
    setApprovalLevel(bot.approval_level || "full_access");
    setEnabled(bot.enabled !== false);
    setEditing(true);
    setHandoffOpen(false);
  };

  const handleSaveBot = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!name.trim()) return;
    onBusy(true);
    onError("");
    try {
      await teamApi.saveBot({
        bot_id: botId.trim() || undefined,
        name: name.trim(),
        specialty: specialty.trim() || name.trim(),
        instructions: instructions.trim(),
        backend,
        model_override: backend === "jaeger_loop" ? modelOverride.trim() : "",
        acp_agent: backend === "acp" ? acpAgent.trim() : "",
        use_worktree: backend === "acp" ? useWorktree : true,
        approval_level: approvalLevel,
        enabled,
      });
      setEditing(false);
      await onReload();
    } catch (err) {
      onError((err as Error).message);
    } finally {
      onBusy(false);
    }
  };

  const handleDeleteBot = async (id: string) => {
    onBusy(true);
    onError("");
    try {
      await teamApi.deleteBot(id);
      await onReload();
    } catch (err) {
      onError((err as Error).message);
    } finally {
      onBusy(false);
    }
  };

  const handleHandoff = async (e: React.FormEvent) => {
    e.preventDefault();
    const target = handoffDst || bots.find((b) => b.enabled !== false)?.bot_id || "";
    if (!target || !handoffText.trim()) return;
    onBusy(true);
    onError("");
    setHandoffNotice("");
    try {
      const res = await teamApi.sendBotMessage({
        source_bot_id: handoffSrc || "chief",
        target_bot_id: target,
        text: handoffText.trim(),
        max_hops: handoffMaxHops,
        wait: false,
      });
      const chain = (res.hop_chain || []).join(" → ");
      setHandoffNotice(`Dispatched to @${target} (${res.backend || "jaeger_loop"}${chain ? ` · ${chain}` : ""}).`);
      setHandoffText("");
    } catch (err) {
      onError((err as Error).message);
    } finally {
      onBusy(false);
    }
  };

  const acpOptions = Array.from(
    new Set(["gemini", "codex", ...acpAgents.map((a) => a.agent_id).filter(Boolean)]),
  );
  const modelOptions: ModelOption[] = [
    { id: OMLX_QWEN4_PRESET, label: "oMLX · Qwen4-35B-A3B-oQ3e-mtp (32 GB Mac preset)", provider: "omlx_local" },
    ...models.filter((m) => m.id && m.id !== OMLX_QWEN4_PRESET),
  ];

  return (
    <div className="jg-team-card" aria-label="Specialist bots and model routing">
      <div className="jg-room-msg-head">
        <div>
          <h3>Specialist Bots &amp; Model Routing ({bots.length})</h3>
          <small className="dim">
            Pin any bot to a local oMLX/Ollama model or an external ACP coding CLI (Gemini / Codex).
          </small>
        </div>
        <div className="jg-team-actions">
          <button type="button" className="jg-team-btn primary" disabled={busy} onClick={editing ? () => setEditing(false) : startNewBot}>
            {editing ? "Close Editor" : "+ New Specialist Bot"}
          </button>
          <button
            type="button"
            className="jg-team-btn"
            disabled={busy || bots.length === 0}
            onClick={() => {
              setHandoffOpen((v) => !v);
              setEditing(false);
              if (!handoffDst && bots[0]) setHandoffDst(bots[0].bot_id);
            }}
          >
            {handoffOpen ? "Close Handoff" : "Bot Handoff"}
          </button>
        </div>
      </div>

      {handoffNotice ? <div className="jg-room-quote" role="status">{handoffNotice}</div> : null}

      {editing && (
        <form className="jg-team-form" aria-label="Specialist bot form" onSubmit={(e) => void handleSaveBot(e)}>
          <div className="jg-team-actions">
            <input
              aria-label="Bot display name"
              placeholder="Display name (e.g. Local Qwen4 or Codex)"
              value={name}
              onChange={(e) => setName(e.target.value)}
              required
            />
            <input
              aria-label="Bot ID"
              placeholder="Bot ID slug (optional, e.g. local_qwen4)"
              value={botId}
              onChange={(e) => setBotId(e.target.value)}
            />
          </div>
          <input
            aria-label="Bot specialty"
            placeholder="Specialty (e.g. Local 35B MoE research or isolated code fixes)"
            value={specialty}
            onChange={(e) => setSpecialty(e.target.value)}
            required
          />
          <div className="jg-team-actions">
            <select
              aria-label="Bot execution backend"
              value={backend}
              onChange={(e) => setBackend(e.target.value === "acp" ? "acp" : "jaeger_loop")}
            >
              <option value="jaeger_loop">Jaeger Loop (Local oMLX / Ollama / Cloud)</option>
              <option value="acp">External ACP CLI (Gemini / Codex)</option>
            </select>
            <select
              aria-label="Bot approval level"
              value={approvalLevel}
              onChange={(e) => setApprovalLevel(e.target.value)}
            >
              <option value="full_access">Full Access</option>
              <option value="workspace_sandbox">Workspace Sandbox</option>
              <option value="read_only">Read Only</option>
            </select>
          </div>

          {backend === "jaeger_loop" ? (
            <div className="jg-team-actions">
              <input
                aria-label="Bot model override"
                list="jaeger-bot-model-options"
                placeholder="Model override (blank = default, or omlx:mlx-community/Qwen4-35B-A3B-oQ3e-mtp)"
                value={modelOverride}
                onChange={(e) => setModelOverride(e.target.value)}
              />
              <datalist id="jaeger-bot-model-options">
                {modelOptions.map((m) => (
                  <option key={m.id} value={m.id}>{m.label}</option>
                ))}
              </datalist>
              <button
                type="button"
                className="jg-rx-chip"
                onClick={() => setModelOverride(OMLX_QWEN4_PRESET)}
              >
                Use Qwen4-35B oMLX
              </button>
              {modelOverride ? (
                <button type="button" className="jg-rx-chip" onClick={() => setModelOverride("")}>
                  Clear
                </button>
              ) : null}
            </div>
          ) : (
            <div className="jg-team-actions">
              <select
                aria-label="ACP agent CLI"
                value={acpAgent}
                onChange={(e) => setAcpAgent(e.target.value)}
              >
                {acpOptions.map((id) => (
                  <option key={id} value={id}>{id}</option>
                ))}
              </select>
              <label className="jg-rx-chip">
                <input
                  type="checkbox"
                  checked={useWorktree}
                  onChange={(e) => setUseWorktree(e.target.checked)}
                />{" "}
                Isolate git worktree (fail-closed)
              </label>
            </div>
          )}

          <textarea
            aria-label="Bot instructions"
            rows={2}
            placeholder="Role instructions (optional)"
            value={instructions}
            onChange={(e) => setInstructions(e.target.value)}
          />
          <div className="jg-team-actions">
            <label className="jg-rx-chip">
              <input type="checkbox" checked={enabled} onChange={(e) => setEnabled(e.target.checked)} /> Enabled
            </label>
            <button type="submit" className="jg-team-btn primary" disabled={busy}>
              {botId ? `Update @${botId}` : "Save Bot"}
            </button>
          </div>
        </form>
      )}

      {handoffOpen && (
        <form className="jg-team-form" aria-label="Bot handoff form" onSubmit={(e) => void handleHandoff(e)}>
          <div className="jg-team-actions">
            <select aria-label="From bot" value={handoffSrc} onChange={(e) => setHandoffSrc(e.target.value)}>
              <option value="chief">@chief</option>
              {bots.map((b) => (
                <option key={b.bot_id} value={b.bot_id}>@{b.bot_id}</option>
              ))}
            </select>
            <select aria-label="To bot" value={handoffDst} onChange={(e) => setHandoffDst(e.target.value)}>
              {bots.filter((b) => b.enabled !== false).map((b) => (
                <option key={b.bot_id} value={b.bot_id}>@{b.bot_id} ({botBackendLabel(b)})</option>
              ))}
            </select>
            <input
              type="number"
              min={1}
              max={6}
              aria-label="Max hops"
              value={handoffMaxHops}
              onChange={(e) => setHandoffMaxHops(Math.max(1, Math.min(6, Number(e.target.value) || 3)))}
            />
          </div>
          <textarea
            aria-label="Handoff message"
            rows={2}
            placeholder="Message or task to hand off (hop-capped & cycle-checked)…"
            value={handoffText}
            onChange={(e) => setHandoffText(e.target.value)}
            required
          />
          <button type="submit" className="jg-team-btn primary" disabled={busy}>
            Send Hop-Capped Handoff
          </button>
        </form>
      )}

      {bots.length === 0 ? (
        <p className="dim">No specialist bots loaded yet.</p>
      ) : (
        bots.map((bot) => (
          <div key={bot.bot_id} className="jg-room-msg">
            <div className="jg-room-msg-head">
              <strong>
                {bot.name} · @{bot.bot_id}
              </strong>
              <div className="jg-team-actions">
                <span className={`jg-team-pill ${bot.enabled === false ? "warn" : "ok"}`}>
                  {bot.enabled === false ? "Disabled" : botBackendLabel(bot)}
                </span>
                {onOpenBot && bot.enabled !== false ? (
                  <button type="button" className="jg-rx-chip" onClick={() => onOpenBot(bot.bot_id)}>
                    Chat
                  </button>
                ) : null}
                <button type="button" className="jg-rx-chip" disabled={busy} onClick={() => startEditBot(bot)}>
                  Edit
                </button>
                {!bot.is_chief ? (
                  <button type="button" className="jg-rx-chip" disabled={busy} onClick={() => void handleDeleteBot(bot.bot_id)}>
                    Delete
                  </button>
                ) : null}
              </div>
            </div>
            <small>
              {bot.specialty || bot.role}
              {bot.backend === "acp" ? ` · worktree=${bot.use_worktree !== false ? "isolated" : "shared"}` : ""}
              {bot.approval_level ? ` · ${bot.approval_level}` : ""}
            </small>
          </div>
        ))
      )}
    </div>
  );
}
