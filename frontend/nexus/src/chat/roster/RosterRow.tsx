// Accessible roster row component for Lead, Active, Group, Teammate, and nested Worker items.
// List option semantics adapted from AetherStudio/core/ui/src/ListBox.tsx
// (Apache-2.0, Copyright Jonathan Jenkins and Jenkins Robotics).
import type { KeyboardEvent, MouseEvent, ReactNode } from 'react';
import { ChevronDown, Ellipsis, Pin } from 'lucide-react';
import type { RosterStatus } from '../../gateway/rosterTypes.ts';

export interface RosterRowProps {
  title: string;
  subtitle?: string | null;
  status: RosterStatus;
  statusLabel: string;
  failed?: boolean;
  pinned?: boolean;
  selected?: boolean;
  nested?: boolean;
  expandable?: boolean;
  expanded?: boolean;
  leading?: ReactNode;
  onSelect: () => void;
  onToggleExpand?: () => void;
  onOpenMenu: (x: number, y: number) => void;
}

export function RosterRow({
  title,
  subtitle,
  status,
  statusLabel,
  failed,
  pinned,
  selected,
  nested,
  expandable,
  expanded,
  leading,
  onSelect,
  onToggleExpand,
  onOpenMenu,
}: RosterRowProps) {
  const handleContextMenu = (e: MouseEvent<HTMLDivElement>) => {
    e.preventDefault();
    onOpenMenu(e.clientX, e.clientY);
  };

  const handleKeyDown = (e: KeyboardEvent<HTMLDivElement>) => {
    if (e.key === 'ContextMenu' || (e.shiftKey && e.key === 'F10')) {
      e.preventDefault();
      const rect = e.currentTarget.getBoundingClientRect();
      onOpenMenu(rect.right - 12, rect.bottom);
    } else if (e.key === 'ArrowRight' && expandable && !expanded && onToggleExpand) {
      e.preventDefault();
      onToggleExpand();
    } else if (e.key === 'ArrowLeft' && expandable && expanded && onToggleExpand) {
      e.preventDefault();
      onToggleExpand();
    }
  };

  const statusTone = failed ? 'stalled' : status;

  return (
    <div
      className={
        'jg-roster-row' +
        (selected ? ' jg-roster-row--selected' : '') +
        (nested ? ' jg-roster-row--nested' : '')
      }
      role="option"
      aria-selected={Boolean(selected)}
      data-status={statusTone}
      onContextMenu={handleContextMenu}
      onKeyDown={handleKeyDown}
    >
      <button
        type="button"
        className="jg-roster-row-main"
        onClick={onSelect}
        title={title}
      >
        {leading ? <span className="jg-roster-row-leading">{leading}</span> : null}
        <span className="jg-roster-row-text">
          <span className="jg-roster-row-title-line">
            {pinned ? <Pin size={11} className="jg-roster-pin" aria-label="Pinned" /> : null}
            <span className="jg-roster-row-title">{title}</span>
          </span>
          <span className="jg-roster-row-sub">
            <span className="jg-roster-status-dot" data-status={statusTone} aria-hidden="true" />
            <span className="jg-roster-status-label" data-status={statusTone}>
              {statusLabel}
            </span>
            {subtitle ? <span className="jg-roster-sub-sep" aria-hidden="true">·</span> : null}
            {subtitle ? <span className="jg-roster-sub-extra">{subtitle}</span> : null}
          </span>
        </span>
      </button>
      <span className="jg-roster-row-tools">
        {expandable && onToggleExpand ? (
          <button
            type="button"
            className="jg-roster-icon-btn"
            aria-expanded={Boolean(expanded)}
            aria-label={(expanded ? 'Collapse ' : 'Expand ') + title}
            onClick={(e) => {
              e.stopPropagation();
              onToggleExpand();
            }}
          >
            <ChevronDown
              size={13}
              className={'jg-roster-caret' + (expanded ? '' : ' jg-roster-caret--folded')}
              aria-hidden="true"
            />
          </button>
        ) : null}
        <button
          type="button"
          className="jg-roster-icon-btn jg-roster-menu-trigger"
          aria-haspopup="menu"
          aria-label={'Actions for ' + title}
          onClick={(e) => {
            e.stopPropagation();
            const rect = e.currentTarget.getBoundingClientRect();
            onOpenMenu(rect.left, rect.bottom + 4);
          }}
        >
          <Ellipsis size={13} aria-hidden="true" />
        </button>
      </span>
    </div>
  );
}
