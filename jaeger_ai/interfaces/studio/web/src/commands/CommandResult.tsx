import type { CommandResult as Result } from "./execute";
import "./commands.css";

export function CommandResult({
  result,
  busy,
  onAction,
  onClose,
}: {
  result: Result | null;
  busy: boolean;
  onAction: (run: () => void | Promise<void>) => void;
  onClose: () => void;
}) {
  if (!result)
    return busy ? (
      <div className="command-result" role="status">
        Running command…
      </div>
    ) : null;
  return (
    <section
      className="command-result"
      role={result.error ? "alert" : "region"}
      aria-label="Command result"
    >
      <header>
        <strong>{result.title}</strong>
        <button
          type="button"
          aria-label="Dismiss command result"
          onClick={onClose}
        >
          ×
        </button>
      </header>
      {result.text && <pre>{result.text}</pre>}
      {result.actions && (
        <div className="command-actions">
          {result.actions.map((action, i) => (
            <button
              key={i}
              type="button"
              disabled={busy}
              onClick={() => onAction(action.run)}
            >
              {action.label}
            </button>
          ))}
        </div>
      )}
    </section>
  );
}
