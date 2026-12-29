// Shared consistent Empty / Loading / Error state components across Nexus views.
// Uses --jg-* design tokens only; WCAG 2.2 AA contrast and reduced-motion aware.

import type { ReactNode } from 'react';
import { AlertTriangle, Inbox, Loader2, RefreshCw } from 'lucide-react';
import './view-state.css';

export interface ViewStateAction {
  label: string;
  onClick: () => void;
  disabled?: boolean;
}

export interface ViewLoadingStateProps {
  title?: string;
  detail?: string;
  compact?: boolean;
}

export function ViewLoadingState({
  title = 'Loading…',
  detail,
  compact = false,
}: ViewLoadingStateProps) {
  return (
    <div
      className={compact ? 'jg-view-state jg-view-state--compact jg-view-state--loading' : 'jg-view-state jg-view-state--loading'}
      role="status"
      aria-live="polite"
    >
      <span className="jg-view-state-icon" aria-hidden="true">
        <Loader2 size={compact ? 16 : 20} className="jg-view-state-spinner" />
      </span>
      <div className="jg-view-state-body">
        <p className="jg-view-state-title">{title}</p>
        {detail ? <p className="jg-view-state-detail">{detail}</p> : null}
      </div>
    </div>
  );
}

export interface ViewEmptyStateProps {
  title: string;
  description?: string;
  icon?: ReactNode;
  action?: ViewStateAction;
  compact?: boolean;
}

export function ViewEmptyState({
  title,
  description,
  icon,
  action,
  compact = false,
}: ViewEmptyStateProps) {
  return (
    <div
      className={compact ? 'jg-view-state jg-view-state--compact jg-view-state--empty' : 'jg-view-state jg-view-state--empty'}
      role="status"
    >
      <span className="jg-view-state-icon" aria-hidden="true">
        {icon ?? <Inbox size={compact ? 18 : 22} />}
      </span>
      <div className="jg-view-state-body">
        <p className="jg-view-state-title">{title}</p>
        {description ? <p className="jg-view-state-detail">{description}</p> : null}
      </div>
      {action ? (
        <button
          type="button"
          className="jg-view-state-btn"
          onClick={action.onClick}
          disabled={action.disabled}
        >
          {action.label}
        </button>
      ) : null}
    </div>
  );
}

export interface ViewErrorStateProps {
  title?: string;
  message: string;
  onRetry?: () => void;
  retryLabel?: string;
  compact?: boolean;
}

export function ViewErrorState({
  title = 'Something went wrong',
  message,
  onRetry,
  retryLabel = 'Try again',
  compact = false,
}: ViewErrorStateProps) {
  return (
    <div
      className={compact ? 'jg-view-state jg-view-state--compact jg-view-state--error' : 'jg-view-state jg-view-state--error'}
      role="alert"
    >
      <span className="jg-view-state-icon jg-view-state-icon--error" aria-hidden="true">
        <AlertTriangle size={compact ? 16 : 20} />
      </span>
      <div className="jg-view-state-body">
        <p className="jg-view-state-title">{title}</p>
        <p className="jg-view-state-detail">{message}</p>
      </div>
      {onRetry ? (
        <button type="button" className="jg-view-state-btn" onClick={onRetry}>
          <RefreshCw size={13} aria-hidden="true" />
          <span>{retryLabel}</span>
        </button>
      ) : null}
    </div>
  );
}

export { resolveViewState, type ViewStateKind } from './viewStateModel.ts';
