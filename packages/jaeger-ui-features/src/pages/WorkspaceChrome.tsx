import type { ReactNode } from "react";

export interface StatItem {
  label: string;
  value: string | number;
  tone?: "default" | "accent" | "ok" | "warn" | "danger";
}

export function PageHeader({
  eyebrow,
  title,
  subtitle,
  icon,
  actions,
}: {
  eyebrow?: string;
  title: string;
  subtitle?: string;
  icon?: ReactNode;
  actions?: ReactNode;
}) {
  return (
    <header className="jg-page-hero">
      <div className="jg-page-hero-copy">
        {eyebrow && (
          <div className="jg-page-eyebrow">
            {icon && <span className="jg-page-eyebrow-icon" aria-hidden="true">{icon}</span>}
            <span>{eyebrow}</span>
          </div>
        )}
        <h2 className="jg-page-title">{title}</h2>
        {subtitle && <p className="jg-page-subtitle">{subtitle}</p>}
      </div>
      {actions && <div className="jg-page-hero-actions">{actions}</div>}
    </header>
  );
}

export function StatGrid({ items }: { items: StatItem[] }) {
  return (
    <div className="jg-stat-grid">
      {items.map((item) => (
        <div key={item.label} className={`jg-stat-tile is-${item.tone ?? "default"}`}>
          <span className="jg-stat-label">{item.label}</span>
          <strong className="jg-stat-value">{item.value}</strong>
        </div>
      ))}
    </div>
  );
}

export function SectionCard({
  title,
  subtitle,
  right,
  children,
  className = "",
}: {
  title?: string;
  subtitle?: string;
  right?: ReactNode;
  children: ReactNode;
  className?: string;
}) {
  return (
    <section className={`jg-card jg-glass-card ${className}`.trim()}>
      {(title || right) && (
        <div className="jg-section-head">
          <div className="jg-section-head-copy">
            {title && <h3>{title}</h3>}
            {subtitle && <p className="jg-muted">{subtitle}</p>}
          </div>
          {right && <div className="jg-section-head-actions">{right}</div>}
        </div>
      )}
      {children}
    </section>
  );
}

export function EmptyState({
  icon,
  title,
  description,
  action,
}: {
  icon?: ReactNode;
  title: string;
  description: string;
  action?: ReactNode;
}) {
  return (
    <div className="jg-empty-state">
      {icon && <div className="jg-empty-state-icon" aria-hidden="true">{icon}</div>}
      <strong>{title}</strong>
      <p className="jg-muted">{description}</p>
      {action}
    </div>
  );
}

export function StatusBadge({
  children,
  tone = "default",
}: {
  children: ReactNode;
  tone?: "default" | "accent" | "ok" | "warn" | "danger";
}) {
  return <span className={`jg-pill jg-pill--${tone}`}>{children}</span>;
}
