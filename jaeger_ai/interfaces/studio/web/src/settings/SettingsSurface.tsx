import type { ReactNode } from "react";
import { settingsTarget } from "./catalog";
/** Keep shared controls in Settings; only an explicit rail selection changes section. */
export function SettingsSurface({ children }: { children: ReactNode }) {
  return (
    <div
      className="settings-surface"
      onClickCapture={(event) => {
        const link = (event.target as Element).closest?.('a[href^="#"]');
        const page = link?.getAttribute("href")?.slice(1);
        if (!page) return;
        const target = settingsTarget(page);
        if (target !== page) {
          event.preventDefault();
          location.hash = target;
        }
      }}
    >
      {children}
    </div>
  );
}
