import type { ReactNode } from 'react';
import './tab-bar.css';

export interface TabItem<T extends string = string> {
  id: T;
  label: string;
  icon?: ReactNode;
  count?: number;
}

export interface TabBarProps<T extends string = string> {
  tabs: readonly TabItem<T>[];
  active: T;
  onSelect: (id: T) => void;
  ariaLabel?: string;
  className?: string;
}

export function TabBar<T extends string = string>({
  tabs,
  active,
  onSelect,
  ariaLabel = 'Section tabs',
  className,
}: TabBarProps<T>) {
  return (
    <nav className={className ? 'jg-tab-bar ' + className : 'jg-tab-bar'} role="tablist" aria-label={ariaLabel}>
      {tabs.map((tab) => {
        const selected = tab.id === active;
        return (
          <button
            key={tab.id}
            type="button"
            role="tab"
            aria-selected={selected}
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
      })}
    </nav>
  );
}
