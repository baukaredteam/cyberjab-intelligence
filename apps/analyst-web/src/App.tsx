import { useEffect, useState } from "react";

import { getHealth, type Health } from "./api/client";

export type NavItem = {
  readonly label: string;
  readonly path: string;
  readonly inM1: boolean;
};

/** Seven navigation items of the approved reference; non-M1 items are shown disabled. */
export const NAV_ITEMS: readonly NavItem[] = [
  { label: "Разведка", path: "/intelligence", inM1: true },
  { label: "Гипотезы", path: "/work", inM1: false },
  { label: "На ревью", path: "/reviews", inM1: true },
  { label: "Организации", path: "/organizations", inM1: true },
  { label: "Отчёты", path: "/reports", inM1: true },
  { label: "Обзор работы", path: "/ops", inM1: false },
  { label: "AI Studio", path: "/ai", inM1: false },
];

export function App() {
  const [health, setHealth] = useState<Health | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    getHealth()
      .then(setHealth)
      .catch((cause: unknown) => {
        setError(cause instanceof Error ? cause.message : "health check failed");
      });
  }, []);

  return (
    <div className="shell">
      <aside className="sidebar">
        <div className="brand">
          <span className="brand-mark">◈</span>
          <div>
            <strong>CyberJab</strong>
            <small>INTELLIGENCE CENTER</small>
          </div>
        </div>
        <nav aria-label="Основная навигация">
          {NAV_ITEMS.map((item) => (
            <button
              key={item.path}
              type="button"
              className={item.inM1 ? "nav-item" : "nav-item nav-item--disabled"}
              disabled={!item.inM1}
              title={item.inM1 ? item.label : `${item.label}: not in M1`}
            >
              {item.label}
              {!item.inM1 && <span className="nav-badge">not in M1</span>}
            </button>
          ))}
        </nav>
        <footer className="sidebar-footer">
          <span>Учебная среда</span>
          <small>Синтетические данные</small>
        </footer>
      </aside>
      <main className="main">
        <header className="topbar">
          <h1>Релевантная разведка</h1>
          <span className={health ? "status status--ok" : "status"}>
            {health ? `API: ${health.status}` : error ? `API: ${error}` : "API: проверка…"}
          </span>
        </header>
        <section className="placeholder">
          <p>Библиотека релевантных разведматериалов появится в M1-05.</p>
        </section>
      </main>
    </div>
  );
}
