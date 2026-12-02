import { useEffect, useId, useState, type KeyboardEvent } from "react";
import { suggestions } from "./catalog";
import "./commands.css";

export function useCommandCompletion(
  draft: string,
  change: (text: string) => void,
  enabled = true,
) {
  const id = useId();
  const [index, setIndex] = useState(0),
    [dismissed, setDismissed] = useState<string | null>(null);
  const matches = !enabled || dismissed === draft ? [] : suggestions(draft);
  const selected = Math.min(index, Math.max(0, matches.length - 1));
  useEffect(() => {
    setIndex(0);
    setDismissed(null);
  }, [draft]);
  useEffect(() => {
    document
      .getElementById(`${id}-${selected}`)
      ?.scrollIntoView?.({ block: "nearest" });
  }, [id, selected]);
  const choose = (position: number) => {
    const command = matches[position];
    if (command) {
      const next = `/${command.name}${command.args ? " " : ""}`;
      change(next);
      setDismissed(next);
    }
  };
  const key = (event: KeyboardEvent) => {
    if (
      !matches.length ||
      event.nativeEvent.isComposing ||
      event.altKey ||
      event.ctrlKey ||
      event.metaKey
    )
      return false;
    if (event.key === "Escape") {
      event.preventDefault();
      event.stopPropagation();
      setDismissed(draft);
      return true;
    }
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      setIndex(
        (selected + (event.key === "ArrowDown" ? 1 : -1) + matches.length) %
          matches.length,
      );
      return true;
    }
    if (
      event.key === "Tab" ||
      (event.key === "Enter" &&
        !event.shiftKey &&
        draft.trim() !== `/${matches[selected].name}`)
    ) {
      event.preventDefault();
      choose(selected);
      return true;
    }
    return false;
  };
  return {
    key,
    inputProps: {
      role: "combobox" as const,
      "aria-autocomplete": "list" as const,
      "aria-expanded": !!matches.length,
      "aria-controls": matches.length ? id : undefined,
      "aria-activedescendant": matches.length ? `${id}-${selected}` : undefined,
    },
    menu: matches.length ? (
      <div
        className="command-completion"
        id={id}
        role="listbox"
        aria-label="Chat commands"
      >
        {matches.map((command, i) => (
          <button
            type="button"
            role="option"
            id={`${id}-${i}`}
            aria-selected={i === selected}
            tabIndex={-1}
            key={command.name}
            onMouseDown={(e) => e.preventDefault()}
            onClick={() => choose(i)}
          >
            <span>
              <b>/{command.name}</b>
              {command.args && <small> {command.args}</small>}
            </span>
            <span>{command.hint}</span>
          </button>
        ))}
      </div>
    ) : null,
  };
}
