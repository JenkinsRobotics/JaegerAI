import { useEffect, useRef, useState } from "react";
import { ActorMotion, LABELS, type MotionRules } from "./behavior";
import { advanceOfficeActor, getOfficeActor } from "./floorActors";
import type { FloorPlan, Handoff } from "./floor";
import type { OfficeTheme } from "./theme";
import type { MotionMode, SceneDesk } from "./useSceneDesks";
import { drawSpriteFloor, UNIT, type Point } from "./spriteFloor";

type Props = {
  desks: SceneDesk[];
  floor: FloorPlan;
  rules: MotionRules;
  handoff?: Handoff;
  motions: Map<string, ActorMotion>;
  selectedId?: string;
  mode: MotionMode;
  theme: OfficeTheme;
  compact: boolean;
  onSelect?: (id: string) => void;
};

const PATROL: Point[] = [
  { x: 6, z: -2 },
  { x: 4, z: 0 },
  { x: 0, z: 1 },
  { x: 5.5, z: -1 },
];
const clampZoom = (value: number) => Math.round(Math.max(0.75, Math.min(3, value)) * 100) / 100;

export function SpriteOfficeCanvas(props: Props) {
  const { compact } = props;
  const canvas = useRef<HTMLCanvasElement>(null);
  const latest = useRef(props);
  latest.current = props;
  const camera = useRef({ x: 0, y: 0, zoom: 1 });
  const view = useRef({ x: 0, y: 0, scale: 1 });
  const drag = useRef<{ id: number; x: number; y: number; ox: number; oy: number; moved: boolean } | null>(null);
  const painted = useRef<{ agents: { id: string; point: Point }[]; pixel?: Point }>({ agents: [] });
  const repaint = useRef<() => void>(() => {});
  const heart = useRef(0);
  const heartTimer = useRef<number | undefined>(undefined);
  const [zoom, setZoom] = useState(1);
  const [petted, setPetted] = useState(false);
  const [failed, setFailed] = useState(false);
  const [ready, setReady] = useState(false);

  function adjustZoom(next: number) {
    camera.current.zoom = clampZoom(next);
    setZoom(camera.current.zoom);
    repaint.current();
  }

  function reset() {
    camera.current = { x: 0, y: 0, zoom: 1 };
    setZoom(1);
    repaint.current();
  }

  function petPixel() {
    heart.current = performance.now() + 1700;
    setPetted(true);
    repaint.current();
    window.clearTimeout(heartTimer.current);
    heartTimer.current = window.setTimeout(() => {
      setPetted(false);
      repaint.current();
    }, 1720);
  }

  useEffect(() => {
    const el = canvas.current;
    if (!el) return;
    const ctx = el.getContext("2d");
    if (!ctx) {
      setFailed(true);
      return;
    }
    let visible = false;
    let animation = 0;
    let lastFrame = 0;
    let patrolSeconds = 0;
    let hasDrawn = false;
    const pixel = new ActorMotion();
    pixel.pose = { ...PATROL[0], facing: 0, walking: false, seated: false, action: "idle" };
    const reducedSetting = matchMedia("(prefers-reduced-motion: reduce)");
    const reduced = () => latest.current.mode !== "auto" || reducedSetting.matches;

    function draw(stamp: number, dt: number) {
      const { width, height } = el!.getBoundingClientRect();
      if (width <= 0 || height <= 0) return;
      const dpr = Math.min(devicePixelRatio || 1, 2);
      const w = Math.ceil(width * dpr);
      const h = Math.ceil(height * dpr);
      if (el!.width !== w || el!.height !== h) {
        el!.width = w;
        el!.height = h;
      }
      const { desks, floor, handoff, motions, rules, selectedId, theme } = latest.current;
      const limited = reduced();
      const agents = desks.map((desk) => ({
        id: desk.id,
        botId: desk.botId,
        pose: advanceOfficeActor(getOfficeActor(motions, desk, floor), desk, floor, rules, handoff, stamp / 1000, limited),
      }));
      const { left, right, top, bottom } = floor.bounds;
      const focus = compact && agents.length ? agents[0].pose : { x: (left + right) / 2, z: (top + bottom) / 2 };
      const cameraZoom = compact ? 2.3 : camera.current.zoom;
      const scale =
        Math.max(0.05, Math.min(width / ((right - left + 1) * UNIT), height / ((bottom - top + 1) * UNIT))) *
        cameraZoom;
      const x = width / 2 - focus.x * UNIT * scale + camera.current.x;
      const y = height / 2 - focus.z * UNIT * scale + camera.current.y;
      view.current = { x, y, scale };
      const live = desks.some((d) => d.sceneAction !== "offline" && d.sceneAction !== "stopped");
      let pet: Parameters<typeof drawSpriteFloor>[6];
      if (!compact) {
        if (!limited && live) patrolSeconds += dt;
        const next = PATROL[Math.floor(patrolSeconds / 5 + 1) % PATROL.length];
        const pose =
          !limited && live
            ? pixel.advanceOnFloor("idle", patrolSeconds, false, floor, {
                spot: { ...next, facing: Math.PI / 2, seated: false },
                visual: "idle",
                destination: "lounge",
                speed: 0.9,
              })
            : pixel.pose;
        pet = { point: pose, facing: pose.facing, heart: heart.current > stamp, sleeping: !pose.walking && heart.current <= stamp };
      }
      ctx!.setTransform(dpr, 0, 0, dpr, 0, 0);
      ctx!.fillStyle = theme === "observatory" ? "#232b3b" : "#243b44";
      ctx!.fillRect(0, 0, width, height);
      ctx!.translate(Math.round(x), Math.round(y));
      ctx!.scale(scale, scale);
      ctx!.imageSmoothingEnabled = false;
      drawSpriteFloor(ctx!, floor, theme, agents, selectedId, limited ? 0 : Math.floor(stamp / 130), pet);
      painted.current = { agents: agents.map((a) => ({ id: a.id, point: a.pose })), pixel: pet?.point };
      if (!hasDrawn) {
        hasDrawn = true;
        setReady(true);
      }
    }

    function tick(stamp: number) {
      if (!visible || document.hidden || reduced()) {
        animation = 0;
        return;
      }
      const dt = lastFrame ? stamp - lastFrame : 42;
      if (dt >= 1000 / 24) {
        draw(stamp, Math.min(dt / 1000, 0.1));
        lastFrame = stamp;
      }
      animation = requestAnimationFrame(tick);
    }

    function render() {
      cancelAnimationFrame(animation);
      animation = 0;
      lastFrame = 0;
      if (visible && !document.hidden) {
        draw(performance.now(), 0);
        if (!reduced()) animation = requestAnimationFrame(tick);
      }
    }

    repaint.current = render;
    const intersection = new IntersectionObserver((entries) => {
      visible = !!entries[0]?.isIntersecting;
      render();
    });
    intersection.observe(el);
    const resize = new ResizeObserver(render);
    resize.observe(el);
    const wheel = (event: WheelEvent) => {
      if (compact || event.ctrlKey || event.metaKey) return;
      event.preventDefault();
      camera.current.zoom = clampZoom(camera.current.zoom * (event.deltaY < 0 ? 1.12 : 0.89));
      setZoom(camera.current.zoom);
      render();
    };
    el.addEventListener("wheel", wheel, { passive: false });
    document.addEventListener("visibilitychange", render);
    reducedSetting.addEventListener("change", render);
    return () => {
      cancelAnimationFrame(animation);
      window.clearTimeout(heartTimer.current);
      intersection.disconnect();
      resize.disconnect();
      el.removeEventListener("wheel", wheel);
      document.removeEventListener("visibilitychange", render);
      reducedSetting.removeEventListener("change", render);
      repaint.current = () => {};
    };
  }, [compact]);

  useEffect(() => {
    repaint.current();
  }, [props.desks, props.floor, props.rules, props.handoff, props.selectedId, props.mode, props.theme]);

  const summary = props.desks.map((d) => `${d.name}: ${LABELS[d.sceneAction]}`).join("; ");
  return (
    <div className="office-sprite-surface" data-ready={ready || undefined}>
      <canvas
        ref={canvas}
        role={compact ? "img" : undefined}
        tabIndex={compact ? undefined : 0}
        aria-label={compact ? summary || "Sprite room" : "Animated sprite floor"}
        onPointerDown={(event) => {
          if (compact || event.button !== 0) return;
          event.currentTarget.setPointerCapture(event.pointerId);
          drag.current = { id: event.pointerId, x: event.clientX, y: event.clientY, ox: camera.current.x, oy: camera.current.y, moved: false };
        }}
        onPointerMove={(event) => {
          const d = drag.current;
          if (!d || d.id !== event.pointerId) return;
          const dx = event.clientX - d.x;
          const dy = event.clientY - d.y;
          if (Math.hypot(dx, dy) > 4) d.moved = true;
          if (d.moved) {
            camera.current.x = d.ox + dx;
            camera.current.y = d.oy + dy;
            repaint.current();
          }
        }}
        onPointerCancel={() => {
          drag.current = null;
        }}
        onPointerUp={(event) => {
          const d = drag.current;
          if (!d || d.id !== event.pointerId) return;
          drag.current = null;
          if (d.moved) return;
          const box = event.currentTarget.getBoundingClientRect();
          const { x, y, scale } = view.current;
          const world = { x: (event.clientX - box.left - x) / scale / UNIT, z: (event.clientY - box.top - y) / scale / UNIT };
          const cat = painted.current.pixel;
          if (cat && Math.hypot(world.x - cat.x, world.z - (cat.z - 0.2)) < 0.48) {
            petPixel();
            return;
          }
          const agent = [...painted.current.agents]
            .reverse()
            .find((a) => Math.abs(a.point.x - world.x) < 0.54 && world.z > a.point.z - 1.3 && world.z < a.point.z + 0.23);
          if (agent) latest.current.onSelect?.(agent.id);
        }}
        onKeyDown={(event) => {
          if (compact || event.altKey || event.ctrlKey || event.metaKey) return;
          const shift: Record<string, [number, number]> = {
            ArrowUp: [0, 26],
            ArrowDown: [0, -26],
            ArrowLeft: [26, 0],
            ArrowRight: [-26, 0],
          };
          if (Object.hasOwn(shift, event.key)) {
            event.preventDefault();
            camera.current.x += shift[event.key][0];
            camera.current.y += shift[event.key][1];
            repaint.current();
          } else if (["+", "=", "-", "0"].includes(event.key)) {
            event.preventDefault();
            if (event.key === "0") reset();
            else adjustZoom(camera.current.zoom + (event.key === "-" ? -0.15 : 0.15));
          }
        }}
      />
      {failed && (
        <div className="office-scene-status" role="status">
          2D canvas unavailable. Choose Illustrated to view room art.
        </div>
      )}
      {!compact && !failed && (
        <div className="office-sprite-tools">
          <span className="office-sprite-hint">Drag to pan · scroll to zoom</span>
          <button type="button" aria-label="Zoom sprite floor out" onClick={() => adjustZoom(zoom - 0.15)}>
            −
          </button>
          <button type="button" aria-label="Reset sprite view" onClick={reset}>
            {Math.round(zoom * 100)}%
          </button>
          <button type="button" aria-label="Zoom sprite floor in" onClick={() => adjustZoom(zoom + 0.15)}>
            +
          </button>
          <button type="button" onClick={petPixel} className="office-sprite-pet">
            Pet Pixel
          </button>
          {petted && (
            <span className="office-sprite-pet-status" role="status">
              Pixel purrs.
            </span>
          )}
        </div>
      )}
    </div>
  );
}
