import { NavLink, Navigate, Route, Routes } from "react-router";

import { ThemeToggle } from "./components/ThemeToggle";

import { FeedTriagePanel } from "./features/feed/FeedTriagePanel";
import { HypothesisPanel } from "./features/hunting/HypothesisPanel";
import { OnboardingPage } from "./features/hunt-hypotheses/OnboardingPage";
import { AgentStudioPage } from "./pages/AgentStudioPage";
import { AgentsPage } from "./pages/AgentsPage";
import { CopilotPage } from "./pages/CopilotPage";
import { HuntHypothesisPage } from "./pages/HuntHypothesisPage";
import { HuntReviewQueuePage } from "./pages/HuntReviewQueuePage";
import { HuntRunPage } from "./pages/HuntRunPage";
import { IntelligencePage } from "./pages/IntelligencePage";
import { MemoryPage } from "./pages/MemoryPage";
import { OrganizationsPage } from "./pages/OrganizationsPage";
import { ReportsPage } from "./pages/ReportsPage";
import { ReviewsPage } from "./pages/ReviewsPage";
import { SessionsPage } from "./pages/SessionsPage";
import { IDENTITIES, useWorkspace, type IdentityKey } from "./workspace";

export type NavItem = {
  readonly label: string;
  readonly path: string;
};

export type NavGroup = {
  readonly id: string;
  readonly label: string;
  readonly items: readonly NavItem[];
};

/** Four work areas; the disabled "Обзор работы" item is intentionally absent until D-03. */
export const NAV_GROUPS: readonly NavGroup[] = [
  {
    id: "work",
    label: "Работа",
    items: [
      { label: "Copilot", path: "/copilot" },
      { label: "Разведка", path: "/intelligence" },
      { label: "Лента фидов", path: "/feed" },
    ],
  },
  {
    id: "investigation",
    label: "Расследование",
    items: [
      { label: "Гипотезы", path: "/hypotheses" },
      { label: "Ревью анализа", path: "/reviews" },
      { label: "Гипотезы охоты", path: "/hunt-hypotheses" },
      { label: "Ревью охоты", path: "/hunt-reviews" },
      { label: "Run охоты", path: "/run" },
    ],
  },
  {
    id: "clients",
    label: "Клиенты",
    items: [
      { label: "Организации", path: "/organizations" },
      { label: "Онбординг логов", path: "/onboarding" },
      { label: "Отчёты", path: "/reports" },
    ],
  },
  {
    id: "agents",
    label: "Агенты",
    items: [
      { label: "Agent Studio", path: "/agents" },
      { label: "Агенты", path: "/agents-registry" },
      { label: "Сессии", path: "/sessions" },
    ],
  },
];

export const NAV_ITEMS: readonly NavItem[] = NAV_GROUPS.flatMap((group) => group.items);

function Sidebar() {
  return (
    <aside className="sidebar">
      <div className="brand">
        <span className="brand-mark" aria-hidden="true">◈</span>
        <div>
          <strong>CyberJab</strong>
          <small>INTELLIGENCE CENTER</small>
        </div>
      </div>
      <nav aria-label="Основная навигация">
        {NAV_GROUPS.map((group) => (
          <section
            key={group.id}
            className="nav-group"
            aria-labelledby={`nav-group-${group.id}`}
          >
            <h2 id={`nav-group-${group.id}`} className="nav-group__label">
              {group.label}
            </h2>
            <ul className="nav-group__list">
              {group.items.map((item) => (
                <li key={item.path}>
                  <NavLink
                    to={item.path}
                    className={({ isActive }) =>
                      isActive ? "nav-item nav-item--active" : "nav-item"
                    }
                  >
                    {item.label}
                  </NavLink>
                </li>
              ))}
            </ul>
          </section>
        ))}
      </nav>
      <footer className="sidebar-footer">
        <span>Учебная среда</span>
        <small>Синтетические данные</small>
      </footer>
    </aside>
  );
}

function Topbar() {
  const { identity, setIdentity, customers, customerId, setCustomerId } = useWorkspace();
  return (
    <header className="topbar">
      <div className="scope">
        <label htmlFor="scope-select">Организация</label>
        <select
          id="scope-select"
          data-testid="org-selector"
          value={customerId ?? ""}
          onChange={(event) => setCustomerId(event.target.value)}
        >
          {customers.map((customer) => (
            <option key={customer.id} value={customer.id}>
              {customer.name}
            </option>
          ))}
        </select>
      </div>
      <div className="topbar__actions">
        {import.meta.env.DEV && (
          <div className="identity-switcher" aria-label="DEV identity">
            <span className="dev-badge">DEV</span>
            {(Object.keys(IDENTITIES) as IdentityKey[]).map((key) => (
              <button
                key={key}
                type="button"
                data-testid={`auth-switch-${key}`}
                className={identity === key ? "chip chip--active" : "chip"}
                onClick={() => setIdentity(key)}
              >
                {IDENTITIES[key].label}
              </button>
            ))}
          </div>
        )}
        <ThemeToggle />
      </div>
    </header>
  );
}

export function App() {
  return (
    <div className="shell">
      <Sidebar />
      <main className="main">
        <Topbar />
        <Routes>
          <Route path="/" element={<Navigate to="/intelligence" replace />} />
          <Route path="/copilot" element={<CopilotPage />} />
          <Route path="/copilot/:sessionId" element={<CopilotPage />} />
          <Route path="/intelligence" element={<IntelligencePage />} />
          <Route path="/intelligence/:reportId" element={<IntelligencePage />} />
          <Route path="/feed" element={<FeedTriagePanel />} />
          <Route path="/onboarding" element={<OnboardingPage />} />
          <Route path="/hunt-hypotheses" element={<HuntHypothesisPage />} />
          <Route path="/hunt-hypotheses/:hypothesisId" element={<HuntHypothesisPage />} />
          <Route path="/hunt-reviews" element={<HuntReviewQueuePage />} />
          <Route path="/run" element={<HuntRunPage />} />
          <Route path="/agents" element={<AgentStudioPage />} />
          <Route path="/agents-registry" element={<AgentsPage />} />
          <Route path="/sessions" element={<SessionsPage />} />
          <Route path="/organizations" element={<OrganizationsPage />} />
          <Route path="/work" element={<MemoryPage />} />
          <Route path="/reviews" element={<ReviewsPage />} />
          <Route path="/hypotheses" element={<HypothesisPanel />} />
          <Route path="/reports" element={<ReportsPage />} />
          <Route
            path="*"
            element={
              <div className="page">
                <h1>Страница не найдена</h1>
              </div>
            }
          />
        </Routes>
      </main>
    </div>
  );
}
