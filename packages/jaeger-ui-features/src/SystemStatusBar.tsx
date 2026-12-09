export interface SystemStatusBarProps {
  brandName: string;
  currentViewLabel: string;
  leftSidebarOpen: boolean;
  rightSidebarOpen: boolean;
  estopActive: boolean;
  estopBusy: boolean;
  theme: string;
  historyState?: "loading" | "ready" | "reconnecting";
  onToggleLeftSidebar: () => void;
  onToggleRightSidebar: () => void;
  onOpenPalette: () => void;
  onToggleEstop: () => void;
  onToggleTheme: () => void;
}

export function SystemStatusBar({
  brandName,
  currentViewLabel,
  leftSidebarOpen,
  rightSidebarOpen,
  estopActive,
  estopBusy,
  theme,
  historyState,
  onToggleLeftSidebar,
  onToggleRightSidebar,
  onOpenPalette,
  onToggleEstop,
  onToggleTheme,
}: SystemStatusBarProps) {
  return (
    <header className="jg-ushell__header" aria-label="Jaeger toolbar">
      <div className="jg-ushell__header-start">
        <span className="jg-ushell__brand-name">{brandName}</span>
        <button
          type="button"
          className="jg-ushell__icon-btn jg-ushell__sidebar-toggle"
          aria-label="Toggle left sidebar"
          aria-pressed={leftSidebarOpen}
          aria-controls="jg-left-sidebar"
          title="Toggle left sidebar (⌘B)"
          onClick={onToggleLeftSidebar}
        >
          <svg width="16" height="16" viewBox="0 0 18 18" fill="none" stroke="currentColor" strokeWidth="1.5" aria-hidden="true">
            <rect x="2" y="2.5" width="14" height="13" rx="2.5" />
            <path d="M6.75 2.5v13" />
          </svg>
        </button>
        <button
          type="button"
          className="jg-ushell__icon-btn"
          aria-label="Quick Command"
          title="Search & quick commands (⌘K)"
          onClick={onOpenPalette}
        >
          <svg width="15" height="15" viewBox="0 0 18 18" fill="none" stroke="currentColor" strokeWidth="1.6" aria-hidden="true">
            <circle cx="8" cy="8" r="5" />
            <path d="M12 12l3.5 3.5" strokeLinecap="round" />
          </svg>
        </button>
        <span className="jg-ushell__crumb-sep" aria-hidden="true">/</span>
        <div className="jg-ushell__title">{currentViewLabel}</div>
        {historyState === "reconnecting" && (
          <span className="jg-pill" role="status">Reconnecting…</span>
        )}
      </div>
      <div className="jg-ushell__header-end">
        <button
          type="button"
          disabled={estopBusy}
          className={`jg-btn ${estopActive ? "jg-btn-danger" : ""}`}
          onClick={onToggleEstop}
        >
          {estopActive ? "E-STOP ON" : "E-Stop"}
        </button>
        <button
          type="button"
          className="jg-ushell__icon-btn jg-ushell__theme"
          onClick={onToggleTheme}
        >
          {theme === "dark" ? "Light" : "Dark"}
        </button>
        <button
          type="button"
          className="jg-ushell__icon-btn jg-ushell__sidebar-toggle"
          aria-label="Toggle right sidebar"
          aria-pressed={rightSidebarOpen}
          aria-controls="jg-right-sidebar"
          title="Toggle right sidebar (⌘.)"
          onClick={onToggleRightSidebar}
        >
          <svg width="16" height="16" viewBox="0 0 18 18" fill="none" stroke="currentColor" strokeWidth="1.5" aria-hidden="true">
            <rect x="2" y="2.5" width="14" height="13" rx="2.5" />
            <path d="M11.25 2.5v13" />
          </svg>
        </button>
      </div>
    </header>
  );
}
