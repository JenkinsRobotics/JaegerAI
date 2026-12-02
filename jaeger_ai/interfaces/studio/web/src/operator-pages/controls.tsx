import { Children, cloneElement, isValidElement, useId, type ReactNode } from 'react';
export function Card({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="card">
      <h2>{title}</h2>
      {children}
    </section>
  );
}
export function Field({
  label,
  children,
  hint,
}: {
  label: string;
  children: ReactNode;
  hint?: string;
}) {
  const id = useId();
  const controls = (nodes: ReactNode): ReactNode =>
    Children.map(nodes, (child) => {
      if (!isValidElement<{ children?: ReactNode }>(child)) return child;
      if (["input", "select", "textarea"].includes(String(child.type)))
        return cloneElement(child, {
          id,
          "aria-label": label,
          "aria-describedby": hint ? `${id}-hint` : undefined,
        } as never);
      return child.props.children
        ? cloneElement(child, {}, controls(child.props.children))
        : child;
    });
  return (
    <div className="field">
      <label htmlFor={id}>{label}</label>
      {controls(children)}
      {hint && <small id={`${id}-hint`}>{hint}</small>}
    </div>
  );
}
export function Toggle({
  label,
  checked,
  onChange,
  disabled = false,
}: {
  label: string;
  checked: boolean;
  disabled?: boolean;
  onChange: (b: boolean) => void;
}) {
  return (
    <label className="toggle">
      <input
        type="checkbox"
        checked={checked}
        disabled={disabled}
        onChange={(e) => onChange(e.target.checked)}
      />
      <span>{label}</span>
    </label>
  );
}
export function Badge({
  children,
  tone = "",
}: {
  children: ReactNode;
  tone?: string;
}) {
  return <span className={`badge ${tone}`}>{children}</span>;
}
export const MARK = (
  <svg viewBox="0 0 64 64" aria-hidden="true">
    <rect width="64" height="64" rx="18" fill="currentColor" opacity=".12" />
    <rect x="14" y="20" width="13" height="24" rx="6" fill="currentColor" />
    <rect x="37" y="20" width="13" height="24" rx="6" fill="currentColor" />
  </svg>
);
