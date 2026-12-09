import { useEffect, useRef, useState } from "react";
import type { MotionMode, SceneDesk } from "./useSceneDesks";
import { LABELS, type ActorMotion, type MotionRules } from "./behavior";
import type { FloorPlan, Handoff } from "./floor";
import { HQ_ART, illustrationFor, type RenderStyle } from "./illustration";
import { ARCHIVIST_FRAME, hasObservatoryOfficer, OFFICE_THEMES, type OfficeTheme } from "./theme";
import { SpriteOfficeCanvas } from "./SpriteOfficeCanvas";
import "./scene.css";

function RoomFrame({ desk, theme }: { desk: SceneDesk; theme: OfficeTheme }) {
  if (hasObservatoryOfficer(theme, desk.botId)) {
    return (
      <img
        className="office-scene-art observatory-portrait"
        src={ARCHIVIST_FRAME}
        alt=""
        data-frame="archivist"
        loading="lazy"
        decoding="async"
      />
    );
  }
  const { src, original, frame } = illustrationFor(desk.botId, desk.sceneAction);
  return (
    <img
      className="office-scene-art"
      src={src}
      alt=""
      data-frame={frame}
      loading="lazy"
      decoding="async"
      onError={(event) => {
        const image = event.currentTarget;
        if (image.getAttribute("src") !== original) image.src = original;
      }}
    />
  );
}

export function OfficeScene({
  desks,
  mode,
  style,
  theme,
  rules,
  motions,
  floor,
  handoff,
  selectedId,
  compact = false,
  onSelect,
}: {
  desks: SceneDesk[];
  mode: MotionMode;
  style: RenderStyle;
  theme: OfficeTheme;
  rules: MotionRules;
  motions: Map<string, ActorMotion>;
  floor: FloorPlan;
  handoff?: Handoff;
  selectedId?: string;
  compact?: boolean;
  onSelect?: (id: string) => void;
}) {
  const host = useRef<HTMLDivElement>(null);
  const instance = useRef<import("./scene").OfficeScene | null>(null);
  const current = useRef({ desks, mode, style, theme, rules, floor, handoff, onSelect, selectedId });
  current.current = { desks, mode, style, theme, rules, floor, handoff, onSelect, selectedId };
  const [failed, setFailed] = useState(false);
  const [ready, setReady] = useState(false);
  const ids = desks.map((d) => `${d.id}:${d.botId}`).join("|");
  const roster = JSON.stringify([...floor.desk.keys()]);
  const illustrated = style === "illustrated";
  const sprites = style === "sprites";
  const webgl = !illustrated && !sprites;

  useEffect(() => {
    if (!webgl) return;
    let live = true;
    setFailed(false);
    setReady(false);
    let started = false;
    let generation = 0;
    const observer = new IntersectionObserver(
      (entries) => {
        if (!entries.some((entry) => entry.isIntersecting)) {
          generation++;
          started = false;
          instance.current?.dispose();
          instance.current = null;
          setReady(false);
          return;
        }
        if (started) return;
        started = true;
        setFailed(false);
        const attempt = ++generation;
        void import("./scene")
          .then(({ OfficeScene: Scene }) => {
            if (!live || attempt !== generation || !host.current || !current.current.desks.length) return;
            try {
              instance.current = new Scene(host.current, current.current.desks, {
                compact,
                ...current.current,
                motions,
                onSelect: (id: string) => current.current.onSelect?.(id),
                onError: () => {
                  if (live) {
                    instance.current?.dispose();
                    instance.current = null;
                    setFailed(true);
                  }
                },
              });
              setReady(true);
            } catch (error) {
              console.warn("Office 3D initialization failed", error);
              if (live && attempt === generation) setFailed(true);
            }
          })
          .catch(() => {
            if (live && attempt === generation) setFailed(true);
          });
      },
      { rootMargin: "80px" },
    );
    if (host.current) observer.observe(host.current);
    return () => {
      live = false;
      observer.disconnect();
      instance.current?.dispose();
      instance.current = null;
    };
  }, [ids, roster, compact, motions, webgl, theme]);

  useEffect(() => {
    if (webgl) instance.current?.update(desks, mode, style, rules, floor, handoff, selectedId);
  }, [desks, mode, style, rules, floor, handoff, webgl, selectedId]);

  const summary = desks.map((d) => `${d.name}: ${LABELS[d.sceneAction]}`).join("; ");
  if (sprites) {
    return (
      <div className={`office-scene${compact ? " compact" : ""}`} data-motion={mode} data-style="sprites" data-theme={theme}>
        <SpriteOfficeCanvas {...{ desks, mode, theme, rules, motions, floor, handoff, selectedId, compact, onSelect }} />
      </div>
    );
  }
  if (illustrated) {
    return (
      <div
        className={`office-scene${compact ? " compact" : ""}`}
        data-motion={mode}
        data-style="illustrated"
        data-theme={theme}
      >
        {compact ? (
          <div className="office-illustrated-room" role="img" aria-label={summary || "Office illustration"}>
            {desks[0] ? <RoomFrame desk={desks[0]} theme={theme} /> : <img className="office-scene-art" src={HQ_ART} alt="" />}
          </div>
        ) : (
          <div className="office-illustrated-room overview">
            <img
              className="office-scene-art"
              src={OFFICE_THEMES[theme].overview}
              alt={theme === "observatory" ? "Observatory Command overview" : "Original Office overview"}
              decoding="async"
            />
          </div>
        )}
      </div>
    );
  }
  return (
    <div className={`office-scene${compact ? " compact" : ""}`} data-motion={mode} data-style={style} data-theme={theme}>
      <div ref={host} className="office-scene-canvas" role="img" aria-label={summary || "Office scene loading"} />
      {(!ready || failed) && (
        <div className="office-scene-status" role="status">
          {failed
            ? "3D unavailable. Choose Sprite Floor or Illustrated."
            : desks.length
              ? "Loading 3D scene…"
              : "Connecting to Office…"}
        </div>
      )}
    </div>
  );
}
