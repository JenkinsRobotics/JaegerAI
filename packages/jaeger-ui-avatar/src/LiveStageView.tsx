import { useEffect, useRef, useState } from "react";
import { Radio, Video } from "lucide-react";
import { AvatarStage } from "./AvatarStage";
import { LiveChatDock } from "./LiveChatDock";
import { LiveStageComposer } from "./LiveStageComposer";
import { experiencePost, resetStageTopic } from "./liveStageCapabilities";
import "./liveStage.css";

type FaceChoice = {
  id: string;
  name: string;
  kind?: string;
  category?: "core" | "vrm" | "living";
  card?: string;
  model?: string;
};

type StageMessage = { id: string; role: "user" | "assistant" | "note"; text: string };

export type LiveStageViewProps = {
  experienceBase?: string;
  apiBase?: string;
  session?: string;
  onOpenBrowser?: (url: string) => void;
};

export function LiveStageView({
  experienceBase = "/experience",
  apiBase = "",
  session = "nexus-main",
}: LiveStageViewProps) {
  const [faces, setFaces] = useState<FaceChoice[]>([
    { id: "jaeger", name: "Jaeger", kind: "flat", category: "core" },
    { id: "coder", name: "Coder", kind: "flat", category: "core" },
  ]);
  const [worn, setWorn] = useState("jaeger");
  const [avatarPosition, setAvatarPosition] = useState<string>(() => {
    try {
      return localStorage.getItem("nexus.avatar.position") || "beside";
    } catch {
      return "beside";
    }
  });
  const [liveVoice, setLiveVoice] = useState(false);
  const [voiceError, setVoiceError] = useState("");
  const [voiceRecordError, setVoiceRecordError] = useState("");
  const [liveDockOpen, setLiveDockOpen] = useState(false);
  const [browserOpen, setBrowserOpen] = useState(false);
  const [mic, setMic] = useState(false);
  const [busy, setBusy] = useState(false);
  const [topicPending, setTopicPending] = useState(false);
  const [topicError, setTopicError] = useState("");
  const [messages, setMessages] = useState<StageMessage[]>([]);
  const micStreamRef = useRef<MediaStream | null>(null);

  useEffect(() => {
    const ctrl = new AbortController();
    fetch(`${experienceBase}/ui/config`, { signal: ctrl.signal })
      .then((r) => (r.ok ? r.json() : null))
      .then((cfg) => {
        if (!cfg || ctrl.signal.aborted) return;
        if (Array.isArray(cfg.faces) && cfg.faces.length) setFaces(cfg.faces);
        if (typeof cfg.worn === "string" && cfg.worn) setWorn(cfg.worn);
      })
      .catch(() => {});
    return () => ctrl.abort();
  }, [experienceBase]);

  useEffect(() => {
    return () => {
      micStreamRef.current?.getTracks().forEach((t) => t.stop());
      micStreamRef.current = null;
    };
  }, []);

  const activeFace = faces.find((f) => f.id === worn) ?? faces[0];

  async function selectCharacter(id: string) {
    setWorn(id);
    await experiencePost(experienceBase, "agent/face", { id }).catch(() => {});
  }

  async function startNewTopic() {
    if (topicPending || busy || mic) return;
    setTopicPending(true);
    setTopicError("");
    try {
      await resetStageTopic(apiBase, session);
      setMessages([{ id: `note-${Date.now()}`, role: "note", text: "Started a new topic." }]);
    } catch (e) {
      setTopicError((e as Error).message);
    } finally {
      setTopicPending(false);
    }
  }

  async function toggleVoiceMode() {
    if (liveVoice) {
      setLiveVoice(false);
      micStreamRef.current?.getTracks().forEach((t) => t.stop());
      micStreamRef.current = null;
      return;
    }
    setVoiceError("");
    try {
      if (!navigator.mediaDevices?.getUserMedia) throw new Error("Microphone unsupported");
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      micStreamRef.current = stream;
      setLiveVoice(true);
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Permission denied";
      setVoiceError(`Microphone unavailable: ${msg}`);
      setLiveVoice(false);
    }
  }

  async function toggleMicRecord() {
    if (mic) {
      setMic(false);
      micStreamRef.current?.getTracks().forEach((t) => t.stop());
      micStreamRef.current = null;
      return;
    }
    setVoiceRecordError("");
    try {
      if (!navigator.mediaDevices?.getUserMedia) throw new Error("Microphone unsupported");
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      micStreamRef.current = stream;
      setMic(true);
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Permission denied";
      setVoiceRecordError(`No microphone access: ${msg}`);
      setMic(false);
    }
  }

  async function handleSend(text: string, images: string[]) {
    setBusy(true);
    setMessages((prev) => [...prev, { id: `u-${Date.now()}`, role: "user", text }]);
    try {
      const res = images.length
        ? await experiencePost<{ reply?: string }>(experienceBase, "agent/message", { text, images })
        : await experiencePost<{ reply?: string }>(experienceBase, "agent/text", { text });
      if (res.reply) {
        setMessages((prev) => [...prev, { id: `a-${Date.now()}`, role: "assistant", text: res.reply! }]);
      }
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="nx-workspace" data-browser={browserOpen}>
      <div className="workspace-topbar">
        <div className="workspace-chat-identity">
          <b>{activeFace?.name || "Jaeger"}</b>
          <span className={`dot${busy ? " busy" : ""}`} aria-hidden="true" />
          <span>{busy ? "Thinking…" : "Ready"}</span>
        </div>
        <button
          className="ghost workspace-new-chat"
          type="button"
          onClick={() => void startNewTopic()}
          disabled={topicPending || busy || mic}
        >
          {topicPending ? "Starting…" : "New topic"}
        </button>
        <button
          className={`ghost workspace-voice-btn${liveVoice ? " active" : ""}`}
          type="button"
          aria-pressed={liveVoice}
          onClick={() => void toggleVoiceMode()}
        >
          <Radio size={14} aria-hidden="true" />
          <span>{liveVoice ? "Listening…" : "Voice"}</span>
        </button>
        <button
          className={`ghost workspace-live-btn${liveDockOpen ? " active" : ""}`}
          type="button"
          aria-pressed={liveDockOpen}
          onClick={() => setLiveDockOpen((o) => !o)}
        >
          <Video size={14} aria-hidden="true" />
          <span>Live</span>
        </button>
        <div className="avatar-position" role="group" aria-label="Avatar controls">
          <span>Avatar</span>
          <select aria-label="Active character" value={worn} onChange={(e) => void selectCharacter(e.target.value)}>
            {faces.map((f) => (
              <option key={f.id} value={f.id}>
                {f.name}
              </option>
            ))}
          </select>
          <select
            aria-label="Avatar position"
            value={avatarPosition}
            onChange={(e) => {
              setAvatarPosition(e.target.value);
              try {
                localStorage.setItem("nexus.avatar.position", e.target.value);
              } catch {
                /* ignore */
              }
            }}
          >
            <option value="beside">Beside</option>
            <option value="above">Above</option>
            <option value="hidden">Hidden</option>
          </select>
        </div>
        <button
          type="button"
          className="browser-toggle"
          aria-controls="nexus-browser-pane"
          aria-expanded={browserOpen}
          aria-pressed={browserOpen}
          aria-label="Toggle browser pane"
          onClick={() => setBrowserOpen((o) => !o)}
        >
          Browser
        </button>
      </div>

      <div data-stage={avatarPosition} className="panes avatar-chat">
        {avatarPosition !== "hidden" && (
          <section className="pane stage avatar">
            <AvatarStage
              name={activeFace?.name || "Jaeger"}
              mode={activeFace?.kind === "vrm" && activeFace?.model ? "3d_vrm" : "2d_character"}
              modelUrl={activeFace?.model || null}
              imageUrl={activeFace?.card || null}
              emotion="warm"
              focusText={busy ? "Responding…" : "Live stage ready"}
            />
            <div className="voice-line">Voice: {liveVoice ? "Listening" : "Standby"}</div>
          </section>
        )}

        <section className="pane">
          {(liveDockOpen || liveVoice || voiceError) && (
            <div className="live-stack">
              {(liveVoice || voiceError) && (
                <div className="voice-mode-bar" role="region" aria-label="Real-time voice conversation">
                  <div className="voice-mode-status">
                    <span className="voice-phase-dot" aria-hidden="true" />
                    <strong>{voiceError ? "Voice unavailable" : "Listening…"}</strong>
                    {voiceError ? (
                      <span className="voice-mode-err" role="alert">
                        {voiceError}
                      </span>
                    ) : (
                      <span className="voice-mode-hint">Hands-free · speak anytime</span>
                    )}
                  </div>
                  {voiceError ? (
                    <button
                      type="button"
                      className="live-pill"
                      aria-label="Dismiss microphone error"
                      onClick={() => setVoiceError("")}
                    >
                      Dismiss
                    </button>
                  ) : (
                    <button type="button" className="live-pill" onClick={() => void toggleVoiceMode()}>
                      End voice
                    </button>
                  )}
                </div>
              )}
              <LiveChatDock
                open={liveDockOpen}
                onClose={() => setLiveDockOpen(false)}
                apiBase={apiBase}
                liveVoice={liveVoice}
                onToggleLiveVoice={() => void toggleVoiceMode()}
                mic={mic}
                onMic={() => void toggleMicRecord()}
                busy={busy}
              />
            </div>
          )}

          {topicError && <div role="alert">{topicError}</div>}

          <div className="live-stage-log">
            {messages.length === 0 ? (
              <div className="hello">
                <h2>Live voice &amp; stage</h2>
                <p>Switch characters, open Live Vision, or speak directly with {activeFace?.name || "Jaeger"}.</p>
              </div>
            ) : (
              messages.map((m) => (
                <div key={m.id} className={`live-stage-msg ${m.role}`}>
                  {m.text}
                </div>
              ))
            )}
          </div>

          <LiveStageComposer
            name={activeFace?.name || "Jaeger"}
            experienceBase={experienceBase}
            apiBase={apiBase}
            busy={busy}
            topicPending={topicPending}
            mic={mic}
            onSend={handleSend}
            onStop={() => {
              void experiencePost(experienceBase, "agent/interrupt", {}).catch(() => {});
              setBusy(false);
            }}
            onMic={() => void toggleMicRecord()}
            voiceRecordError={voiceRecordError}
          />
        </section>
      </div>

      {browserOpen && (
        <aside id="nexus-browser-pane" className="live-browser-aside" aria-label="Browser beside chat">
          <div className="live-dock-head">
            <strong>Browser beside chat</strong>
            <button type="button" className="live-close" aria-label="Close browser" onClick={() => setBrowserOpen(false)}>
              ×
            </button>
          </div>
          <p className="live-cam-name">Ready to inspect links and research references.</p>
        </aside>
      )}
    </div>
  );
}
