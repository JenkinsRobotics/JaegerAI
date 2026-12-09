import type { DeckState, ModState } from "./types";

const AUTONOMY_LEVELS = [
  { lvl: 1, name: "L1 Passive" },
  { lvl: 2, name: "L2 Assist" },
  { lvl: 3, name: "L3 Co-Pilot" },
  { lvl: 4, name: "L4 Idle Life" },
];

export function DroidControlDeck({
  busy,
  deckState,
  modState,
  onRunDeckAction,
  onUpdateModules,
}: {
  busy: boolean;
  deckState: DeckState | null;
  modState: ModState | null;
  onRunDeckAction: (action: string, args?: Record<string, unknown>, label?: string) => Promise<void>;
  onUpdateModules: (payload: Record<string, unknown>, label: string) => Promise<void>;
}) {
  return (
    <>
      {deckState ? (
        <section style={{ padding: 16, borderRadius: 14, border: "1px solid var(--border, rgba(255,255,255,0.12))", background: "rgba(255,255,255,0.02)", display: "grid", gap: 14 }}>
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 10 }}>
            <div style={{ display: "flex", alignItems: "center", gap: 12, flexWrap: "wrap" }}>
              <div>
                <div style={{ fontSize: 11, textTransform: "uppercase", letterSpacing: "0.08em", opacity: 0.65 }}>Autonomy Score</div>
                <div style={{ display: "flex", alignItems: "baseline", gap: 8 }}>
                  <strong style={{ fontSize: 26, lineHeight: 1.1 }}>{deckState.autonomy?.score ?? 0}</strong>
                  <span style={{ fontSize: 12, opacity: 0.75 }}>/ 100 · L{deckState.autonomy?.level ?? 0} {deckState.autonomy?.label ?? "STANDBY"}</span>
                </div>
              </div>
              <div style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
                {AUTONOMY_LEVELS.map(opt => {
                  const active = (deckState.autonomy?.level ?? 0) === opt.lvl;
                  return (
                    <button
                      key={opt.lvl}
                      type="button"
                      disabled={busy}
                      onClick={() => void onRunDeckAction("autonomy.set", { level: opt.lvl }, `Autonomy set to ${opt.name}`)}
                      style={{
                        fontSize: 12,
                        fontWeight: active ? 700 : 400,
                        borderColor: active ? "#a855f7" : undefined,
                        background: active ? "rgba(168,85,247,0.18)" : undefined,
                      }}
                    >
                      {opt.name}
                    </button>
                  );
                })}
              </div>
            </div>
            <div style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap" }}>
              {(deckState.approvals?.pending_count ?? 0) > 0 ? (
                <>
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() => void onRunDeckAction("approvals.approve_next", {}, "Approved next pending action.")}
                    style={{ borderColor: "#f59e0b", background: "rgba(245,158,11,0.18)", fontWeight: 600 }}
                  >
                    Approve ({deckState.approvals?.pending_count})
                  </button>
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() => void onRunDeckAction("approvals.deny_next", {}, "Denied next pending action.")}
                  >
                    Deny
                  </button>
                </>
              ) : (
                <span style={{ fontSize: 12, opacity: 0.65 }}>Approvals: Clear (0)</span>
              )}
              <button
                type="button"
                disabled={busy}
                onClick={() => void onRunDeckAction(deckState.droid_awake ? "droid.sleep_mode" : "droid.wake_ritual", {}, deckState.droid_awake ? "Droid entering Standby…" : "Waking Droid…")}
              >
                {deckState.droid_awake ? "Sleep (Standby)" : "Wake Droid"}
              </button>
            </div>
          </div>

          <div style={{ display: "grid", gap: 8 }}>
            <div style={{ fontSize: 11, textTransform: "uppercase", letterSpacing: "0.08em", opacity: 0.65 }}>
              Sensory Inputs to Droid (Synced 1:1 with Stream Deck)
            </div>
            <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
              <button
                type="button"
                disabled={busy}
                onClick={() => void onRunDeckAction("duplex.toggle", {}, "Toggled Mic input")}
                style={{
                  borderColor: deckState.host_duplex_running ? "#06b6d4" : undefined,
                  background: deckState.host_duplex_running ? "rgba(6,182,212,0.16)" : undefined,
                }}
              >
                Mic: <b>{deckState.host_duplex_running ? "LISTEN" : "MUTED"}</b>
              </button>
              <button
                type="button"
                disabled={busy}
                onClick={() => void onRunDeckAction("droid.eyes_cycle", {}, "Cycled Eyes (Camera + Gimbal)")}
                style={{
                  borderColor: deckState.eyes_mode && deckState.eyes_mode !== "parked" ? "#10b981" : undefined,
                  background: deckState.eyes_mode && deckState.eyes_mode !== "parked" ? "rgba(16,185,129,0.16)" : undefined,
                }}
              >
                Eyes (Cam + Gimbal): <b>{String(deckState.eyes_mode || "parked").toUpperCase()}</b>
              </button>
              <button
                type="button"
                disabled={busy}
                onClick={() => void onRunDeckAction("droid.live_vision_toggle", {}, "Toggled Gemma Vision")}
                style={{
                  borderColor: deckState.live_vision_running ? "#a855f7" : undefined,
                  background: deckState.live_vision_running ? "rgba(168,85,247,0.16)" : undefined,
                }}
              >
                Vision: <b>{deckState.live_vision_running ? "ON" : "OFF"}</b>
              </button>
              <button
                type="button"
                disabled={busy}
                onClick={() => void onRunDeckAction("screen.toggle", {}, "Toggled Screen input")}
                style={{
                  borderColor: deckState.screen_input_enabled ? "#38bdf8" : undefined,
                  background: deckState.screen_input_enabled ? "rgba(56,189,248,0.16)" : undefined,
                }}
              >
                Screen: <b>{deckState.screen_input_enabled ? "LIVE" : "OFF"}</b>
              </button>
              <button
                type="button"
                disabled={busy}
                onClick={() => void onRunDeckAction("watch.toggle", {}, "Toggled Watch-Along")}
                style={{
                  borderColor: deckState.watch_live?.running ? "#ec4899" : undefined,
                  background: deckState.watch_live?.running ? "rgba(236,72,153,0.16)" : undefined,
                }}
              >
                Watch-Along: <b>{deckState.watch_live?.running ? "LIVE" : "OFF"}</b>
              </button>
              <button
                type="button"
                disabled={busy}
                onClick={() => void onRunDeckAction("audio.output_toggle", {}, "Switched media audio output")}
                title="Voice output stays on the configured host speaker; this switches browser/media output"
              >
                Media Audio: <b>{deckState.audio_output?.default_name || deckState.audio_output?.short_label || "Monitor"}</b>
              </button>
              <button
                type="button"
                disabled={busy}
                onClick={() => void onRunDeckAction("droid.headlights_toggle", {}, "Toggled Aux Light")}
                style={{
                  borderColor: deckState.headlights?.lit ? "#fbbf24" : undefined,
                  background: deckState.headlights?.lit ? "rgba(251,191,36,0.16)" : undefined,
                }}
              >
                Aux Light: <b>{deckState.headlights?.lit ? "ON" : "OFF"}</b>
              </button>
            </div>
          </div>
        </section>
      ) : null}

      {modState?.modules ? (
        <section style={{ padding: 14, borderRadius: 12, border: "1px solid var(--border, rgba(255,255,255,0.12))", display: "grid", gap: 10 }}>
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 8 }}>
            <strong>Inputs &amp; Interfaces (Hot Toggles)</strong>
            <div style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
              {(modState.presets || []).map(p => (
                <button
                  key={p.id}
                  type="button"
                  disabled={busy}
                  title={p.description}
                  onClick={() => void onUpdateModules({ preset: p.id }, `Preset ${p.label}`)}
                  style={{
                    fontWeight: modState.preset === p.id ? 700 : 400,
                    borderColor: modState.preset === p.id ? "#34d399" : undefined,
                  }}
                >
                  {p.label}
                </button>
              ))}
            </div>
          </div>
          <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
            {Object.values(modState.modules).map(mod => (
              <button
                key={mod.id}
                type="button"
                disabled={busy}
                title={mod.description}
                onClick={() => void onUpdateModules({ module: mod.id, enabled: !mod.enabled }, mod.label)}
                style={{
                  fontSize: 12,
                  borderColor: mod.enabled ? "rgba(52,211,153,0.45)" : undefined,
                  background: mod.enabled ? "rgba(52,211,153,0.12)" : undefined,
                }}
              >
                {mod.label}: <b>{mod.enabled ? "ON" : "OFF"}</b>
              </button>
            ))}
          </div>
        </section>
      ) : null}
    </>
  );
}
