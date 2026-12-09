import { useCallback, useEffect, useRef, useState } from "react";
import { DroidCalibrationPanel } from "./droid/DroidCalibrationPanel";
import { DroidControlDeck } from "./droid/DroidControlDeck";
import { DroidSafetyOverview, DroidTelemetryPanel } from "./droid/DroidTelemetryPanel";
import type {
  CalibrationForm,
  CalibrationPayload,
  DeckState,
  DeviceManifest,
  DroidLiveEvent,
  DroidStatusPayload,
  HiveState,
  ModState,
  PersonRecord,
  PowerState,
  SafetyStatus,
  WatchStatusPayload,
} from "./droid/types";
import { ErrorBoundary, parseSafeJson } from "./ErrorBoundary";
import { subscribeGatewayActivity } from "./gatewayStreamManager";
import { subscribeStudioEvents } from "./sharedEvents";
import { getOrCreateSlice, subscribeStore } from "./studioStreamStore";

function normalizeToolPhase(rawPhase: unknown, ok?: unknown): "started" | "completed" | "failed" {
  if (rawPhase === "start" || rawPhase === "started" || rawPhase === "running") return "started";
  if (ok === false || rawPhase === "failed" || rawPhase === "error") return "failed";
  return "completed";
}

function formatToolDetail(raw: unknown): string {
  if (raw == null || raw === "") return "";
  const str = typeof raw === "string" ? raw : JSON.stringify(raw);
  return str.slice(0, 140);
}

export function DroidPage({ onNavigate }: { onNavigate?: (page: string) => void }) {
  const [droid, setDroid] = useState<DroidStatusPayload | null>(null);
  const [watch, setWatch] = useState<WatchStatusPayload | null>(null);
  const [people, setPeople] = useState<PersonRecord[]>([]);
  const [liveObjects, setLiveObjects] = useState<Array<{ label: string; confidence: number; position?: string }>>([]);
  const [liveEvents, setLiveEvents] = useState<DroidLiveEvent[]>([]);
  const [agentPhase, setAgentPhase] = useState<string>("Idle");
  const [roomSummary, setRoomSummary] = useState<string>("");
  const [enrollName, setEnrollName] = useState("");
  const [enrollRole, setEnrollRole] = useState("owner");
  const [cal, setCal] = useState<CalibrationForm>({
    owner_name: "",
    ai_name: "Jaeger",
    voice_engine: "kokoro",
    voice_id: "default",
    architecture_mode: "co_builder",
    social_style: "warm_casual",
    candor: "balanced_direct",
    autonomy_posture: "draft_and_prep",
  });
  const [lookResult, setLookResult] = useState<string>("");
  const [notice, setNotice] = useState<string>("");
  const [busy, setBusy] = useState(false);
  const [estopNotice, setEstopNotice] = useState("");
  const [estopPending, setEstopPending] = useState(false);
  const estopRequest = useRef(false);
  const safetyRevision = useRef(0);
  const [streamTick, setStreamTick] = useState(0);
  const [safetyState, setSafetyState] = useState<SafetyStatus | null>(null);
  const [powerState, setPowerState] = useState<PowerState | null>(null);
  const [deviceManifest, setDeviceManifest] = useState<DeviceManifest | null>(null);
  const [hiveState, setHiveState] = useState<HiveState | null>(null);
  const [modState, setModState] = useState<ModState | null>(null);
  const [deckState, setDeckState] = useState<DeckState | null>(null);

  const unmountAbortRef = useRef<AbortController | null>(null);

  // Subscribe to the shared ThreadStore / gatewayStreamManager + ref-counted Studio events
  // instead of opening a second standalone EventSource to /v1/sessions/sess_jaeger_chat/events.
  useEffect(() => {
    const syncFromStore = () => {
      const slice = getOrCreateSlice("gateway-sess_jaeger_chat");
      if (slice.streaming || slice.activeTurn) {
        const lastEv = slice.feed[slice.feed.length - 1];
        const evData = lastEv?.data && typeof lastEv.data === "object" ? (lastEv.data as Record<string, unknown>) : undefined;
        if (lastEv?.event === "tool" && normalizeToolPhase(evData?.phase ?? evData?.status, evData?.ok) === "started") {
          setAgentPhase(`Running ${String(lastEv.text || "tool")}`);
        } else {
          setAgentPhase("Thinking");
        }
      } else {
        setAgentPhase("Idle");
      }
    };
    syncFromStore();
    const unsubStore = subscribeStore(syncFromStore);
    const unsubGateway = subscribeGatewayActivity((ev) => {
      const p = ev.payload;
      if (ev.type === "thinking.delta" || ev.type === "run.started") {
        setAgentPhase("Thinking");
      } else if (ev.type === "tool.started" || ev.type === "tool.completed" || ev.type === "tool.failed") {
        const toolName = String(p.tool || "tool");
        const phaseLabel = ev.type === "tool.started" ? "started" : ev.type === "tool.failed" ? "failed" : "completed";
        setAgentPhase(phaseLabel === "started" ? `Running ${toolName}` : "Reviewing");
        const detail = formatToolDetail(p.summary ?? p.output ?? p.result ?? p.error ?? p.arguments);
        setLiveEvents(prev => [{ title: `${toolName} (${phaseLabel})`, detail, ts: Date.now() }, ...prev].slice(0, 10));
      } else if (ev.type === "vision.observation") {
        setLiveEvents(prev => [{ title: "Vision identified", detail: String(p.label || "").slice(0, 160), ts: Date.now() }, ...prev].slice(0, 10));
      } else if (ev.type === "run.completed" || ev.type === "run.cancelled" || ev.type === "run.failed") {
        setAgentPhase("Idle");
      }
    });
    const unsubEvents = subscribeStudioEvents((message) => {
      const e = parseSafeJson<Record<string, any>>(message.data);
      if (!e) return;
      if (e.event === "thinking" || e.event === "user") {
        setAgentPhase("Thinking");
      } else if (e.event === "tool") {
        const toolName = String(e.text || e.tool || "tool");
        const evData = e.data && typeof e.data === "object" ? (e.data as Record<string, unknown>) : undefined;
        const phaseLabel = normalizeToolPhase(evData?.phase ?? e.phase, evData?.ok);
        setAgentPhase(phaseLabel === "started" ? `Running ${toolName}` : "Reviewing");
        const detail = formatToolDetail(evData?.detail || evData?.result || evData?.summary || evData?.arguments || e.data);
        setLiveEvents(prev => [{ title: `${toolName} (${phaseLabel})`, detail, ts: Date.now() }, ...prev].slice(0, 10));
      } else if (e.event === "vision_obs") {
        setLiveEvents(prev => [{ title: "Vision identified", detail: String(e.label || "").slice(0, 160), ts: Date.now() }, ...prev].slice(0, 10));
      } else if (e.event === "done") {
        setAgentPhase("Idle");
      }
    });
    return () => {
      unsubStore();
      unsubGateway();
      unsubEvents();
    };
  }, []);

  const refresh = useCallback(async (outerSignal?: AbortSignal) => {
    const revision = safetyRevision.current;
    const signal = outerSignal ?? unmountAbortRef.current?.signal;
    if (signal?.aborted) return;
    const refreshStatus = async <T,>(path: string, apply: (status: T) => void) => {
      const reqController = new AbortController();
      const timeoutId = window.setTimeout(() => reqController.abort(), 6000);
      const onOuterAbort = () => reqController.abort();
      signal?.addEventListener("abort", onOuterAbort, { once: true });
      try {
        const response = await fetch(path, { cache: "no-store", signal: reqController.signal });
        if (!response.ok || reqController.signal.aborted) return;
        const status = (await response.json()) as T;
        if (!reqController.signal.aborted && safetyRevision.current === revision) apply(status);
      } catch {
        // Keep the last confirmed status until this read can recover.
      } finally {
        window.clearTimeout(timeoutId);
        signal?.removeEventListener("abort", onOuterAbort);
      }
    };
    void refreshStatus<DroidStatusPayload>("/v1/droid/status", setDroid);
    void refreshStatus<SafetyStatus>("/v1/safety", setSafetyState);
    try {
      const fetchOpts: RequestInit = signal ? { cache: "no-store", signal } : { cache: "no-store" };
      const [wRes, pRes, detRes, mRes, deckRes, pwrRes, devRes, hiveRes] = await Promise.all([
        fetch("/v1/watch/status", fetchOpts),
        fetch("/v1/droid/people", fetchOpts),
        fetch("/v1/droid/detections", fetchOpts),
        fetch("/v1/system/modules", fetchOpts),
        fetch("/api/deck/state", fetchOpts),
        fetch("/v1/power", fetchOpts).catch(() => null),
        fetch("/v1/devices", fetchOpts).catch(() => null),
        fetch("/v1/hive/status", fetchOpts).catch(() => null),
      ]);
      if (signal?.aborted) return;
      if (wRes.ok) setWatch(await wRes.json());
      if (pRes.ok) {
        const pj = await pRes.json();
        setPeople(Array.isArray(pj.people) ? pj.people : []);
        if (pj.last_scan?.summary) setRoomSummary(String(pj.last_scan.summary));
      }
      if (detRes.ok) {
        const dj = await detRes.json();
        setLiveObjects(Array.isArray(dj.objects) ? dj.objects : []);
      }
      if (mRes.ok) setModState(await mRes.json());
      if (deckRes.ok) setDeckState(await deckRes.json());
      if (pwrRes?.ok) setPowerState(await pwrRes.json());
      if (devRes?.ok) setDeviceManifest(await devRes.json());
      if (hiveRes?.ok) setHiveState(await hiveRes.json());
    } catch {
      // Gateway offline or aborted on unmount
    }
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    unmountAbortRef.current = controller;
    void refresh(controller.signal);
    fetch("/v1/identity/calibration", { cache: "no-store", signal: controller.signal })
      .then(r => (r.ok ? r.json() : null))
      .then((cj: CalibrationPayload | null) => {
        if (!cj || controller.signal.aborted) return;
        const sc = cj.calibration || {};
        setCal(prev => ({
          owner_name: cj.owner_name && cj.owner_name !== "Owner" ? cj.owner_name : prev.owner_name,
          ai_name: cj.ai_name || prev.ai_name,
          voice_engine: cj.voice_engine || prev.voice_engine,
          voice_id: cj.voice_id || prev.voice_id,
          architecture_mode: sc.architecture_mode || prev.architecture_mode,
          social_style: sc.social_style || prev.social_style,
          candor: sc.candor || prev.candor,
          autonomy_posture: sc.autonomy_posture || prev.autonomy_posture,
        }));
      })
      .catch(() => undefined);
    const id = window.setInterval(() => {
      if (typeof document !== "undefined" && document.hidden) return;
      void refresh(controller.signal);
    }, 2500);
    return () => {
      controller.abort();
      if (unmountAbortRef.current === controller) unmountAbortRef.current = null;
      window.clearInterval(id);
    };
  }, [refresh]);

  const runDeckAction = async (action: string, args: Record<string, unknown> = {}, label?: string) => {
    setBusy(true);
    setNotice("");
    try {
      const res = await fetch("/api/deck/action", {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-Jaeger-Request": "1" },
        body: JSON.stringify({ action, args }),
      });
      const data = await res.json().catch(() => ({ ok: res.ok }));
      if (!res.ok || data.ok === false) setNotice(String(data.error || `${label || action} failed`));
      else if (label) setNotice(label);
      setStreamTick(t => t + 1);
      await refresh();
    } catch {
      setNotice("Droid controls could not reach the device service.");
    } finally {
      setBusy(false);
    }
  };

  const updateModules = async (payload: Record<string, unknown>, label: string) => {
    setBusy(true);
    setNotice("");
    try {
      const res = await fetch("/v1/system/modules", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      const data = await res.json().catch(() => ({ ok: res.ok }));
      if (data?.ok) {
        setModState(data);
        setNotice(`${label}: ${String(data.preset || "custom")} mode`);
      } else {
        setNotice(`${label}: ${data?.error || "failed"}`);
      }
      setStreamTick(t => t + 1);
      await refresh();
    } catch {
      setNotice(`${label}: device service unavailable.`);
    } finally {
      setBusy(false);
    }
  };

  const act = async (action: string, extra: Record<string, unknown> = {}) => {
    setBusy(true);
    setNotice("");
    try {
      const res = await fetch("/v1/droid/act", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ action, ...extra }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok || data.ok === false) setNotice(String(data.error || `Droid ${action} failed`));
      else {
        setNotice(`Droid ${action} complete.`);
        if (action === "camera_on" || action === "wake") setStreamTick(t => t + 1);
      }
      await refresh();
    } catch (err) {
      setNotice(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  };

  const lookNow = async () => {
    setBusy(true);
    setNotice("");
    try {
      const res = await fetch("/v1/droid/look", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ question: "Briefly describe what is directly visible in front of the camera right now." }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok || data.ok === false) setNotice(String(data.error || "Look failed"));
      else setLookResult(`${data.observation || ""} (${data.frame_age_ms ?? "?"} ms frame · ${data.vision_ms ?? "?"} ms vision)`);
    } catch (err) {
      setNotice(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  };

  const changeEstop = async (active: boolean) => {
    if (estopRequest.current) return;
    estopRequest.current = true;
    setEstopPending(true);
    setEstopNotice("");
    const failureMessage = active ? "Emergency stop could not be confirmed." : "E-Stop release could not be confirmed.";
    try {
      const res = await fetch("/v1/system/estop", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ active, reason: active ? "studio_droid_tab" : "studio_operator_release" }),
        signal: AbortSignal.timeout(6000),
      });
      const result: { ok?: boolean; error?: string; resources?: { estop_active?: boolean }; safety?: SafetyStatus } =
        await res.json().catch(() => ({}));
      const reportedLatch = result.resources?.estop_active ?? result.safety?.estop_engaged;
      if (!res.ok || result.ok !== true || (typeof reportedLatch === "boolean" && reportedLatch !== active)) {
        setEstopNotice(result.error || failureMessage);
        return;
      }
      safetyRevision.current++;
      setDroid(current => ({ ...current, estop_latched: active, estop_active: active }));
      setSafetyState(current => ({ ...current, ...result.safety, estop_engaged: active, armed: false }));
      setEstopNotice(active
        ? "Durable E-Stop latched (persisted across restart). Release & re-arm explicitly to resume motion."
        : "E-Stop released. Physical actuators remain DISARMED until explicitly armed.");
    } catch {
      setEstopNotice(failureMessage);
    } finally {
      estopRequest.current = false;
      setEstopPending(false);
      void refresh();
    }
  };

  const toggleArmMotion = async () => {
    if (estop || estopRequest.current) return;
    const revision = safetyRevision.current;
    setBusy(true);
    setEstopNotice("");
    const armed = Boolean(safetyState?.armed);
    try {
      const res = await fetch(armed ? "/v1/safety/disarm" : "/v1/safety/arm", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ reason: "studio_operator" }),
      });
      const data = await res.json().catch(() => ({}));
      if (safetyRevision.current === revision && !estopRequest.current) {
        setNotice(res.ok && data.ok !== false ? (armed ? "Actuators DISARMED." : "Actuators ARMED (epoch fenced).") : String(data.error || "Arm toggle failed"));
      }
      await refresh();
    } catch {
      if (safetyRevision.current === revision && !estopRequest.current) setNotice("Could not reach safety supervisor.");
    } finally {
      setBusy(false);
    }
  };

  const scanPeople = async () => {
    setBusy(true);
    try {
      const r = await fetch("/v1/droid/people/scan", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ center_on_primary: true }) });
      const j = await r.json().catch(() => ({}));
      setRoomSummary(String(j.summary || j.error || "Scanned"));
      await refresh();
    } catch {
      setRoomSummary("Room scan could not reach the device service.");
    } finally {
      setBusy(false);
    }
  };

  const enrollPerson = async () => {
    setBusy(true);
    try {
      const r = await fetch("/v1/droid/people/enroll", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name: enrollName.trim(), role: enrollRole, enroll_camera: true }),
      });
      const j = await r.json().catch(() => ({}));
      setNotice(j.ok ? `Remembered ${enrollName.trim()}` : String(j.error || "Enroll failed"));
      if (j.ok) setEnrollName("");
      await refresh();
    } catch {
      setNotice("Face enrollment could not reach the device service.");
    } finally {
      setBusy(false);
    }
  };

  const saveCalibration = async () => {
    setBusy(true);
    try {
      const r = await fetch("/v1/identity/calibration", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(cal),
      });
      const j = await r.json().catch(() => ({}));
      setNotice(j.ok ? "OS1 calibration & voice preference saved." : String(j.error || "Calibration failed"));
    } catch {
      setNotice("Calibration could not reach the device service.");
    } finally {
      setBusy(false);
    }
  };

  const awake = Boolean(droid?.awake);
  const estop = Boolean(safetyState?.estop_engaged || droid?.estop_latched || droid?.estop_active);
  const pose = droid?.pose || {};

  return (
    <ErrorBoundary label="Droid OS">
      <div style={{ padding: "20px 24px 36px", maxWidth: 1080, margin: "0 auto", display: "grid", gap: 16 }}>
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 10 }}>
          <div>
            <h2 style={{ margin: 0, fontSize: 20 }}>Droid OS &amp; Embodiment</h2>
            <p style={{ margin: "4px 0 0", opacity: 0.7, fontSize: 13 }}>
              Chassis-independent robotics runtime: local vision, headless voice, durable E-Stop, power &amp; Hive status
            </p>
          </div>
          <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
            <button type="button" disabled={busy} onClick={() => void act(awake ? "camera_off" : "camera_on")}>
              {awake ? "Privacy Park (-85°)" : "Wake Camera"}
            </button>
            <button type="button" disabled={busy} onClick={() => void lookNow()}>
              What Am I Holding?
            </button>
            <button type="button" disabled={estopPending} onClick={() => void changeEstop(true)}>
              Emergency Stop (Latch)
            </button>
            {estop ? (
              <button type="button" disabled={busy || estopPending} onClick={() => void changeEstop(false)}>
                Release E-Stop
              </button>
            ) : (
              <button type="button" disabled={busy || estopPending} onClick={() => void toggleArmMotion()}>
                {safetyState?.armed ? "Disarm Motion" : "Arm Motion"}
              </button>
            )}
            {estop ? <span role="status">Emergency stop latched</span> : null}
            <a href="#stream-deck" style={{ alignSelf: "center", fontSize: 13, display: "inline-flex", alignItems: "center", minHeight: 28, padding: "0 4px" }}>Stream Deck →</a>
            {onNavigate ? <button type="button" onClick={() => onNavigate("chat")}>Back to Chat</button> : null}
          </div>
        </div>

        <DroidSafetyOverview estop={estop} safetyState={safetyState} powerState={powerState} deviceManifest={deviceManifest} hiveState={hiveState} />
        {estopNotice && <div role="status" style={{ padding: "8px 12px", borderRadius: 8, background: "rgba(56,189,248,0.12)", fontSize: 13 }}>{estopNotice}</div>}
        {notice ? <div role="status" style={{ padding: "8px 12px", borderRadius: 8, background: "rgba(56,189,248,0.12)", fontSize: 13 }}>{notice}</div> : null}

        <DroidControlDeck busy={busy} deckState={deckState} modState={modState} onRunDeckAction={runDeckAction} onUpdateModules={updateModules} />

        <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(320px, 1fr))", gap: 16 }}>
          <DroidTelemetryPanel
            awake={awake} estop={estop} busy={busy} streamTick={streamTick} pose={pose}
            lookResult={lookResult} liveObjects={liveObjects} agentPhase={agentPhase}
            liveEvents={liveEvents} watch={watch} onAct={act}
          />
          <DroidCalibrationPanel
            busy={busy} people={people} roomSummary={roomSummary}
            enrollName={enrollName} setEnrollName={setEnrollName} enrollRole={enrollRole} setEnrollRole={setEnrollRole}
            cal={cal} setCal={setCal} onScanPeople={scanPeople} onEnrollPerson={enrollPerson} onSaveCalibration={saveCalibration}
          />
        </div>
      </div>
    </ErrorBoundary>
  );
}
