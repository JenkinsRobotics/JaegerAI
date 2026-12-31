// Accessible character selector dialog for Workstream H (Avatar Home slate).
// Reuses the AetherStudio / Nexus modal dialog pattern: Escape to close, focus trap,
// Arrow/Home/End keyboard navigation, and focus restoration to the invoking trigger.

import { useEffect, useMemo, useRef, useState, type KeyboardEvent, type RefObject } from 'react';
import { Check, Search, Sparkles, X } from 'lucide-react';
import {
  resolveEffectiveRenderMode,
  type AvatarManifestCharacter,
} from './avatarSlateModel.ts';

export interface CharacterPickerProps {
  open: boolean;
  characters: readonly AvatarManifestCharacter[];
  selectedId: string;
  onSelect: (characterId: string) => void;
  onClose: () => void;
  triggerRef?: RefObject<HTMLButtonElement | null>;
}

export function CharacterPicker({
  open,
  characters,
  selectedId,
  onSelect,
  onClose,
  triggerRef,
}: CharacterPickerProps) {
  const dialogRef = useRef<HTMLDivElement>(null);
  const optionRefs = useRef<Array<HTMLButtonElement | null>>([]);
  const closeBtnRef = useRef<HTMLButtonElement>(null);
  const [query, setQuery] = useState('');

  useEffect(() => {
    if (!open) setQuery('');
  }, [open]);

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return characters;
    return characters.filter(
      (c) =>
        c.name.toLowerCase().includes(q) ||
        c.role.toLowerCase().includes(q) ||
        c.id.toLowerCase().includes(q),
    );
  }, [characters, query]);

  useEffect(() => {
    if (!open) return;
    const selectedIndex = Math.max(
      0,
      filtered.findIndex((c) => c.id === selectedId),
    );
    const target = optionRefs.current[selectedIndex] ?? closeBtnRef.current;
    target?.focus();
    return () => {
      triggerRef?.current?.focus();
    };
  }, [open, selectedId, triggerRef]);

  useEffect(() => {
    if (!open) return;
    const onKeyDown = (event: globalThis.KeyboardEvent) => {
      if (event.key === 'Escape') {
        event.preventDefault();
        onClose();
        return;
      }
      if (event.key === 'Tab' && dialogRef.current) {
        const focusables = dialogRef.current.querySelectorAll<HTMLElement>(
          'button:not([disabled]), input:not([disabled]), [href], [tabindex]:not([tabindex="-1"])',
        );
        if (focusables.length === 0) return;
        const first = focusables[0]!;
        const last = focusables[focusables.length - 1]!;
        const active = document.activeElement as HTMLElement | null;
        if (event.shiftKey && active === first) {
          event.preventDefault();
          last.focus();
        } else if (!event.shiftKey && active === last) {
          event.preventDefault();
          first.focus();
        }
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [open, onClose]);

  if (!open) return null;

  const handleOptionKeyDown = (index: number, event: KeyboardEvent<HTMLButtonElement>) => {
    if (filtered.length === 0) return;
    let nextIndex = -1;
    if (event.key === 'ArrowDown') nextIndex = (index + 1) % filtered.length;
    else if (event.key === 'ArrowUp') nextIndex = (index - 1 + filtered.length) % filtered.length;
    else if (event.key === 'Home') nextIndex = 0;
    else if (event.key === 'End') nextIndex = filtered.length - 1;
    if (nextIndex >= 0) {
      event.preventDefault();
      optionRefs.current[nextIndex]?.focus();
    }
  };

  return (
    <div
      className="jg-avatar-picker-backdrop"
      role="dialog"
      aria-modal="true"
      aria-labelledby="jg-character-picker-title"
      onClick={(event) => {
        if (event.target === event.currentTarget) onClose();
      }}
    >
      <div className="jg-avatar-picker-dialog" ref={dialogRef}>
        <div className="jg-avatar-picker-head">
          <div className="jg-avatar-picker-title-wrap">
            <Sparkles size={16} aria-hidden="true" />
            <h2 id="jg-character-picker-title">Choose character</h2>
          </div>
          <button
            ref={closeBtnRef}
            type="button"
            className="jg-avatar-picker-close"
            aria-label="Close character picker"
            onClick={onClose}
          >
            <X size={16} aria-hidden="true" />
          </button>
        </div>

        {characters.length > 6 ? (
          <label className="jg-avatar-picker-search">
            <Search size={14} aria-hidden="true" className="jg-avatar-picker-search-icon" />
            <input
              type="search"
              value={query}
              onChange={(event) => setQuery(event.target.value)}
              placeholder={`Search ${characters.length} characters…`}
              aria-label="Filter characters"
              className="jg-avatar-picker-search-input"
            />
          </label>
        ) : null}

        <ul className="jg-avatar-picker-list" role="listbox" aria-label="Available characters">
          {filtered.map((character, index) => {
            const isSelected = character.id === selectedId;
            const mode = resolveEffectiveRenderMode(character);
            const modeLabel = mode === 'vrm' ? 'VRM 3D' : mode === 'portrait' ? '2D Portrait' : 'Procedural';
            return (
              <li key={character.id} role="presentation">
                <button
                  ref={(el) => {
                    optionRefs.current[index] = el;
                  }}
                  type="button"
                  role="option"
                  aria-selected={isSelected}
                  className="jg-avatar-picker-option"
                  data-selected={isSelected ? 'true' : 'false'}
                  onClick={() => {
                    onSelect(character.id);
                    onClose();
                  }}
                  onKeyDown={(event) => handleOptionKeyDown(index, event)}
                >
                  <span className="jg-avatar-picker-option-lead">
                    {character.portraitUrl ? (
                      <img
                        src={character.portraitUrl}
                        alt=""
                        aria-hidden="true"
                        loading="lazy"
                        className="jg-avatar-picker-thumb"
                      />
                    ) : null}
                    <span className="jg-avatar-picker-option-main">
                      <span className="jg-avatar-picker-option-name">{character.name}</span>
                      <span className="jg-avatar-picker-option-meta">
                        {character.role} · {modeLabel} · {character.creator}
                      </span>
                    </span>
                  </span>
                  <span className="jg-avatar-picker-option-check" aria-hidden="true">
                    {isSelected ? <Check size={16} /> : null}
                  </span>
                </button>
              </li>
            );
          })}
        </ul>

        <p className="jg-avatar-picker-foot">
          Your local 2D portraits and verified assets. Camera stays off.
        </p>
      </div>
    </div>
  );
}
