import { useEffect, useRef, useState } from "react";
import { useNavigate, useParams } from "react-router";

import { useFeed, useIntelligenceDetail, useMatchDetail, useNeedsContext } from "../api/hooks";
import type { IntelligenceItem, MatchDetail } from "../api/client";
import { EmptyState, ErrorBanner, LoadingState } from "../components/states";
import { useWorkspace } from "../workspace";

type Tab = "overview" | "analysis" | "evidence" | "history";

const TABS: { key: Tab; label: string }[] = [
  { key: "overview", label: "Обзор" },
  { key: "analysis", label: "Анализ" },
  { key: "evidence", label: "Доказательства" },
  { key: "history", label: "История" },
];

const ROUTE_LABEL: Record<string, string> = {
  START_ANALYSIS: "Начать анализ",
  NEEDS_CONTEXT: "Требует контекста",
  ARCHIVE: "В архив",
};

function useDebounced<T>(value: T, delay = 300): T {
  const [debounced, setDebounced] = useState(value);
  useEffect(() => {
    const timer = setTimeout(() => setDebounced(value), delay);
    return () => clearTimeout(timer);
  }, [value, delay]);
  return debounced;
}

function outcomeLabel(outcome: string): string {
  return outcome === "MATCH" ? "Соответствие" : outcome === "UNKNOWN" ? "Неизвестно" : "Не соответствует";
}

function ItemButton({
  item,
  selected,
  onSelect,
}: {
  item: IntelligenceItem;
  selected: boolean;
  onSelect: () => void;
}) {
  return (
    <button
      type="button"
      data-testid="intel-card"
      className={`intel-card${selected ? " intel-card--selected" : ""}`}
      onClick={onSelect}
      aria-pressed={selected}
    >
      <span className={`pill pill--${item.outcome.toLowerCase()}`}>{outcomeLabel(item.outcome)}</span>
      <strong>{item.title}</strong>
      <span className="intel-card__summary">{item.summary}</span>
    </button>
  );
}

function FactorList({ match }: { match: MatchDetail }) {
  return (
    <ul className="factors" data-testid="relevance-reason">
      {match.factors.map((factor) => (
        <li key={factor.factor} className="factor">
          <span className={`pill pill--${factor.state.toLowerCase()}`}>{factor.state}</span>
          <div>
            <strong>{factor.factor}</strong>
            <p>{factor.explanation}</p>
            <small>
              {factor.evidence_field}: {factor.evidence_value}
            </small>
          </div>
        </li>
      ))}
    </ul>
  );
}

function DrawerContent({ match, item, tab }: { match: MatchDetail; item: IntelligenceItem; tab: Tab }) {
  const card = match.prepared_card;
  switch (tab) {
    case "overview":
      return (
        <>
          <p className="muted">{item.summary}</p>
          <h3>Объяснение релевантности</h3>
          <FactorList match={match} />
          <h3>Гипотеза</h3>
          <p>{card.hypothesis_brief.statement}</p>
          <p className="muted">{card.hypothesis_brief.rationale}</p>
          <h3>Ограничения</h3>
          <ul className="limitations">
            {card.limitations.map((limitation) => (
              <li key={limitation}>{limitation}</li>
            ))}
          </ul>
        </>
      );
    case "analysis":
      return (
        <>
          <h3>Подготовленный маршрут</h3>
          <p>Рекомендация: {ROUTE_LABEL[card.recommended_route] ?? card.recommended_route}</p>
          <h3>Альтернативы</h3>
          <ul className="limitations">
            {card.hypothesis_brief.alternatives.map((alternative) => (
              <li key={alternative}>{alternative}</li>
            ))}
          </ul>
          <EmptyState
            title="Редактор гипотезы появится в M1-06"
            hint="Здесь будут ревизии гипотезы, CAS-сохранение и передача на ревью."
          />
        </>
      );
    case "evidence":
      return (
        <>
          <h3>Указатели на доказательства</h3>
          <ul className="limitations">
            {card.evidence_pointers.map((pointer) => (
              <li key={`${pointer.source}-${pointer.field}`}>
                <strong>{pointer.source}</strong> · {pointer.field}: {pointer.value}
              </li>
            ))}
          </ul>
          <p className="muted">
            Наличие технологии не подтверждает применимость уязвимости; ограничения сохранены.
          </p>
        </>
      );
    case "history":
      return (
        <EmptyState
          title="История появится в M1-06"
          hint="Журнал переходов: автор, точная ревизия, решение ревьюера, время."
        />
      );
  }
}

function DetailDrawer() {
  const { reportId } = useParams();
  const navigate = useNavigate();
  const { customerId, identity, devEmail } = useWorkspace();
  const [tab, setTab] = useState<Tab>("overview");
  const drawerRef = useRef<HTMLElement>(null);
  const closeRef = useRef<HTMLButtonElement>(null);
  const context = { identity, devEmail };
  const detail = useIntelligenceDetail(reportId, customerId, context);
  const match = useMatchDetail(reportId, customerId, context);

  useEffect(() => {
    setTab("overview");
  }, [reportId]);

  useEffect(() => {
    const previous = document.activeElement as HTMLElement | null;
    closeRef.current?.focus();
    return () => previous?.focus();
  }, [reportId]);

  const close = () => navigate("/intelligence");

  const onDrawerKeyDown = (event: React.KeyboardEvent<HTMLElement>) => {
    const target = event.target as HTMLElement;
    if (event.key === "Escape") {
      if (
        event.defaultPrevented ||
        target.isContentEditable ||
        ["INPUT", "TEXTAREA", "SELECT"].includes(target.tagName)
      ) {
        return;
      }
      event.stopPropagation();
      close();
      return;
    }
    if (event.key !== "Tab" || !drawerRef.current) {
      return;
    }
    const overlay = window.matchMedia("(max-width: 1000px)").matches;
    if (!overlay) {
      return;
    }
    const focusable = Array.from(
      drawerRef.current.querySelectorAll<HTMLElement>(
        'button:not([disabled]), [href], input, select, textarea, [tabindex]:not([tabindex="-1"])',
      ),
    ).filter((element) => element.tabIndex !== -1 && !element.hidden);
    const first = focusable[0];
    const last = focusable[focusable.length - 1];
    if (!first || !last) {
      return;
    }
    if (event.shiftKey && document.activeElement === first) {
      event.preventDefault();
      last.focus();
    } else if (!event.shiftKey && document.activeElement === last) {
      event.preventDefault();
      first.focus();
    }
  };

  const onTabListKeyDown = (event: React.KeyboardEvent<HTMLDivElement>) => {
    const index = TABS.findIndex((entry) => entry.key === tab);
    if (event.key === "ArrowRight" || event.key === "ArrowLeft") {
      event.preventDefault();
      const delta = event.key === "ArrowRight" ? 1 : -1;
      const next = TABS[(index + delta + TABS.length) % TABS.length]!;
      setTab(next.key);
      document.getElementById(`tab-${next.key}`)?.focus();
    } else if (event.key === "Home" || event.key === "End") {
      event.preventDefault();
      const next = event.key === "Home" ? TABS[0]! : TABS[TABS.length - 1]!;
      setTab(next.key);
      document.getElementById(`tab-${next.key}`)?.focus();
    }
  };

  return (
    <aside
      className="drawer"
      data-testid="detail-drawer"
      aria-label="Разбор материала"
      ref={drawerRef}
      onKeyDown={onDrawerKeyDown}
    >
      <header className="drawer__head">
        <div>
          <small>Разбор материала</small>
          <h2>{detail.data?.title ?? "…"}</h2>
        </div>
        <button
          type="button"
          className="ghost"
          onClick={close}
          aria-label="Закрыть разбор"
          ref={closeRef}
        >
          ✕
        </button>
      </header>
      <div
        className="tabs"
        role="tablist"
        aria-label="Разделы разбора"
        onKeyDown={onTabListKeyDown}
      >
        {TABS.map((entry) => (
          <button
            key={entry.key}
            type="button"
            role="tab"
            id={`tab-${entry.key}`}
            aria-selected={tab === entry.key}
            aria-controls={`panel-${entry.key}`}
            tabIndex={tab === entry.key ? 0 : -1}
            data-testid={`tab-${entry.key}`}
            className={tab === entry.key ? "tab tab--active" : "tab"}
            onClick={() => setTab(entry.key)}
          >
            {entry.label}
          </button>
        ))}
      </div>
      {TABS.map((entry) => (
        <div
          key={entry.key}
          className="drawer__body"
          role="tabpanel"
          id={`panel-${entry.key}`}
          aria-labelledby={`tab-${entry.key}`}
          hidden={tab !== entry.key}
          tabIndex={tab === entry.key ? 0 : -1}
        >
          {tab === entry.key && (
            <>
              {detail.isPending && <LoadingState />}
              {detail.isError && <ErrorBanner error={detail.error} />}
              {detail.data && match.isPending && <LoadingState />}
              {detail.data && match.isError && <ErrorBanner error={match.error} />}
              {detail.data && match.data && (
                <DrawerContent match={match.data} item={detail.data} tab={tab} />
              )}
            </>
          )}
        </div>
      ))}
      <footer className="drawer__foot">
        <span className="muted">
          {match.data ? `Маршрут: ${ROUTE_LABEL[match.data.prepared_card.recommended_route]}` : "…"}
        </span>
        <button type="button" className="primary" disabled title="Появится в M1-06">
          {match.data ? ROUTE_LABEL[match.data.prepared_card.recommended_route] : "Действие"}
        </button>
      </footer>
    </aside>
  );
}

export function IntelligencePage() {
  const { reportId } = useParams();
  const navigate = useNavigate();
  const { customerId, identity, devEmail, customersStatus, customersError, customers } = useWorkspace();
  const [search, setSearch] = useState("");
  const debouncedSearch = useDebounced(search);
  const context = { identity, devEmail };
  const ready = customersStatus === "success" && customers.length > 0;
  const feed = useFeed(customerId, context, debouncedSearch, ready);
  const needsContext = useNeedsContext(customerId, context, ready);

  const select = (item: IntelligenceItem) => navigate(`/intelligence/${item.report_id}`);

  return (
    <div className={`workspace${reportId ? " workspace--with-drawer" : ""}`}>
      <section className="library" aria-label="Библиотека разведки">
        <div className="library__toolbar">
          <input
            type="search"
            placeholder="Поиск по названию и описанию…"
            value={search}
            maxLength={200}
            onChange={(event) => setSearch(event.target.value)}
            aria-label="Поиск"
          />
        </div>
        {customersStatus === "error" && <ErrorBanner error={customersError} />}
        {customersStatus === "pending" && <LoadingState label="Загрузка организаций…" />}
        {customersStatus === "success" && customers.length === 0 && (
          <EmptyState
            title="Нет доступных организаций"
            hint="У учётной записи нет доступа ни к одной организации."
          />
        )}
        {ready && feed.isPending && <LoadingState />}
        {feed.isError && <ErrorBanner error={feed.error} />}
        {feed.data && feed.data.length === 0 && (
          <EmptyState title="Нет релевантных материалов" hint="Измени организацию или запрос." />
        )}
        <div className="intel-list" data-testid="intel-list">
          {feed.data?.map((item) => (
            <ItemButton
              key={item.report_id}
              item={item}
              selected={item.report_id === reportId}
              onSelect={() => select(item)}
            />
          ))}
        </div>
        {needsContext.isPending && ready && <LoadingState label="Загрузка вторичной очереди…" />}
        {needsContext.isError && <ErrorBanner error={needsContext.error} />}
        {needsContext.data && needsContext.data.length > 0 && (
          <details className="needs-context">
            <summary>Требует контекста ({needsContext.data.length})</summary>
            {needsContext.data.map((item) => (
              <ItemButton
                key={item.report_id}
                item={item}
                selected={item.report_id === reportId}
                onSelect={() => select(item)}
              />
            ))}
          </details>
        )}
      </section>
      {reportId && <DetailDrawer />}
    </div>
  );
}
