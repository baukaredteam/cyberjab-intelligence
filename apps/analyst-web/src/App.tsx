import { NavLink, Navigate, Route, Routes } from "react-router";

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

type NavItem = {
  readonly label: string;
  readonly path: string;
  readonly inM1: boolean;
};

/** Navigation of the approved reference; only "Обзор работы" stays out of M7. */
export const NAV_ITEMS: readonly NavItem[] = [
  { label: "Copilot", path: "/copilot", inM1: true },
  { label: "Разведка", path: "/intelligence", inM1: true },
  { label: "Лента фидов", path: "/feed", inM1: true },
  { label: "Гипотезы", path: "/hypotheses", inM1: true },
  { label: "На ревью", path: "/reviews", inM1: true },
  { label: "Хант-гипотезы", path: "/hunt-hypotheses", inM1: true },
  { label: "Хант: ревью", path: "/hunt-reviews", inM1: true },
  { label: "Run", path: "/run", inM1: true },
  { label: "Организации", path: "/organizations", inM1: true },
  { label: "Онбординг логов", path: "/onboarding", inM1: true },
  { label: "Отчёты", path: "/reports", inM1: true },
  { label: "Обзор работы", path: "/ops", inM1: false },
  { label: "Agent Studio", path: "/agents", inM1: true },
  { label: "Агенты", path: "/agents-registry", inM1: true },
  { label: "Сессии", path: "/sessions", inM1: true },
];

function Sidebar() {
  return (
    <aside className="sidebar">
      <div className="brand">
        <span className="brand-mark">◈</span>
        <div>
          <strong>CyberJab</strong>
          <small>INTELLIGENCE CENTER</small>
        </div>
      </div>
      <nav aria-label="Основная навигация">
        {NAV_ITEMS.map((item) =>
          item.inM1 ? (
            <NavLink
              key={item.path}
              to={item.path}
              className={({ isActive }) => (isActive ? "nav-item nav-item--active" : "nav-item")}
            >
              {item.label}
            </NavLink>
          ) : (
            <button
              key={item.path}
              type="button"
              className="nav-item nav-item--disabled"
              disabled
              title={`${item.label}: not in M1`}
            >
              {item.label}
              <span className="nav-badge">not in M1</span>
            </button>
          ),
        )}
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
