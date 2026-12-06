import { useRef, useState, type KeyboardEvent } from "react";

import { EmptyState, ErrorBanner, LoadingState } from "../components/states";
import { useApproveRevision, useCustomerHistory, useProfile } from "../api/hooks";
import { HistoryPanel } from "../features/customers/HistoryPanel";
import { ProfilePanel } from "../features/customers/ProfilePanel";
import {
  ORGANIZATION_TABS,
  nextTabIndex,
  type OrganizationTabKey,
} from "../features/customers/tabs";
import { useWorkspace } from "../workspace";

const MOVEMENT_KEYS = ["ArrowLeft", "ArrowRight", "Home", "End"];

export function OrganizationsPage() {
  const {
    customers,
    customersStatus,
    customersError,
    customerId,
    setCustomerId,
    identity,
    devEmail,
    roles,
    meStatus,
  } = useWorkspace();

  const [activeTab, setActiveTab] = useState<OrganizationTabKey>("overview");
  const tabRefs = useRef<Array<HTMLButtonElement | null>>([]);

  const context = { identity, devEmail };
  const profile = useProfile(customerId, context);
  const history = useCustomerHistory(customerId, context);
  const approve = useApproveRevision(context);

  if (customersStatus === "pending" || meStatus === "pending") {
    return <LoadingState label="Загрузка организаций…" />;
  }
  if (customersStatus === "error") {
    return <ErrorBanner error={customersError} />;
  }
  if (customers.length === 0) {
    return <EmptyState title="Нет доступных организаций" />;
  }

  const selected = customers.find((customer) => customer.id === customerId) ?? customers[0];
  const canApprove = roles.includes("REVIEWER");
  const canEdit = roles.includes("CUSTOMER_STEWARD");

  const handleTabKey = (event: KeyboardEvent<HTMLButtonElement>, index: number) => {
    if (!MOVEMENT_KEYS.includes(event.key)) {
      return;
    }
    event.preventDefault();
    const next = nextTabIndex(index, event.key, ORGANIZATION_TABS.length);
    const tab = ORGANIZATION_TABS[next];
    if (tab) {
      setActiveTab(tab.key);
      tabRefs.current[next]?.focus();
    }
  };

  const onApprove = (revisionId: string, rationale: string) => {
    if (!customerId) {
      return;
    }
    approve.mutate({ customerId, revisionId, rationale });
  };

  return (
    <div className="page">
      <h1>Организации</h1>
      <p className="muted">
        Только организации, доступные текущей учётной записи.{" "}
        {canEdit
          ? "Роль CUSTOMER_STEWARD позволяет готовить изменения профиля."
          : "Режим только для чтения: роль CUSTOMER_STEWARD не выдана."}
      </p>

      <div className="org-layout">
        <ul className="org-list" aria-label="Доступные организации">
          {customers.map((customer) => (
            <li key={customer.id}>
              <button
                type="button"
                className={
                  customer.id === selected?.id
                    ? "org-list__item org-list__item--active"
                    : "org-list__item"
                }
                aria-pressed={customer.id === selected?.id}
                onClick={() => setCustomerId(customer.id)}
              >
                <strong>{customer.name}</strong>
                <small>{customer.sector ?? "неизвестно"}</small>
              </button>
            </li>
          ))}
        </ul>

        {selected ? (
          <section className="org-detail" aria-label={`Организация ${selected.name}`}>
            <header className="org-detail__head">
              <div>
                <small className="muted">Организация</small>
                <h2>{selected.name}</h2>
                <p className="muted">Отрасль: {selected.sector ?? "неизвестно"}</p>
              </div>
              <small className="mono">{selected.id}</small>
            </header>

            <div className="tabs" role="tablist" aria-label="Разделы организации">
              {ORGANIZATION_TABS.map((tab, index) => (
                <button
                  key={tab.key}
                  ref={(element) => {
                    tabRefs.current[index] = element;
                  }}
                  type="button"
                  role="tab"
                  id={`org-tab-${tab.key}`}
                  aria-selected={activeTab === tab.key}
                  aria-controls={`org-panel-${tab.key}`}
                  tabIndex={activeTab === tab.key ? 0 : -1}
                  className={activeTab === tab.key ? "tab tab--active" : "tab"}
                  onClick={() => setActiveTab(tab.key)}
                  onKeyDown={(event) => handleTabKey(event, index)}
                >
                  {tab.label}
                </button>
              ))}
            </div>

            <div
              className="tab-panel"
              role="tabpanel"
              id={`org-panel-${activeTab}`}
              aria-labelledby={`org-tab-${activeTab}`}
              tabIndex={0}
            >
              {activeTab === "overview" ? (
                <div className="panel" data-testid="overview-panel">
                  <h3>Обзор</h3>
                  <dl className="profile-fields">
                    <div className="profile-field">
                      <dt>Название</dt>
                      <dd>{selected.name}</dd>
                    </div>
                    <div className="profile-field">
                      <dt>Отрасль</dt>
                      <dd>{selected.sector ?? "неизвестно"}</dd>
                    </div>
                    <div className="profile-field">
                      <dt>Профиль</dt>
                      <dd>
                        {profile.data?.current_revision
                          ? `ревизия №${profile.data.current_revision.revision_no}`
                          : "неизвестно"}
                      </dd>
                    </div>
                    <div className="profile-field">
                      <dt>Одобрение</dt>
                      <dd>
                        {profile.data?.current_revision?.approval?.active
                          ? "одобрено"
                          : "требуется одобрение"}
                      </dd>
                    </div>
                  </dl>
                </div>
              ) : null}

              {activeTab === "profile" ? (
                <ProfilePanel
                  status={profile.status}
                  error={profile.error}
                  profile={profile.data}
                  canApprove={canApprove}
                  approving={approve.isPending}
                  approveError={approve.error}
                  onApprove={onApprove}
                />
              ) : null}

              {activeTab === "pir" ? (
                <EmptyState
                  title="PIR-ревизии появятся в M2-03"
                  hint="Каркас вкладки готов; данные ещё не создаются."
                />
              ) : null}

              {activeTab === "sources" ? (
                <EmptyState
                  title="Источники и поля появятся в M2-04"
                  hint="Каркас вкладки готов; инвентарь ещё не создаётся."
                />
              ) : null}

              {activeTab === "history" ? (
                <HistoryPanel
                  status={history.status}
                  error={history.error}
                  entries={history.data}
                />
              ) : null}
            </div>
          </section>
        ) : null}
      </div>
    </div>
  );
}
