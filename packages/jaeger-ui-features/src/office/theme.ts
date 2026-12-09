export type OfficeTheme = "studio" | "observatory";

export function officeAsset(relPath: string): string {
  const clean = relPath.replace(/^\.?\//, "");
  if (typeof location !== "undefined" && location.pathname.startsWith("/experience")) {
    return `./${clean}`;
  }
  return `/experience/${clean}`;
}

export const OFFICE_THEMES = {
  studio: { label: "Studio", overview: officeAsset("office/hq-floorplan.jpg") },
  observatory: { label: "Observatory Command", overview: officeAsset("office/themes/observatory/command-office.jpg") },
} as const;

export const ARCHIVIST_FRAME = officeAsset("office/themes/observatory/officer-lineup.jpg");

export function officeThemeOf(value: string | null): OfficeTheme {
  return value === "observatory" ? "observatory" : "studio";
}

export function hasObservatoryOfficer(theme: OfficeTheme, botId: string): boolean {
  return theme === "observatory" && botId === "researcher";
}
