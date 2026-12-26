import { useCallback, useEffect, useMemo, useState } from "react";

import { postJson, request } from "../../api/client";
import type { components } from "../../api/generated";
import { useMe } from "../../api/hooks";
import { StatusBadge } from "../../components/StatusBadge";
import { EmptyState, ErrorBanner, LoadingState } from "../../components/states";
import { hypothesisProposalStatus } from "../../components/status";
import { useWorkspace } from "../../workspace";

const BASE = "/api/analyst/v1";

type FeedItem = components["schemas"]["FeedItemOut"];
type Proposal = components["schemas"]["AdmiraltyProposalOut"];
type Rating = components["schemas"]["AdmiraltyRatingOut"];
type ProposalRequest = components["schemas"]["AdmiraltyProposalIn"];
type DecisionRequest = components["schemas"]["RatingDecisionRequest"];

export type FeedItemView = {
  readonly id: string;
  readonly title: string | null;
  readonly externalId: string;
  readonly tlp: string | null;
  readonly contentDigest: string;
};

export type ProposalView = {
  readonly id: string;
  readonly itemId: string;
  readonly sourceReliability: string;
  readonly credibility: number;
  readonly rationale: string;
  readonly proposedBy: string;
};

export type RatingView = {
  readonly id: string;
  readonly itemId: string;
  readonly decision: string;
  readonly sourceReliability: string;
  readonly credibility: number;
  readonly rationale: string;
};

export type FeedTriageViewProps = {
  readonly items: readonly FeedItemView[];
  readonly proposals: readonly ProposalView[];
  readonly ratings: readonly RatingView[];
  readonly canPropose: boolean;
  readonly canDecide: boolean;
  readonly busyId: string | null;
  readonly notice: string | null;
  readonly onPropose: (itemId: string) => void;
  readonly onDecide: (proposal: ProposalView, decision: "ACCEPT" | "REJECT") => void;
};

function shortDigest(digest: string): string {
  return digest.length > 12 ? `${digest.slice(0, 12)}…` : digest;
}

/**
 * The Admiralty score is a two-part proposal: the deterministic prefilter and
 * the model only ever write a proposal; a reviewer records the decision.
 */
export function FeedTriageView({
  items,
  proposals,
  ratings,
  canPropose,
  canDecide,
  busyId,
  notice,
  onPropose,
  onDecide,
}: FeedTriageViewProps) {
  return (
    <>
      <p className="muted">
        Оценка Admiralty — предложение; достоверность подтверждает человек.
      </p>
      {notice && (
        <p className="muted" data-testid="feed-notice">
          {notice}
        </p>
      )}
      {items.length === 0 ? (
        <EmptyState
          title="В ленте пока нет материалов"
          hint="Элементы появятся после синхронизации источника."
          chips={["синхронизация", "лента"]}
        />
      ) : (
        <section aria-label="Элементы ленты">
          <h2>Материалы ленты</h2>
          <div className="intel-list" data-testid="feed-item-list">
            {items.map((item) => (
              <article key={item.id} className="intel-card" data-testid="feed-item">
                <span className="pill pill--not_applicable">TLP {item.tlp ?? "—"}</span>
                <strong>{item.title ?? "Без заголовка"}</strong>
                <span className="intel-card__summary mono muted">
                  {item.externalId} · digest {shortDigest(item.contentDigest)}
                </span>
                {canPropose && (
                  <button
                    type="button"
                    className="secondary"
                    data-testid={`feed-propose-${item.id}`}
                    disabled={busyId === item.id}
                    onClick={() => onPropose(item.id)}
                  >
                    Предложить оценку
                  </button>
                )}
              </article>
            ))}
          </div>
        </section>
      )}
      <section aria-label="Предложенные оценки">
        <h2>Ожидают решения</h2>
        {proposals.length === 0 ? (
          <p className="muted">Предложений Admiralty нет.</p>
        ) : (
          <div className="intel-list" data-testid="feed-proposal-list">
            {proposals.map((proposal) => (
              <article
                key={proposal.id}
                className="intel-card"
                data-testid="feed-proposal"
              >
                <div className="row-tight">
                  <StatusBadge
                    spec={{ code: "PROPOSED", label: "Ждёт оценки", tone: "wait" }}
                  />
                  <small className="muted">
                    {proposal.sourceReliability}
                    {proposal.credibility} · {proposal.proposedBy}
                  </small>
                </div>
                <span className="intel-card__summary muted">
                  {proposal.rationale}
                </span>
                <small className="mono muted">item {proposal.itemId}</small>
                {canDecide && (
                  <div className="row">
                    <button
                      type="button"
                      className="primary"
                      data-testid={`feed-accept-${proposal.id}`}
                      disabled={busyId === proposal.id}
                      onClick={() => onDecide(proposal, "ACCEPT")}
                    >
                      ACCEPT
                    </button>
                    <button
                      type="button"
                      data-testid={`feed-reject-${proposal.id}`}
                      disabled={busyId === proposal.id}
                      onClick={() => onDecide(proposal, "REJECT")}
                    >
                      REJECT
                    </button>
                  </div>
                )}
              </article>
            ))}
          </div>
        )}
      </section>
      <section aria-label="Решения Admiralty">
        <h2>История решений</h2>
        {ratings.length === 0 ? (
          <p className="muted">Решений пока нет.</p>
        ) : (
          <div className="intel-list" data-testid="feed-rating-list">
            {ratings.map((rating) => (
              <article key={rating.id} className="intel-card">
                <StatusBadge spec={hypothesisProposalStatus(rating.decision)} />
                <span className="intel-card__summary">
                  {rating.sourceReliability}
                  {rating.credibility} · {rating.rationale}
                </span>
              </article>
            ))}
          </div>
        )}
      </section>
    </>
  );
}

export function FeedTriagePanel() {
  const { identity, devEmail, customerId, roles } = useWorkspace();
  const me = useMe({ identity, devEmail });
  const [items, setItems] = useState<FeedItem[] | null>(null);
  const [ratings, setRatings] = useState<Rating[]>([]);
  const [proposals, setProposals] = useState<Proposal[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [reloadKey, setReloadKey] = useState(0);

  useEffect(() => {
    if (!customerId) {
      setItems([]);
      return;
    }
    let cancelled = false;
    setItems(null);
    setError(null);
    Promise.all([
      request<FeedItem[]>(`${BASE}/customers/${customerId}/feed-items`, { devEmail }),
      request<Rating[]>(`${BASE}/customers/${customerId}/feed-ratings`, { devEmail }),
    ])
      .then(([nextItems, nextRatings]) => {
        if (cancelled) return;
        setItems(nextItems);
        setRatings(nextRatings);
      })
      .catch((cause: unknown) => {
        if (!cancelled) setError(cause instanceof Error ? cause.message : "Ошибка");
      });
    return () => {
      cancelled = true;
    };
  }, [customerId, devEmail, reloadKey]);

  const propose = useCallback(
    async (itemId: string) => {
      if (!customerId) return;
      setBusyId(itemId);
      setError(null);
      setNotice(null);
      try {
        const created = await postJson<Proposal[]>(
          `${BASE}/customers/${customerId}/feed-proposals`,
          { devEmail },
          { itemId } satisfies ProposalRequest,
        );
        setProposals((current) => [...created, ...current]);
        setNotice("Предложение оценки сохранено; финальное решение — за человеком.");
      } catch (cause) {
        setError(cause instanceof Error ? cause.message : "Ошибка");
      } finally {
        setBusyId(null);
      }
    },
    [customerId, devEmail],
  );

  const decide = useCallback(
    async (proposal: ProposalView, decision: "ACCEPT" | "REJECT") => {
      if (!customerId || !me.data) return;
      setBusyId(proposal.id);
      setError(null);
      setNotice(null);
      try {
        const body: DecisionRequest = {
          proposalId: proposal.id,
          expectedRevisionId: proposal.id,
          decision,
          reviewerId: me.data.id,
          rationale: "",
        };
        await postJson<Rating>(
          `${BASE}/customers/${customerId}/feed-proposals/${proposal.id}/decisions`,
          { devEmail },
          body,
        );
        setProposals((current) => current.filter((row) => row.id !== proposal.id));
        setNotice(decision === "ACCEPT" ? "Оценка принята человеком." : "Оценка отклонена человеком.");
        setReloadKey((value) => value + 1);
      } catch (cause) {
        setError(cause instanceof Error ? cause.message : "Ошибка");
      } finally {
        setBusyId(null);
      }
    },
    [customerId, devEmail, me.data],
  );

  const itemViews = useMemo<FeedItemView[]>(
    () =>
      (items ?? []).map((item) => ({
        id: item.id,
        title: item.title,
        externalId: item.externalId,
        tlp: item.tlp,
        contentDigest: item.contentDigest,
      })),
    [items],
  );
  const proposalViews = useMemo<ProposalView[]>(
    () =>
      proposals.map((proposal) => ({
        id: proposal.id,
        itemId: proposal.itemId,
        sourceReliability: proposal.sourceReliability,
        credibility: proposal.credibility,
        rationale: proposal.rationale,
        proposedBy: proposal.proposedBy,
      })),
    [proposals],
  );
  const ratingViews = useMemo<RatingView[]>(
    () =>
      ratings.map((rating) => ({
        id: rating.id,
        itemId: rating.itemId,
        decision: rating.decision,
        sourceReliability: rating.sourceReliability,
        credibility: rating.credibility,
        rationale: rating.rationale,
      })),
    [ratings],
  );

  return (
    <div className="page" data-testid="feed-triage-panel">
      <h1>Лента фидов</h1>
      {error && <ErrorBanner error={new Error(error)} />}
      {!customerId && (
        <EmptyState
          title="Организация не выбрана"
          hint="Выберите организацию в верхней панели."
          chips={["выберите организацию"]}
        />
      )}
      {customerId && !items && !error && <LoadingState label="Загрузка ленты…" />}
      {customerId && items && (
        <FeedTriageView
          items={itemViews}
          proposals={proposalViews}
          ratings={ratingViews}
          canPropose={roles.includes("ANALYST") || roles.includes("CUSTOMER_STEWARD")}
          canDecide={roles.includes("REVIEWER")}
          busyId={busyId}
          notice={notice}
          onPropose={(itemId) => void propose(itemId)}
          onDecide={(proposal, decision) => void decide(proposal, decision)}
        />
      )}
    </div>
  );
}
