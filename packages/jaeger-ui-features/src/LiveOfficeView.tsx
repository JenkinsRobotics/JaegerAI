import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { MapPin, Maximize2, X, ZoomIn, ZoomOut } from "lucide-react";
import "./office/live-office.css";
import { OfficeScene } from "./office/OfficeScene";
import { useOfficeCustomization } from "./office/OfficeCustomization";
import { useOfficeMotion, useSceneDesks } from "./office/useSceneDesks";
import { LABELS, type ActorMotion } from "./office/behavior";
import { makeFloor, orderFor, selectHandoff, type TablePosition } from "./office/floor";
import { renderStyleOf, type RenderStyle } from "./office/illustration";
import { officeActorKey } from "./office/floorActors";
import { OFFICE_THEMES, officeThemeOf, type OfficeTheme } from "./office/theme";
import { OfficeInspector } from "./office/OfficeInspector";
import { LiveOfficeTopBar } from "./office/LiveOfficeTopBar";
import { LiveOfficeTelemetry } from "./office/LiveOfficeTelemetry";
import { DESTINATION_NAMES, type OfficePayload, type RosterDesk, type SysMonSnapshot } from "./office/officeTypes";

function pollFeed<T>(path: string, report: (value: T | null) => void) {
  const controller = new AbortController();
  let timer: ReturnType<typeof setTimeout>;
  const poll = async () => {
    if (document.hidden) return;
    const value = await fetch(path, {
      signal: AbortSignal.any([controller.signal, AbortSignal.timeout(6000)]),
      cache: "no-store",
    })
      .then((response) => (response.ok ? response.json() : null))
      .catch(() => null);
    if (controller.signal.aborted) return;
    report(value);
    timer = setTimeout(poll, 3500);
  };
  const onVis = () => {
    if (!document.hidden && !controller.signal.aborted) {
      clearTimeout(timer);
      void poll();
    }
  };
  document.addEventListener("visibilitychange", onVis);
  void poll();
  return () => {
    controller.abort();
    clearTimeout(timer);
    document.removeEventListener("visibilitychange", onVis);
  };
}

export type LiveOfficeViewProps = {
  baseUrl?: string;
  onOpenChat: () => void;
  onOpenWork: () => void;
  onOpenLogs: () => void;
};

export function LiveOfficeView({ baseUrl = "", onOpenChat, onOpenWork, onOpenLogs }: LiveOfficeViewProps) {
  const api = (p: string) => `${baseUrl}${p}`;
  const [tablePosition, setTablePosition] = useState<TablePosition>(() => {
    try {
      return localStorage.getItem("jaeger.office.meeting-table") === "east" ? "east" : "center";
    } catch {
      return "center";
    }
  });
  const [renderStyle, setRenderStyle] = useState<RenderStyle>(() => {
    try {
      return renderStyleOf(localStorage.getItem("jaeger.office.render-style"));
    } catch {
      return "standard";
    }
  });
  const [theme, setTheme] = useState<OfficeTheme>(() => {
    try {
      return officeThemeOf(localStorage.getItem("jaeger.office.theme"));
    } catch {
      return "studio";
    }
  });
  const motions = useRef(new Map<string, ActorMotion>());
  const [office, setOffice] = useState<OfficePayload | null>(null);
  const [lastSeen, setLastSeen] = useState(0);
  const [motion, setMotion] = useOfficeMotion();
  const [sysmon, setSysmon] = useState<SysMonSnapshot | null>(null);
  const [selectedId, setSelectedId] = useState<string>(() => {
    try {
      return localStorage.getItem("jaeger.office.selected-agent") || "jaeger";
    } catch {
      return "jaeger";
    }
  });
  const settings = useRef<HTMLDetailsElement>(null);
  const [zoom, setZoom] = useState<number>(1);
  const [quickTaskOpen, setQuickTaskOpen] = useState<boolean>(false);
  const [quickTaskText, setQuickTaskText] = useState<string>("");
  const [quickTaskBot, setQuickTaskBot] = useState<string>("");
  const [steerText, setSteerText] = useState<string>("");
  const [answerText, setAnswerText] = useState<string>("");
  const [assignText, setAssignText] = useState<string>("");
  const [busy, setBusy] = useState<boolean>(false);
  const [stopping, setStopping] = useState(false);
  const actionVersion = useRef(0);
  const [notice, setNotice] = useState<string>("");
  const [refresh, setRefresh] = useState<number>(0);

  useEffect(
    () =>
      pollFeed<OfficePayload>(api("/v1/office/state"), (value) => {
        if (value) setOffice(value);
        setLastSeen(value ? Date.now() : 0);
      }),
    [baseUrl, refresh],
  );
  useEffect(
    () =>
      pollFeed<SysMonSnapshot>(api("/v1/system/monitor"), (value) => {
        if (value) setSysmon(value);
      }),
    [baseUrl],
  );

  const desks = useMemo<RosterDesk[]>(() => office?.rosterDesks || [], [office]);
  const { sceneDesks, connected } = useSceneDesks(desks, office?.agents, lastSeen);
  const config = useOfficeCustomization(office?.activePresetId, connected, baseUrl);
  const rosterKey = JSON.stringify(desks.map((desk) => desk.id).sort());
  const floor = useMemo(() => makeFloor(JSON.parse(rosterKey) as string[], tablePosition), [rosterKey, tablePosition]);
  const handoff = connected ? selectHandoff(sceneDesks, office?.officePresence ?? {}, Date.now() / 1000) : undefined;
  const sceneOptions = { style: renderStyle, theme, rules: config.rules, motions: motions.current, floor, handoff };

  useEffect(() => {
    const activeKeys = new Set(sceneDesks.map(officeActorKey));
    for (const key of motions.current.keys()) if (!activeKeys.has(key)) motions.current.delete(key);
  }, [sceneDesks]);

  const selected = useMemo(() => desks.find((d) => d.id === selectedId) || desks[0] || null, [desks, selectedId]);

  const selectDesk = useCallback((desk: RosterDesk) => {
    setSelectedId(desk.id);
    try {
      localStorage.setItem("jaeger.office.selected-agent", desk.id);
    } catch {
      /* storage unavailable */
    }
    setSteerText("");
    setAnswerText("");
    setAssignText("");
  }, []);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const tag = (e.target as HTMLElement | null)?.tagName;
      if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") return;
      if (e.key === "Escape") {
        if (settings.current?.open) {
          settings.current.open = false;
          settings.current.querySelector("summary")?.focus();
        }
        setQuickTaskOpen(false);
        return;
      }
      const num = Number(e.key);
      if (!e.metaKey && !e.ctrlKey && !e.altKey && num >= 1 && num <= Math.min(desks.length, 9)) {
        selectDesk(desks[num - 1]);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [desks, selectDesk]);

  const workingDesks = sceneDesks.filter((d) => ["typing", "thinking", "researching"].includes(d.sceneAction));
  const needsCount = desks.filter((d) => d.state === "needs_you").length;
  const checkBackCount = desks.filter((d) => d.state === "check_back").length;
  const upNextAll = desks.find((d) => d.id === "jaeger")?.upNext || [];

  async function runOfficeAction(
    path: string,
    payload: object,
    success: string,
    failure: string,
    onSuccess?: () => void,
    stop = false,
  ) {
    if (stopping || (busy && !stop)) return;
    const version = ++actionVersion.current;
    const setPending = stop ? setStopping : setBusy;
    setPending(true);
    setNotice("");
    try {
      const response = await fetch(api(path), {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      const result = await response.json().catch(() => ({}));
      if (version !== actionVersion.current) return;
      if (!response.ok || result.ok !== true) {
        setNotice(result.error || failure);
        return;
      }
      setNotice(success);
      onSuccess?.();
      setRefresh((n) => n + 1);
    } catch {
      if (version === actionVersion.current) setNotice(failure);
    } finally {
      setPending(false);
    }
  }

  function submitTask(title: string, forBot: string) {
    const clean = title.trim();
    if (!clean) return;
    return runOfficeAction(
      "/v1/autonomy/board/items",
      { title: clean, brief: clean, for_bot: forBot, priority: 1 },
      `Dispatched "${clean.slice(0, 56)}"${forBot ? ` to @${forBot}` : ""}.`,
      "Could not queue task.",
      () => {
        setQuickTaskText("");
        setAssignText("");
        setQuickTaskOpen(false);
      },
    );
  }

  function steerActive(kind: "steer" | "abort") {
    if (!selected?.agentId) return;
    const stop = kind === "abort";
    const message = stop ? "Stopped from Live Office" : steerText.trim();
    if (!message) return;
    return runOfficeAction(
      `/v1/autonomy/subagents/${encodeURIComponent(selected.agentId)}/message`,
      { message, kind },
      stop ? `Stop requested for ${selected.name}.` : `Sent live instruction to ${selected.name}.`,
      stop ? `Could not stop ${selected.name}.` : `Could not steer ${selected.name}.`,
      () => setSteerText((draft) => (draft === steerText ? "" : draft)),
      stop,
    );
  }

  function answerBlocked() {
    if (!selected?.boardItemId || !answerText.trim()) return;
    return runOfficeAction(
      `/v1/autonomy/board/items/${encodeURIComponent(selected.boardItemId)}/move`,
      { move: "answer", text: answerText.trim() },
      `Answer sent to ${selected.name}.`,
      `Could not answer ${selected.name}.`,
      () => setAnswerText(""),
    );
  }

  return (
    <div className="lo-shell">
      <LiveOfficeTopBar
        workingCount={workingDesks.length}
        needsCount={needsCount}
        checkBackCount={checkBackCount}
        upNextCount={upNextAll.length}
        renderStyle={renderStyle}
        setRenderStyle={setRenderStyle}
        theme={theme}
        setTheme={setTheme}
        settingsRef={settings}
        motion={motion}
        setMotion={setMotion}
        busy={busy}
        stopping={stopping}
        autonomyEnabled={office?.autonomyEnabled}
        hasOffice={Boolean(office)}
        onToggleAutonomy={() => {
          if (!office) return;
          const enabled = !office.autonomyEnabled;
          void runOfficeAction(
            "/v1/cognition/autonomy",
            { enabled },
            enabled ? "Autonomy resumed." : "Autonomy paused.",
            "Could not change autonomy.",
          );
        }}
        desks={desks}
        config={config}
        onToggleQuickTask={() => setQuickTaskOpen((v) => !v)}
      />

      {!connected && office && (
        <p className="lo-connection-note" role="status">
          Office connection lost · showing the last reported state. Scenes are paused.
        </p>
      )}
      {notice && (
        <div className="lo-toast" role="status">
          {notice}
        </div>
      )}

      {quickTaskOpen && (
        <form className="lo-quick-bar" onSubmit={(e) => { e.preventDefault(); void submitTask(quickTaskText, quickTaskBot); }}>
          <input
            autoFocus
            aria-label="New task title"
            placeholder="Describe a concrete task — dispatches immediately to a free specialist…"
            value={quickTaskText}
            onChange={(e) => setQuickTaskText(e.target.value)}
            maxLength={300}
          />
          <select aria-label="Target specialist" value={quickTaskBot} onChange={(e) => setQuickTaskBot(e.target.value)}>
            <option value="">Auto specialist</option>
            {desks.filter((d) => d.botId !== "chief").map((d) => (
              <option key={d.botId} value={d.botId}>{d.name}</option>
            ))}
          </select>
          <button type="submit" className="lo-btn primary" disabled={busy || stopping || !quickTaskText.trim()}>Dispatch</button>
          <button type="button" className="lo-icon-btn" aria-label="Close" onClick={() => setQuickTaskOpen(false)}>
            <X size={15} aria-hidden="true" />
          </button>
        </form>
      )}

      <div className="lo-main">
        <div className="lo-office-workspace">
          <div className="lo-office-stage">
            <section className="lo-widget lo-hq-widget" aria-label="Office floor plan">
              <div className="lo-widget-head">
                <div className="lo-widget-title">
                  <MapPin size={15} aria-hidden="true" />
                  <span>Office floor plan</span>
                  <span className="lo-muted-tag">
                    {theme === "observatory" ? OFFICE_THEMES[theme].label : renderStyle === "illustrated" ? "Original room art" : "Connected floor"}
                  </span>
                </div>
                {renderStyle !== "illustrated" && (
                  <label className="lo-motion">
                    Meeting table
                    <select
                      value={tablePosition}
                      onChange={(event) => {
                        const next = event.target.value === "east" ? "east" : "center";
                        setTablePosition(next);
                        try { localStorage.setItem("jaeger.office.meeting-table", next); } catch { /* ignore */ }
                      }}
                    >
                      <option value="center">Center</option>
                      <option value="east">East alcove</option>
                    </select>
                  </label>
                )}
                {renderStyle !== "illustrated" && renderStyle !== "sprites" && (
                  <div className="lo-zoom-inline">
                    <button type="button" className="lo-icon-btn" aria-label="Zoom out" onClick={() => setZoom((z) => Math.max(0.9, Number((z - 0.1).toFixed(2))))}><ZoomOut size={14} aria-hidden="true" /></button>
                    <button type="button" className="lo-zoom-label" onClick={() => setZoom(1)}>{Math.round(zoom * 100)}%</button>
                    <button type="button" className="lo-icon-btn" aria-label="Zoom in" onClick={() => setZoom((z) => Math.min(1.3, Number((z + 0.1).toFixed(2))))}><ZoomIn size={14} aria-hidden="true" /></button>
                    <button type="button" className="lo-icon-btn" aria-label="Reset zoom" onClick={() => setZoom(1)}><Maximize2 size={13} aria-hidden="true" /></button>
                  </div>
                )}
              </div>
              <div className="lo-hq-frame">
                <div className="lo-hq-stage" style={{ transform: ["standard", "pixel"].includes(renderStyle) && zoom !== 1 ? `scale(${zoom})` : undefined }}>
                  <OfficeScene
                    {...sceneOptions}
                    desks={sceneDesks}
                    mode={motion}
                    selectedId={selected?.id}
                    onSelect={(id) => { const desk = desks.find((d) => d.id === id); if (desk) selectDesk(desk); }}
                  />
                </div>
              </div>
            </section>

            <section className="lo-agents" aria-label="Office agents">
              <h2>Agents</h2>
              <div className="lo-agent-strip">
                {desks.map((desk, idx) => {
                  const sceneDesk = sceneDesks.find((item) => item.id === desk.id);
                  const action = sceneDesk?.sceneAction ?? "offline";
                  const destination =
                    connected && !["offline", "stopped"].includes(action) && sceneDesk
                      ? DESTINATION_NAMES[orderFor(floor, sceneDesk, config.rules, handoff).destination]
                      : undefined;
                  const unread = connected ? office?.officePresence?.unread?.[desk.id] : undefined;
                  return (
                    <button key={desk.id} type="button" onClick={() => selectDesk(desk)} aria-pressed={desk.id === selected?.id} className="lo-agent-choice" data-action={action}>
                      <span className="lo-agent-choice-name">
                        <span className={`lo-dot state-${desk.state}`} aria-hidden="true" />
                        <strong>{desk.name}</strong>
                        {idx < 9 && <kbd className="lo-kbd" aria-hidden="true">{idx + 1}</kbd>}
                      </span>
                      <small>{LABELS[action]}</small>
                      {(destination || unread) && <small>{[destination, unread ? `${unread} unread` : ""].filter(Boolean).join(" · ")}</small>}
                    </button>
                  );
                })}
                {!desks.length && <p className="lo-empty">Connecting to the agent roster…</p>}
              </div>
            </section>
          </div>

          <aside className="lo-inspector lo-widget" aria-label="Selected agent">
            <OfficeInspector
              selected={selected}
              sceneDesks={sceneDesks}
              renderStyle={renderStyle}
              theme={theme}
              rules={config.rules}
              motions={motions.current}
              floor={floor}
              handoff={handoff}
              motion={motion}
              busy={busy}
              stopping={stopping}
              answerText={answerText}
              setAnswerText={setAnswerText}
              steerText={steerText}
              setSteerText={setSteerText}
              assignText={assignText}
              setAssignText={setAssignText}
              onAnswerBlocked={() => void answerBlocked()}
              onSteerActive={(k) => void steerActive(k)}
              onSubmitTask={(t, b) => void submitTask(t, b)}
              onOpenChat={onOpenChat}
              onOpenWork={onOpenWork}
              onOpenLogs={onOpenLogs}
            />
          </aside>
        </div>

        <LiveOfficeTelemetry curSys={sysmon?.current} office={office} feedItems={office?.activityFeed || []} onOpenLogs={onOpenLogs} />
      </div>
    </div>
  );
}
