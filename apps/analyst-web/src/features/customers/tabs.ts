export type OrganizationTabKey = "overview" | "profile" | "pir" | "sources" | "history";

export type OrganizationTab = {
  readonly key: OrganizationTabKey;
  readonly label: string;
};

/** Tabs of the organization detail card (AC-28). */
export const ORGANIZATION_TABS: readonly OrganizationTab[] = [
  { key: "overview", label: "Обзор" },
  { key: "profile", label: "Профиль" },
  { key: "pir", label: "PIR" },
  { key: "sources", label: "Источники и поля" },
  { key: "history", label: "История" },
];

export const MOVEMENT_KEYS: ReadonlySet<string> = new Set([
  "ArrowLeft",
  "ArrowRight",
  "Home",
  "End",
]);

/**
 * Roving-tabindex navigation for a horizontal tab list. Returns the index
 * that should receive focus; unknown keys keep the current index.
 */
export function nextTabIndex(current: number, key: string, length: number): number {
  if (length <= 0) {
    return 0;
  }
  if (!MOVEMENT_KEYS.has(key)) {
    return current;
  }
  if (key === "Home") {
    return 0;
  }
  if (key === "End") {
    return length - 1;
  }
  const offset = key === "ArrowRight" ? 1 : -1;
  return (current + offset + length) % length;
}
