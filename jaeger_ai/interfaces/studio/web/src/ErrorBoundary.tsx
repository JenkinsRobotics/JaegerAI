import { Component, type ErrorInfo, type ReactNode } from "react";

export interface ParseSafeUrlOptions {
  allowedProtocols?: readonly string[];
  base?: string;
  allowCredentials?: boolean;
}

export interface ParseSafeHrefOptions {
  allowedProtocols?: readonly string[];
  allowRelative?: boolean;
}

const DEFAULT_PROTOCOLS = ["http:", "https:"] as const;

export function parseSafeUrl(raw: unknown, options: ParseSafeUrlOptions = {}): URL | null {
  if (typeof raw !== "string") return null;
  const trimmed = raw.trim();
  if (!trimmed || /[\u0000-\u001F\u007F]/.test(trimmed)) return null;
  const allowed = options.allowedProtocols ?? DEFAULT_PROTOCOLS;
  try {
    const parsed = options.base ? new URL(trimmed, options.base) : new URL(trimmed);
    if (!allowed.includes(parsed.protocol)) return null;
    if (!options.allowCredentials && (parsed.username || parsed.password)) return null;
    return parsed;
  } catch {
    return null;
  }
}

export function parseSafeHref(raw: unknown, options: ParseSafeHrefOptions = {}): string | null {
  if (typeof raw !== "string") return null;
  const trimmed = raw.trim();
  if (!trimmed || /[\u0000-\u001F\u007F]/.test(trimmed)) return null;
  if (options.allowRelative && (trimmed.startsWith("/") || trimmed.startsWith("#") || trimmed.startsWith("?"))) {
    if (trimmed.startsWith("//") || trimmed.includes("..")) return null;
    return trimmed;
  }
  const url = parseSafeUrl(trimmed, {
    allowedProtocols: options.allowedProtocols ?? ["http:", "https:", "mailto:", "tel:"],
  });
  return url ? url.href : null;
}

export function parseSafeJson<T = unknown>(raw: unknown, fallback: T | null = null): T | null {
  if (typeof raw !== "string") return fallback;
  const trimmed = raw.trim();
  if (!trimmed) return fallback;
  try {
    return JSON.parse(trimmed) as T;
  } catch {
    return fallback;
  }
}

export interface ErrorBoundaryProps {
  children: ReactNode;
  fallback?: ReactNode | ((error: Error, reset: () => void) => ReactNode);
  label?: string;
  onError?: (error: Error, info: ErrorInfo) => void;
  onReset?: () => void;
  resetKeys?: ReadonlyArray<unknown>;
  className?: string;
}

interface ErrorBoundaryState {
  error: Error | null;
  copied: boolean;
}

function resetKeysChanged(
  prevKeys?: ReadonlyArray<unknown>,
  nextKeys?: ReadonlyArray<unknown>,
): boolean {
  if (prevKeys === nextKeys) return false;
  if (!prevKeys || !nextKeys || prevKeys.length !== nextKeys.length) return true;
  for (let i = 0; i < prevKeys.length; i++) {
    if (!Object.is(prevKeys[i], nextKeys[i])) return true;
  }
  return false;
}

export class ErrorBoundary extends Component<ErrorBoundaryProps, ErrorBoundaryState> {
  private copyTimer: ReturnType<typeof setTimeout> | null = null;

  constructor(props: ErrorBoundaryProps) {
    super(props);
    this.state = { error: null, copied: false };
  }

  static getDerivedStateFromError(error: Error): ErrorBoundaryState {
    return { error, copied: false };
  }

  componentDidCatch(error: Error, info: ErrorInfo): void {
    this.props.onError?.(error, info);
  }

  componentDidUpdate(prevProps: ErrorBoundaryProps): void {
    if (this.state.error && resetKeysChanged(prevProps.resetKeys, this.props.resetKeys)) {
      this.reset();
    }
  }

  componentWillUnmount(): void {
    if (this.copyTimer !== null) {
      clearTimeout(this.copyTimer);
      this.copyTimer = null;
    }
  }

  reset = (): void => {
    this.setState({ error: null, copied: false });
    this.props.onReset?.();
  };

  private copyErrorDetails = async (): Promise<void> => {
    const err = this.state.error;
    if (!err) return;
    const prefix = this.props.label ? `[${this.props.label}] ` : "";
    const detail = `${prefix}${err.name}: ${err.message}${err.stack ? `\n${err.stack}` : ""}`;
    try {
      if (typeof navigator !== "undefined" && navigator.clipboard?.writeText) {
        await navigator.clipboard.writeText(detail);
        this.setState({ copied: true });
        if (this.copyTimer !== null) clearTimeout(this.copyTimer);
        this.copyTimer = setTimeout(() => {
          this.setState({ copied: false });
        }, 1800);
      }
    } catch {
      /* clipboard may be denied in headless contexts */
    }
  };

  render(): ReactNode {
    const { error, copied } = this.state;
    if (!error) return this.props.children;

    if (typeof this.props.fallback === "function") {
      return this.props.fallback(error, this.reset);
    }
    if (this.props.fallback !== undefined) {
      return this.props.fallback;
    }

    const title = this.props.label
      ? `${this.props.label} ran into a rendering issue`
      : "Something went wrong in this view";

    return (
      <div
        role="alert"
        className={this.props.className ? `studio-error-boundary ${this.props.className}` : "studio-error-boundary"}
        style={{
          padding: "12px 14px",
          margin: "8px 0",
          borderRadius: "10px",
          border: "1px solid var(--aether-color-border, #344253)",
          background: "var(--aether-color-bg-panel, #1b2532)",
          color: "var(--aether-color-text, #ececec)",
          fontSize: "13px",
          display: "flex",
          flexDirection: "column",
          gap: "8px",
        }}
      >
        <div style={{ fontWeight: 600, color: "var(--aether-color-error, #ff8086)" }}>{title}</div>
        <div
          style={{
            fontFamily: "var(--aether-font-mono, ui-monospace, monospace)",
            fontSize: "12px",
            color: "var(--aether-color-text-dim, #9a9a9a)",
            overflowWrap: "anywhere",
          }}
        >
          {error.message || "Unexpected rendering error"}
        </div>
        <div style={{ display: "flex", gap: "8px", flexWrap: "wrap" }}>
          <button type="button" className="primary" onClick={this.reset}>
            Retry view
          </button>
          <button
            type="button"
            onClick={() => {
              void this.copyErrorDetails();
            }}
          >
            {copied ? "Copied error details" : "Copy error details"}
          </button>
        </div>
      </div>
    );
  }
}
