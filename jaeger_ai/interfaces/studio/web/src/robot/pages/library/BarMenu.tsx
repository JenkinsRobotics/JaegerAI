// A toolbar button that opens a short menu of mutually exclusive choices.
import { useId, useLayoutEffect, useRef, useState, type KeyboardEvent } from 'react';
import { Icon } from '../../../app-shell/AppShell';

type MenuProps<T extends string> = {
  label: string;
  icon: string;
  text?: string;
  value: T;
  options: { id: T; label: string; icon?: string }[];
  onChoose: (id: T) => void;
};

export function BarMenu<T extends string>({ label, icon, text, value, options, onChoose }: MenuProps<T>) {
  const id = useId();
  const [open, setOpen] = useState(false);
  const trigger = useRef<HTMLButtonElement>(null);
  const menu = useRef<HTMLSpanElement>(null);
  const initialFocus = useRef(0);

  useLayoutEffect(() => {
    if (open) menu.current?.querySelectorAll('button')[initialFocus.current]?.focus();
  }, [open]);

  function close(focusTrigger = false) {
    setOpen(false);
    if (focusTrigger) trigger.current?.focus();
  }

  function openMenu(index: number) {
    initialFocus.current = index;
    setOpen(true);
  }

  function onKeyDown(event: KeyboardEvent<HTMLSpanElement>) {
    if (event.target === trigger.current && (event.key === 'ArrowDown' || event.key === 'ArrowUp')) {
      event.preventDefault();
      const index = event.key === 'ArrowDown' ? 0 : options.length - 1;
      if (open) menu.current?.querySelectorAll('button')[index]?.focus();
      else openMenu(index);
      return;
    }
    if (!open) return;
    if (event.key === 'Escape') {
      event.preventDefault();
      event.stopPropagation();
      close(true);
      return;
    }
    const buttons = Array.from(menu.current?.querySelectorAll('button') ?? []);
    const current = buttons.findIndex(button => button === event.target);
    if (current < 0) return;
    const positions: Record<string, number | undefined> = {
      ArrowDown: (current + 1) % buttons.length,
      ArrowUp: (current + buttons.length - 1) % buttons.length,
      Home: 0,
      End: buttons.length - 1,
    };
    const next = positions[event.key];
    if (next === undefined) return;
    event.preventDefault();
    buttons[next]?.focus();
  }

  return (
    <span className="bar-menu" onBlur={e => { if (!e.currentTarget.contains(e.relatedTarget)) close(); }} onKeyDown={onKeyDown}>
      <button
        ref={trigger}
        id={`${id}-trigger`}
        type="button"
        className="bar-button"
        aria-label={label}
        aria-haspopup="menu"
        aria-expanded={open}
        aria-controls={open ? `${id}-menu` : undefined}
        onClick={() => {
          if (open) close(true);
          else openMenu(Math.max(0, options.findIndex(option => option.id === value)));
        }}
      >
        <Icon name={icon} />{text ? <span>{text}</span> : null}<Icon name="chevron-right" />
      </button>
      {open && (
        <span ref={menu} id={`${id}-menu`} className="bar-pop" role="menu" aria-labelledby={`${id}-trigger`}>
          {options.map(option => (
            <button
              key={option.id}
              type="button"
              role="menuitemradio"
              aria-checked={option.id === value}
              tabIndex={-1}
              onClick={() => { onChoose(option.id); close(true); }}
            >
              <i aria-hidden="true">{option.id === value ? '✓' : ''}</i>
              {option.icon && <Icon name={option.icon} />}
              {option.label}
            </button>
          ))}
        </span>
      )}
    </span>
  );
}
