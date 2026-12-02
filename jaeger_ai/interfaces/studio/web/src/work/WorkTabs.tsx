export const workViews = [
  ["board", "Work board"],
  ["efficiency", "Agent OEE"],
  ["workspace", "Files"],
  ["tasks", "Tasks"],
  ["goals", "Goals"],
  ["subagents", "Sub-agents"],
  ["cadence", "Autonomy"],
  ["proposals", "Proposals"],
] as const;
export function WorkTabs({
  current,
  onSelect,
}: {
  current: string;
  onSelect?: (id: string) => void;
}) {
  return (
    <nav className="space-tabs" aria-label="Agent space views">
      {workViews.map(([id, label]) => (
        <button
          key={id}
          aria-current={current === id ? "page" : undefined}
          onClick={() => (onSelect ? onSelect(id) : (location.hash = id))}
        >
          {label}
        </button>
      ))}
    </nav>
  );
}
