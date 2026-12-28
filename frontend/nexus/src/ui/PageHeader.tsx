import type { ReactNode } from 'react';
import './page-header.css';

export interface PageHeaderProps {
  title: string;
  subtitle?: string;
  badge?: ReactNode;
  actions?: ReactNode;
  className?: string;
}

export function PageHeader({ title, subtitle, badge, actions, className }: PageHeaderProps) {
  return (
    <header className={className ? 'jg-page-header ' + className : 'jg-page-header'}>
      <div className="jg-page-header-titles">
        <div className="jg-page-header-row">
          <h1 className="jg-page-header-title">{title}</h1>
          {badge ? <span className="jg-page-header-badge">{badge}</span> : null}
        </div>
        {subtitle ? <p className="jg-page-header-subtitle">{subtitle}</p> : null}
      </div>
      {actions ? <div className="jg-page-header-actions">{actions}</div> : null}
    </header>
  );
}
