import { useEffect, useRef, type CSSProperties, type ReactNode } from "react";
import { useViewportSegments, type ViewportSegmentsState } from "./useViewportSegments";
import { useVisualViewport, type VisualViewportState } from "./useVisualViewport";

export type GlassChromeVariant = "bar" | "sidebar" | "dock" | "sheet" | "palette";

export interface GlassChromeProps {
  variant?: GlassChromeVariant;
  scrollEdge?: boolean;
  className?: string;
  style?: CSSProperties;
  "aria-label"?: string;
  children: ReactNode;
}

export function GlassChrome({
  variant = "bar",
  scrollEdge = false,
  className,
  style,
  "aria-label": ariaLabel,
  children,
}: GlassChromeProps) {
  const classes = [
    "jg-glass-chrome",
    `jg-glass-chrome--${variant}`,
    scrollEdge ? "jg-glass-scroll-edge" : "",
    className ?? "",
  ]
    .filter(Boolean)
    .join(" ");

  return (
    <div className={classes} style={style} aria-label={ariaLabel}>
      {children}
    </div>
  );
}

export interface ContentCanvasProps {
  elevated?: boolean;
  subtle?: boolean;
  proseColumn?: boolean;
  className?: string;
  style?: CSSProperties;
  children: ReactNode;
}

export function ContentCanvas({
  elevated = false,
  subtle = false,
  proseColumn = false,
  className,
  style,
  children,
}: ContentCanvasProps) {
  const classes = [
    "jg-content-canvas",
    elevated ? "jg-content-canvas--elevated" : "",
    subtle ? "jg-content-canvas--subtle" : "",
    proseColumn ? "jg-chat-prose-column" : "",
    className ?? "",
  ]
    .filter(Boolean)
    .join(" ");

  return (
    <div className={classes} style={style}>
      {children}
    </div>
  );
}

export interface AdaptiveShellChromeProps {
  header?: ReactNode;
  sidebar?: ReactNode;
  secondary?: ReactNode;
  tabBar?: ReactNode;
  composerDock?: ReactNode;
  children: ReactNode;
  sidebarOpen?: boolean;
  sidebarExpanded?: boolean;
  inspectorOpen?: boolean;
  proseColumn?: boolean;
  syncViewportToRoot?: boolean;
  pointerMode?: "coarse" | "fine";
  className?: string;
  primaryClassName?: string;
  secondaryClassName?: string;
  style?: CSSProperties;
  onViewportChange?: (viewport: VisualViewportState, segments: ViewportSegmentsState) => void;
}

export function AdaptiveShellChrome({
  header,
  sidebar,
  secondary,
  tabBar,
  composerDock,
  children,
  sidebarOpen = false,
  sidebarExpanded = false,
  inspectorOpen = false,
  proseColumn = false,
  syncViewportToRoot = true,
  pointerMode,
  className,
  primaryClassName,
  secondaryClassName,
  style,
  onViewportChange,
}: AdaptiveShellChromeProps) {
  const viewport = useVisualViewport({ syncToRoot: syncViewportToRoot });
  const segments = useViewportSegments({ syncToRoot: syncViewportToRoot });
  const onViewportChangeRef = useRef(onViewportChange);
  onViewportChangeRef.current = onViewportChange;

  useEffect(() => {
    onViewportChangeRef.current?.(viewport, segments);
  }, [viewport, segments]);

  const rootClasses = ["jg-shell-root", className ?? ""].filter(Boolean).join(" ");
  const primaryClasses = [
    "jg-shell-primary",
    "jg-shell-pane-0",
    "jg-content-canvas",
    primaryClassName ?? "",
  ]
    .filter(Boolean)
    .join(" ");
  const secondaryClasses = [
    "jg-shell-secondary",
    "jg-shell-pane-1",
    "jg-content-canvas",
    "jg-content-canvas--elevated",
    secondaryClassName ?? "",
  ]
    .filter(Boolean)
    .join(" ");

  return (
    <div className="jg-shell-container">
      <div
        className={rootClasses}
        style={style}
        data-viewport-segments={segments.mode !== "single" ? segments.mode : undefined}
        data-keyboard-open={viewport.isKeyboardOpen ? "true" : "false"}
        data-sidebar-open={sidebarOpen ? "true" : "false"}
        data-sidebar-expanded={sidebarExpanded ? "true" : "false"}
        data-inspector-open={inspectorOpen ? "true" : "false"}
        data-pointer={pointerMode}
      >
        {sidebar ? (
          <aside className="jg-shell-sidebar jg-glass-chrome jg-glass-chrome--sidebar" aria-label="Navigation sidebar">
            {sidebar}
          </aside>
        ) : null}

        {header ? (
          <header className="jg-shell-header jg-glass-chrome jg-glass-chrome--bar">
            {header}
          </header>
        ) : null}

        <main className={primaryClasses}>
          {proseColumn ? <div className="jg-chat-prose-column">{children}</div> : children}
          {composerDock ? (
            <div className="jg-composer-dock jg-glass-chrome jg-glass-chrome--dock">
              {composerDock}
            </div>
          ) : null}
        </main>

        <div
          className="jg-shell-hinge"
          aria-hidden="true"
          data-hinge-gap={segments.isDualSegment ? String(segments.hingeGap) : undefined}
        />

        {secondary ? (
          <aside className={secondaryClasses} aria-label="Secondary workspace">
            {secondary}
          </aside>
        ) : null}

        {tabBar ? (
          <nav className="jg-shell-tabbar jg-glass-chrome jg-glass-chrome--bar" aria-label="Primary tabs">
            {tabBar}
          </nav>
        ) : null}
      </div>
    </div>
  );
}
