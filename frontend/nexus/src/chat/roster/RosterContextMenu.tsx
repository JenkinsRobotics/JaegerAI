// Accessible right-click and keyboard-reachable context menu for Workstream D.
// Roving keyboard navigation adapted from AetherStudio/core/ui/src/ListBox.tsx
// (Apache-2.0, Copyright Jonathan Jenkins and Jenkins Robotics).
import { useEffect, useRef, useState, type KeyboardEvent } from 'react';
import { createPortal } from 'react-dom';
import { Archive, Eye, MessageSquare, Pin, PinOff, Trash2 } from 'lucide-react';
import {
  buildContextActions,
  type RosterContextActionId,
  type RosterContextActionItem,
  type RosterContextTarget,
} from './roster-context-model.ts';

export {
  buildContextActions,
  type RosterContextActionId,
  type RosterContextActionItem,
  type RosterContextTarget,
};

export interface RosterContextMenuProps {
  target: RosterContextTarget;
  x: number;
  y: number;
  onAction: (action: RosterContextActionId, target: RosterContextTarget) => void;
  onClose: () => void;
}

function actionIcon(id: RosterContextActionId, pinned: boolean) {
  switch (id) {
    case 'pin':
      return pinned ? <PinOff size={13} aria-hidden="true" /> : <Pin size={13} aria-hidden="true" />;
    case 'open_chat':
      return <MessageSquare size={13} aria-hidden="true" />;
    case 'see_work':
      return <Eye size={13} aria-hidden="true" />;
    case 'retire':
      return <Trash2 size={13} aria-hidden="true" />;
    case 'archive':
      return <Archive size={13} aria-hidden="true" />;
  }
}

export function RosterContextMenu({ target, x, y, onAction, onClose }: RosterContextMenuProps) {
  const actions = buildContextActions(target);
  const enabledIndices = actions.map((a, i) => (a.disabled ? -1 : i)).filter((i) => i >= 0);
  const [focusIdx, setFocusIdx] = useState<number>(enabledIndices[0] ?? 0);
  const menuRef = useRef<HTMLDivElement>(null);
  const btnRefs = useRef<Array<HTMLButtonElement | null>>([]);

  useEffect(() => {
    btnRefs.current[focusIdx]?.focus();
  }, [focusIdx]);

  useEffect(() => {
    const onPointerDown = (e: PointerEvent) => {
      if (!menuRef.current?.contains(e.target as Node)) onClose();
    };
    const onKeyDown = (e: globalThis.KeyboardEvent) => {
      if (e.key === 'Escape') {
        e.preventDefault();
        e.stopPropagation();
        onClose();
      }
    };
    window.addEventListener('pointerdown', onPointerDown, true);
    window.addEventListener('keydown', onKeyDown, true);
    return () => {
      window.removeEventListener('pointerdown', onPointerDown, true);
      window.removeEventListener('keydown', onKeyDown, true);
    };
  }, [onClose]);

  const moveFocus = (delta: number) => {
    if (enabledIndices.length === 0) return;
    const pos = Math.max(0, enabledIndices.indexOf(focusIdx));
    setFocusIdx(enabledIndices[(pos + delta + enabledIndices.length) % enabledIndices.length]);
  };

  const onMenuKeyDown = (e: KeyboardEvent<HTMLDivElement>) => {
    if (e.key === 'ArrowDown') { e.preventDefault(); moveFocus(1); }
    else if (e.key === 'ArrowUp') { e.preventDefault(); moveFocus(-1); }
    else if (e.key === 'Home' && enabledIndices.length > 0) { e.preventDefault(); setFocusIdx(enabledIndices[0]); }
    else if (e.key === 'End' && enabledIndices.length > 0) { e.preventDefault(); setFocusIdx(enabledIndices[enabledIndices.length - 1]); }
  };

  const clampedX = typeof window !== 'undefined' ? Math.max(8, Math.min(x, window.innerWidth - 196)) : x;
  const clampedY = typeof window !== 'undefined' ? Math.max(8, Math.min(y, window.innerHeight - 210)) : y;

  const node = (
    <div
      ref={menuRef}
      className="jg-roster-menu"
      role="menu"
      aria-label={'Actions for ' + target.label}
      style={{ left: clampedX + 'px', top: clampedY + 'px' }}
      onKeyDown={onMenuKeyDown}
    >
      {actions.map((item, idx) => (
        <button
          key={item.id}
          ref={(el) => { btnRefs.current[idx] = el; }}
          type="button"
          role="menuitem"
          className={'jg-roster-menu-item' + (item.destructive ? ' jg-roster-menu-item--danger' : '')}
          disabled={item.disabled}
          tabIndex={idx === focusIdx ? 0 : -1}
          onClick={() => { onAction(item.id, target); onClose(); }}
        >
          {actionIcon(item.id, target.pinned)}
          <span>{item.label}</span>
        </button>
      ))}
    </div>
  );

  if (typeof document !== 'undefined' && document.body) {
    return createPortal(node, document.body);
  }
  return node;
}
