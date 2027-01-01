import { useLayoutEffect, useRef } from 'react';
import type { HTMLAttributes, MouseEvent, ReactNode } from 'react';
import { X } from 'lucide-react';
import './tab-bar.css';

export interface TabItem<T extends string = string> {
  id: T;
  label: string;
  icon?: ReactNode;
  count?: number;
  title?: string;
  ariaLabel?: string;
  canClose?: boolean;
  closeDisabled?: boolean;
  closeLabel?: string;
  onContextMenu?: (event: MouseEvent<HTMLButtonElement>) => void;
  dragProps?: HTMLAttributes<HTMLDivElement>;
}

export interface TabBarProps<T extends string = string> {
  tabs: readonly TabItem<T>[];
  active: T;
  onSelect: (id: T) => void;
  onClose?: (id: T) => void;
  ariaLabel?: string;
  className?: string;
  trailing?: ReactNode;
}

export function TabBar<T extends string = string>({
  tabs,
  active,
  onSelect,
  onClose,
  ariaLabel = 'Section tabs',
  className,
  trailing,
}: TabBarProps<T>) {
  const strip = useRef<HTMLElement>(null);
  useLayoutEffect(() => {
    const root = strip.current;
    if (!root) return;
    const reveal = () => {
      const tab = root.querySelector<HTMLElement>('[aria-selected=true]');
      if (!tab || root.scrollWidth <= root.clientWidth) return;
      const parent = root.getBoundingClientRect();
      const item = (tab.closest('.jg-tab-item-wrap') ?? tab).getBoundingClientRect();
      if (item.right > parent.right) root.scrollLeft += item.right - parent.right;
      if (item.left < parent.left) root.scrollLeft -= parent.left - item.left;
    };
    reveal();
    const observer = new ResizeObserver(reveal);
    observer.observe(root);
    return () => observer.disconnect();
  }, [active, tabs.length]);
  return (
    <nav ref={strip} className={className ? 'jg-tab-bar ' + className : 'jg-tab-bar'} role="tablist" aria-label={ariaLabel}>
      {tabs.map((tab, index) => {
        const selected = tab.id === active;
        const showClose = Boolean(onClose && tab.canClose);
        const button = (
          <button
            key={showClose ? undefined : tab.id}
            type="button"
            role="tab"
            title={tab.title}
            aria-label={tab.ariaLabel}
            aria-selected={selected}
            tabIndex={selected ? 0 : -1}
            onContextMenu={tab.onContextMenu}
            onKeyDown={(event) => {
              if (tabs.length === 0) return;
              const next =
                event.key === 'Home'
                  ? 0
                  : event.key === 'End'
                    ? tabs.length - 1
                    : event.key === 'ArrowRight'
                      ? (index + 1) % tabs.length
                      : event.key === 'ArrowLeft'
                        ? (index + tabs.length - 1) % tabs.length
                        : -1;
              const target = tabs[next];
              if (!target) return;
              event.preventDefault();
              const root = event.currentTarget.closest('[role="tablist"]');
              root?.querySelectorAll<HTMLButtonElement>('[role="tab"]')[next]?.focus();
              onSelect(target.id);
            }}
            className="jg-tab-btn"
            onClick={() => onSelect(tab.id)}
          >
            {tab.icon}
            <span>{tab.label}</span>
            {typeof tab.count === 'number' && tab.count > 0 ? (
              <span className="jg-tab-count">{tab.count}</span>
            ) : null}
          </button>
        );

        if (!showClose && !tab.dragProps) {
          return button;
        }

        return (
          <div
            key={tab.id}
            role="presentation"
            className="jg-tab-item-wrap"
            data-active={selected || undefined}
            {...(tab.dragProps ?? {})}
          >
            {button}
            {showClose ? (
              <button
                type="button"
                className="jg-tab-close"
                aria-label={tab.closeLabel || `Close ${tab.label} tab`}
                disabled={Boolean(tab.closeDisabled)}
                onKeyDown={(e) => e.stopPropagation()}
                onClick={(e) => {
                  e.stopPropagation();
                  onClose?.(tab.id);
                }}
              >
                <X size={12} aria-hidden="true" />
              </button>
            ) : null}
          </div>
        );
      })}
      {trailing}
    </nav>
  );
}
