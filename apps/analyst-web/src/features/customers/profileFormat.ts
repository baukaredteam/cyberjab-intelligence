export const KNOWN_PROFILE_KEYS: ReadonlySet<string> = new Set([
  "schema",
  "company",
  "updated",
  "sector",
  "geo",
  "platforms",
  "technologies",
  "website",
  "siem",
]);

export const APPROVAL_LABELS = {
  active: "Одобрено",
  inactive: "Одобрение неактивно",
  pending: "На рассмотрении",
} as const;

/** Unknown values are never guessed: the UI always says "неизвестно". */
export function displayValue(value: unknown): string {
  if (value === undefined || value === null || value === "") {
    return "неизвестно";
  }
  if (Array.isArray(value)) {
    return value.length > 0 ? value.map((item) => String(item)).join(", ") : "неизвестно";
  }
  if (typeof value === "object") {
    return JSON.stringify(value);
  }
  return String(value);
}

export function unknownKeys(content: Record<string, unknown>): string[] {
  return Object.keys(content)
    .filter((key) => !KNOWN_PROFILE_KEYS.has(key))
    .sort();
}
