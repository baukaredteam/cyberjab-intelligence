import { useEffect, useState } from "react";

import { applyTheme, readStoredTheme, storeTheme, type Theme } from "../theme";

/** Light theme is the default; dark is an explicit, persisted choice. */
export function ThemeToggle() {
  const [theme, setTheme] = useState<Theme>(() => readStoredTheme());

  useEffect(() => {
    applyTheme(theme);
  }, [theme]);

  const dark = theme === "dark";
  return (
    <button
      type="button"
      className="theme-toggle"
      data-testid="theme-toggle"
      aria-label={dark ? "Светлая тема" : "Тёмная тема"}
      aria-pressed={dark}
      title={dark ? "Переключить на светлую тему" : "Переключить на тёмную тему"}
      onClick={() => {
        const next: Theme = dark ? "light" : "dark";
        setTheme(next);
        storeTheme(next);
        applyTheme(next);
      }}
    >
      {dark ? (
        <svg viewBox="0 0 24 24" width="16" height="16" aria-hidden="true" focusable="false">
          <path
            fill="currentColor"
            d="M12 3a9 9 0 1 0 9 9 7 7 0 0 1-9-9Z"
          />
        </svg>
      ) : (
        <svg viewBox="0 0 24 24" width="16" height="16" aria-hidden="true" focusable="false">
          <circle cx="12" cy="12" r="4" fill="currentColor" />
          <path
            fill="none"
            stroke="currentColor"
            strokeWidth="1.8"
            strokeLinecap="round"
            d="M12 2.5v2.2M12 19.3v2.2M2.5 12h2.2M19.3 12h2.2M5.3 5.3l1.6 1.6M17.1 17.1l1.6 1.6M18.7 5.3l-1.6 1.6M6.9 17.1l-1.6 1.6"
          />
        </svg>
      )}
    </button>
  );
}
