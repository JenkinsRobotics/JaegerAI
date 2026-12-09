import { useCallback, useEffect, useRef, useState } from "react";
import type { AvatarRecord } from "./avatarUpload";
import {
  APPROVAL_MODES,
  type ApprovalModeId,
  type CognitionSnapshot,
  type DroidDevices,
  type DroidPose,
  type GatewayRuntimeSnapshot,
  type ResourceSnapshot,
} from "./SessionControllersTypes";

export {
  APPROVAL_MODES,
  type ApprovalModeId,
  type CognitionSnapshot,
  type DroidDevices,
  type DroidPose,
  type GatewayRuntimeSnapshot,
  type ResourceSnapshot,
};

export async function fetchJsonSafe(url: string, signal?: AbortSignal): Promise<Record<string, any>> {
  try {
    const r = await fetch(url, signal ? { signal } : undefined);
    if (!r.ok) return {};
    return (await r.json()) as Record<string, any>;
  } catch {
    return {};
  }
}

export function useSystemAndDroidControllers({
  baseUrl,
  isEmbeddedNonChat,
  isDroidView,
}: {
  baseUrl: string;
  isEmbeddedNonChat: boolean;
  isDroidView: boolean;
}) {
  const [health, setHealth] = useState<GatewayRuntimeSnapshot>({});
  const [approvalMode, setApprovalMode] = useState<ApprovalModeId>("workspace_sandbox");
  const [approvalModeBusy, setApprovalModeBusy] = useState(false);
  const [approvalModeError, setApprovalModeError] = useState("");
  const [resources, setResources] = useState<ResourceSnapshot>({});
  const resourceCommands = useRef(new Set<"idle_life_enabled" | "estop_active">());
  const resourceRevision = useRef(0);
  const [idleLifeBusy, setIdleLifeBusy] = useState(false);
  const [estopBusy, setEstopBusy] = useState(false);
  const [resourceFeedback, setResourceFeedback] = useState<Partial<Record<
    "idle_life_enabled" | "estop_active", { text: string; error?: boolean }
  >>>({});
  const [cognition, setCognition] = useState<CognitionSnapshot>({});
  const [avatarRec, setAvatarRec] = useState<AvatarRecord>({});

  const [droidDevices, setDroidDevices] = useState<DroidDevices>({});
  const [droidPose, setDroidPose] = useState<DroidPose>({});
  const [droidSleeping, setDroidSleeping] = useState(false);
  const [droidVoiceEnrolled, setDroidVoiceEnrolled] = useState<boolean | null>(null);
  const [droidAutoPark, setDroidAutoPark] = useState<{ enabled: boolean; idle_park_s: number }>({
    enabled: true,
    idle_park_s: 600,
  });
  const [droidCameraState, setDroidCameraState] = useState("ready");
  const [droidStatusMsg, setDroidStatusMsg] = useState("");
  const [droidBusy, setDroidBusy] = useState(false);
  const [droidPreview, setDroidPreview] = useState(false);
  const droidEpochRef = useRef(0);
  const pollHashesRef = useRef({ health: "", resources: "", cognition: "", avatar: "", droid: "" });

  const refreshSystem = useCallback(async (signal?: AbortSignal) => {
    const revision = resourceRevision.current;
    const [rHealth, rRes, rCog, rAva] = await Promise.all([
      fetchJsonSafe(`${baseUrl}/health`, signal),
      fetchJsonSafe(`${baseUrl}/v1/system/resources`, signal),
      fetchJsonSafe(`${baseUrl}/v1/cognition/state`, signal),
      fetchJsonSafe(`${baseUrl}/v1/avatars/jaeger`, signal),
    ]);
    if (signal?.aborted) return;
    const hHash = JSON.stringify(rHealth);
    if (hHash !== pollHashesRef.current.health) {
      pollHashesRef.current.health = hHash;
      setHealth(rHealth);
    }
    if (
      rHealth.autonomy_mode === "ask_on_write" ||
      rHealth.autonomy_mode === "workspace_sandbox" ||
      rHealth.autonomy_mode === "full_access"
    ) {
      setApprovalMode((prev) => (prev === rHealth.autonomy_mode ? prev : rHealth.autonomy_mode));
    } else if (typeof rHealth.elevated === "boolean") {
      const derived = rHealth.elevated ? "full_access" : "workspace_sandbox";
      setApprovalMode((prev) => (prev === derived ? prev : derived));
    }
    if (rRes.resources && revision === resourceRevision.current && resourceCommands.current.size === 0) {
      const resHash = JSON.stringify(rRes.resources);
      if (resHash !== pollHashesRef.current.resources) {
        pollHashesRef.current.resources = resHash;
        setResources(rRes.resources);
      }
    }
    if (rCog.cognition) {
      const cogHash = JSON.stringify(rCog.cognition);
      if (cogHash !== pollHashesRef.current.cognition) {
        pollHashesRef.current.cognition = cogHash;
        setCognition(rCog.cognition);
      }
    }
    if (rAva.avatar) {
      const avaHash = JSON.stringify(rAva);
      if (avaHash !== pollHashesRef.current.avatar) {
        pollHashesRef.current.avatar = avaHash;
        setAvatarRec(rAva as AvatarRecord);
      }
    }
  }, [baseUrl]);

  useEffect(() => {
    const controller = new AbortController();
    void refreshSystem(controller.signal);
    if (isEmbeddedNonChat) {
      return () => {
        controller.abort();
      };
    }
    const id = window.setInterval(() => {
      if (!document.hidden) void refreshSystem(controller.signal);
    }, 12000);
    const onVisibility = () => {
      if (!document.hidden) void refreshSystem(controller.signal);
    };
    document.addEventListener("visibilitychange", onVisibility);
    return () => {
      controller.abort();
      window.clearInterval(id);
      document.removeEventListener("visibilitychange", onVisibility);
    };
  }, [isEmbeddedNonChat, refreshSystem]);

  const applyDroidSnapshot = useCallback((d: Record<string, any>) => {
    if (!d || typeof d !== "object") return;
    const droidHash = JSON.stringify(d);
    if (droidHash === pollHashesRef.current.droid) return;
    pollHashesRef.current.droid = droidHash;
    if (d.devices) setDroidDevices(d.devices);
    if (d.pose) setDroidPose(d.pose);
    if (typeof d.sleeping === "boolean") {
      setDroidSleeping(d.sleeping);
      if (d.sleeping) setDroidPreview(false);
    } else if (typeof d.awake === "boolean") {
      const asleep = !d.awake;
      setDroidSleeping(asleep);
      if (asleep) setDroidPreview(false);
    }
    if (typeof d.camera === "string" && d.camera) {
      setDroidCameraState(d.camera);
      if (d.camera === "parked") setDroidPreview(false);
    }
    if (typeof d.voice_enrolled === "boolean") setDroidVoiceEnrolled(d.voice_enrolled);
    if (d.reflex && typeof d.reflex === "object") {
      setDroidAutoPark({
        enabled: Boolean(d.reflex.auto_park_enabled),
        idle_park_s: Number(d.reflex.idle_park_s || 600),
      });
    }
    if (typeof d.estop_active === "boolean" && !resourceCommands.current.has("estop_active")) {
      setResources((prev) => (prev.estop_active === d.estop_active ? prev : { ...prev, estop_active: d.estop_active }));
    }
  }, []);

  useEffect(() => {
    if (!isDroidView) return;
    const controller = new AbortController();
    const pollDroidStatus = async () => {
      if (document.hidden || controller.signal.aborted) return;
      const epoch = droidEpochRef.current;
      const d = await fetchJsonSafe(`${baseUrl}/v1/droid/status`, controller.signal);
      if (!controller.signal.aborted && epoch === droidEpochRef.current && d.ok !== false && Object.keys(d).length > 0) {
        applyDroidSnapshot(d);
      }
    };
    void pollDroidStatus();
    const id = window.setInterval(() => void pollDroidStatus(), 2500);
    const onVisibility = () => { if (!document.hidden) void pollDroidStatus(); };
    document.addEventListener("visibilitychange", onVisibility);
    return () => {
      controller.abort();
      window.clearInterval(id);
      document.removeEventListener("visibilitychange", onVisibility);
    };
  }, [isDroidView, baseUrl, applyDroidSnapshot]);

  useEffect(() => {
    if (!isDroidView || resources.estop_active || droidSleeping) setDroidPreview(false);
  }, [isDroidView, resources.estop_active, droidSleeping]);

  const wakeDroid = async (): Promise<boolean> => {
    const epoch = ++droidEpochRef.current;
    setDroidBusy(true);
    setDroidStatusMsg("Waking Droid…");
    try {
      const r = await fetch(`${baseUrl}/v1/droid/wake`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ reason: "ui_operator" }),
      });
      const d = await r.json().catch(() => ({}));
      if (epoch !== droidEpochRef.current) return false;
      applyDroidSnapshot(d);
      if (r.ok && d.ok !== false) {
        setDroidSleeping(false);
        if (!d.camera) setDroidCameraState("ready");
        setDroidStatusMsg(
          d.hardware_dispatched === false
            ? "Droid awake (no gimbal hardware response)."
            : "Droid awake — camera centered.",
        );
        return true;
      }
      setDroidStatusMsg(d.error || (r.status === 409 ? "Wake blocked while E-Stop is active." : "Could not wake Droid."));
      return false;
    } catch {
      setDroidStatusMsg("Could not reach the Droid wake endpoint.");
      return false;
    } finally {
      setDroidBusy(false);
    }
  };

  const sleepDroid = async (): Promise<boolean> => {
    const epoch = ++droidEpochRef.current;
    setDroidBusy(true);
    setDroidPreview(false);
    setDroidStatusMsg("Parking camera and putting Droid to sleep…");
    try {
      const r = await fetch(`${baseUrl}/v1/droid/sleep`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ reason: "ui_operator" }),
      });
      const d = await r.json().catch(() => ({}));
      if (epoch !== droidEpochRef.current) return false;
      applyDroidSnapshot(d);
      if (r.ok && d.ok !== false) {
        setDroidSleeping(true);
        if (!d.camera) setDroidCameraState("parked");
        setDroidPreview(false);
        setDroidStatusMsg("Droid asleep — camera parked.");
        return true;
      }
      setDroidStatusMsg(d.error || "Could not put Droid to sleep.");
      return false;
    } catch {
      setDroidStatusMsg("Could not reach the Droid sleep endpoint.");
      return false;
    } finally {
      setDroidBusy(false);
    }
  };

  const selectApprovalMode = async (nextMode: ApprovalModeId): Promise<boolean> => {
    setApprovalModeBusy(true);
    setApprovalModeError("");
    try {
      const resp = await fetch(`${baseUrl}/v1/execution-mode`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ autonomy_mode: nextMode }),
      });
      const data = (await resp.json().catch(() => ({}))) as Record<string, any>;
      if (!resp.ok || data.ok === false) {
        setApprovalModeError(String(data.error || `Failed to switch approval mode (${resp.status})`));
        return false;
      }
      if (data.autonomy_mode !== nextMode) {
        setApprovalModeError("The Gateway could not confirm this approval mode.");
        return false;
      }
      setApprovalMode(nextMode);
      setHealth((prev) => ({
        ...prev,
        autonomy_mode: nextMode,
        elevated: Boolean(data.elevated),
        sandbox: typeof data.sandbox === "string" ? data.sandbox : prev.sandbox,
      }));
      return true;
    } catch (err) {
      setApprovalModeError(err instanceof Error ? err.message : "Failed to update approval mode");
      return false;
    } finally {
      setApprovalModeBusy(false);
    }
  };

  const changeResource = async (key: "idle_life_enabled" | "estop_active", next: boolean) => {
    if (resourceCommands.current.has(key)) return;
    const isEstop = key === "estop_active";
    const setBusy = isEstop ? setEstopBusy : setIdleLifeBusy;
    const label = isEstop ? "Emergency Stop" : "Idle Minecraft Life";
    const feedback = (text: string, error = false) =>
      setResourceFeedback((previous) => ({ ...previous, [key]: text ? { text, error } : undefined }));
    resourceCommands.current.add(key);
    resourceRevision.current++;
    if (isEstop) droidEpochRef.current++;
    setBusy(true);
    feedback("");
    try {
      const res = await fetch(`${baseUrl}/v1/system/${isEstop ? "estop" : "idle-life"}`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(isEstop ? { active: next, reason: "ui_operator_button" } : { enabled: next }),
        signal: AbortSignal.timeout(10000),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok || data.ok !== true) {
        feedback(data.error || `Could not update ${label}.`, true);
        return;
      }
      const confirmed = data.resources?.[key];
      if (typeof confirmed !== "boolean") {
        feedback(`Gateway could not confirm ${label} state.`, true);
        return;
      }
      setResources((previous) => ({
        ...previous,
        [key]: confirmed,
        ...(!isEstop && typeof data.resources.idle_life_status === "string"
          ? { idle_life_status: data.resources.idle_life_status }
          : {}),
      }));
      if (isEstop && confirmed) setDroidStatusMsg("");
      feedback(
        confirmed !== next
          ? `Gateway did not apply the requested ${label} state.`
          : isEstop
            ? (confirmed ? "Emergency Stop latched." : "Emergency Stop released.")
            : (confirmed ? "Idle Minecraft Life allowed." : "Idle Minecraft Life paused."),
        confirmed !== next,
      );
    } catch {
      feedback(`Could not reach the Gateway to update ${label}.`, true);
    } finally {
      if (isEstop) droidEpochRef.current++;
      resourceRevision.current++;
      resourceCommands.current.delete(key);
      setBusy(false);
    }
  };

  return {
    health,
    approvalMode,
    approvalModeBusy,
    approvalModeError,
    selectApprovalMode,
    resources,
    setResources,
    idleLifeBusy,
    estopBusy,
    resourceFeedback,
    toggleIdleLife: () => changeResource("idle_life_enabled", !resources.idle_life_enabled),
    toggleEstop: () => changeResource("estop_active", !resources.estop_active),
    cognition,
    avatarRec,
    setAvatarRec,
    refreshSystem,
    droidDevices,
    setDroidDevices,
    droidPose,
    setDroidPose,
    droidSleeping,
    droidVoiceEnrolled,
    droidAutoPark,
    setDroidAutoPark,
    droidCameraState,
    droidStatusMsg,
    setDroidStatusMsg,
    droidBusy,
    setDroidBusy,
    droidPreview,
    setDroidPreview,
    wakeDroid,
    sleepDroid,
  };
}
