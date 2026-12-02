/** A settings page as Codex lays one out: a title and a line about it, then sections of rows with the name and
 *  its explanation on the left and the control on the right. Cards, fields and toggles inside take that form (settings.css). */
import type { ReactNode } from "react";
import "./settings.css";

export function SettingsPage({ title, hint, children }: { title: string; hint?: string; children: ReactNode }) {
  return <div className="settings-page">
    {/* The page's heading for screen readers is the shell's; this is its visible form. */}
    <header aria-hidden="true"><p className="settings-title">{title}</p>{hint ? <p>{hint}</p> : null}</header>
    {children}
  </div>;
}
