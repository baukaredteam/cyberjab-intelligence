import { describe, expect, it } from "vitest";

import {
  applyTheme,
  parseTheme,
  readStoredTheme,
  storeTheme,
  THEME_STORAGE_KEY,
} from "./theme";

function memoryStorage(initial: Record<string, string> = {}) {
  const values = new Map(Object.entries(initial));
  return {
    values,
    getItem: (key: string) => values.get(key) ?? null,
    setItem: (key: string, value: string) => {
      values.set(key, value);
    },
  };
}

function memoryRoot() {
  const attributes = new Map<string, string>();
  return {
    attributes,
    setAttribute: (name: string, value: string) => {
      attributes.set(name, value);
    },
    removeAttribute: (name: string) => {
      attributes.delete(name);
    },
  };
}

describe("theme state", () => {
  it("defaults to light for missing or unknown values", () => {
    expect(parseTheme(null)).toBe("light");
    expect(parseTheme(undefined)).toBe("light");
    expect(parseTheme("")).toBe("light");
    expect(parseTheme("light")).toBe("light");
    expect(parseTheme("dark")).toBe("dark");
    expect(readStoredTheme(memoryStorage())).toBe("light");
  });

  it("reads the stored dark preference and persists the toggle", () => {
    const storage = memoryStorage();
    expect(readStoredTheme(storage)).toBe("light");
    storeTheme("dark", storage);
    expect(storage.values.get(THEME_STORAGE_KEY)).toBe("dark");
    expect(readStoredTheme(storage)).toBe("dark");
    storeTheme("light", storage);
    expect(storage.values.get(THEME_STORAGE_KEY)).toBe("light");
  });

  it("falls back to light when storage throws", () => {
    const broken = {
      getItem: () => {
        throw new Error("denied");
      },
      setItem: () => {
        throw new Error("denied");
      },
    };
    expect(readStoredTheme(broken)).toBe("light");
    expect(() => storeTheme("dark", broken)).not.toThrow();
  });

  it("sets data-theme=dark on the root only for dark and removes it for light", () => {
    const root = memoryRoot();
    applyTheme("light", root);
    expect(root.attributes.has("data-theme")).toBe(false);
    applyTheme("dark", root);
    expect(root.attributes.get("data-theme")).toBe("dark");
    applyTheme("light", root);
    expect(root.attributes.has("data-theme")).toBe(false);
  });

  it("is a no-op without a document root (SSR)", () => {
    expect(() => applyTheme("dark", null)).not.toThrow();
  });
});
