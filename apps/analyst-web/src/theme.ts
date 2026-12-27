export type Theme = "light" | "dark";

export const THEME_STORAGE_KEY = "cyberjab.theme";

type StorageLike = Pick<Storage, "getItem" | "setItem">;
type ThemeRoot = Pick<Element, "setAttribute" | "removeAttribute">;

export function parseTheme(value: string | null | undefined): Theme {
  return value === "dark" ? "dark" : "light";
}

function defaultStorage(): StorageLike | null {
  try {
    return typeof localStorage !== "undefined" ? localStorage : null;
  } catch {
    return null;
  }
}

export function readStoredTheme(storage?: StorageLike | null): Theme {
  try {
    return parseTheme((storage ?? defaultStorage())?.getItem(THEME_STORAGE_KEY));
  } catch {
    return "light";
  }
}

export function storeTheme(theme: Theme, storage?: StorageLike | null): void {
  try {
    (storage ?? defaultStorage())?.setItem(THEME_STORAGE_KEY, theme);
  } catch {
    // Storage can be unavailable (private mode, quota); the toggle still works in memory.
  }
}

export function applyTheme(theme: Theme, root?: ThemeRoot | null): void {
  const target =
    root ?? (typeof document !== "undefined" ? document.documentElement : null);
  if (!target) {
    return;
  }
  if (theme === "dark") {
    target.setAttribute("data-theme", "dark");
  } else {
    target.removeAttribute("data-theme");
  }
}
