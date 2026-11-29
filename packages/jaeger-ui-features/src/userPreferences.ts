import { useSyncExternalStore } from "react";

const defaults = {
  completionAlerts: "Only when unfocused", approvalAlerts: "on", sound: "Default",
  mode: "System", background: "", foreground: "", accent: "Theme default", font: "System",
  predictions: "on", sendShortcut: "Enter", contextUsage: "on", voiceEnabled: "on",
  keepAwake: "off", microphone: "", speechVoice: "", speechLanguage: "",
};
type Key = keyof typeof defaults;
const prefix = "jaeger.webui.";
const changed = "jaeger-preference-change";
function subscribe(update: () => void) {
  window.addEventListener(changed, update);
  window.addEventListener("storage", update);
  return () => {
    window.removeEventListener(changed, update);
    window.removeEventListener("storage", update);
  };
}
export function readSetting(key: Key) {
  return window.localStorage.getItem(prefix + key) ?? defaults[key];
}
export function useSetting(key: Key): [string, (value: string) => void] {
  const value = useSyncExternalStore(subscribe, () => readSetting(key), () => defaults[key]);
  return [value, next => {
    window.localStorage.setItem(prefix + key, next);
    window.dispatchEvent(new Event(changed));
  }];
}

export { notifyRunEvent } from "./runNotifications";

function parseHexRgb(hex: string): [number, number, number] | null {
  const raw = hex.trim().replace(/^#/, "");
  const full = raw.length === 3 ? raw.split("").map((c) => c + c).join("") : raw;
  if (!/^[0-9a-fA-F]{6}$/.test(full)) return null;
  return [parseInt(full.slice(0, 2), 16), parseInt(full.slice(2, 4), 16), parseInt(full.slice(4, 6), 16)];
}

function relativeLuminance([r, g, b]: [number, number, number]): number {
  const lin = (c: number) => {
    const s = c / 255;
    return s <= 0.03928 ? s / 12.92 : Math.pow((s + 0.055) / 1.055, 2.4);
  };
  return 0.2126 * lin(r) + 0.7152 * lin(g) + 0.0722 * lin(b);
}

export function contrastRatio(hexA: string, hexB: string): number | null {
  const a = parseHexRgb(hexA);
  const b = parseHexRgb(hexB);
  if (!a || !b) return null;
  const l1 = relativeLuminance(a);
  const l2 = relativeLuminance(b);
  return (Math.max(l1, l2) + 0.05) / (Math.min(l1, l2) + 0.05);
}

/** Reject unreadable custom bg/fg combinations (e.g. black text on dark theme) so the UI always stays legible. */
export function resolveSafeThemeColors(
  theme: string,
  background: string,
  foreground: string,
): { bg: string; fg: string; contrastBlocked: boolean } {
  const isDark = theme === "dark";
  const defaultBg = isDark ? "#0b0e14" : "#eef0f4";
  const defaultFg = isDark ? "#eef2f8" : "#111827";
  const cleanBg = background.trim();
  const cleanFg = foreground.trim();
  if (!cleanBg && !cleanFg) return { bg: "", fg: "", contrastBlocked: false };

  const effBg = cleanBg || defaultBg;
  const effFg = cleanFg || defaultFg;
  const ratio = contrastRatio(effBg, effFg);
  if (ratio !== null && ratio < 4.5) {
    // Keep custom background if readable with opposite default foreground, otherwise revert both to theme defaults
    if (cleanBg && !cleanFg) {
      const darkRatio = contrastRatio(cleanBg, "#111827") ?? 0;
      const lightRatio = contrastRatio(cleanBg, "#eef2f8") ?? 0;
      return { bg: cleanBg, fg: lightRatio >= darkRatio ? "#eef2f8" : "#111827", contrastBlocked: true };
    }
    return { bg: "", fg: "", contrastBlocked: true };
  }
  return { bg: cleanBg, fg: cleanFg, contrastBlocked: false };
}
