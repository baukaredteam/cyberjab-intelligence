import { useCallback, useEffect, useState } from "react";

import { postJson, request } from "../../api/client";
import type { components } from "../../api/generated";
import { StatusBadge } from "../../components/StatusBadge";
import { EmptyState, ErrorBanner, LoadingState } from "../../components/states";
import { hypothesisProposalStatus } from "../../components/status";
import { useWorkspace } from "../../workspace";

const BASE = "/api/analyst/v1";

type HypothesisProposal = components["schemas"]["HypothesisDraftOut"];
type DecisionRequest = components["schemas"]["DecisionRequest"];
type DecisionOut = components["schemas"]["DecisionOut"];
type Decision = DecisionRequest["decision"];
type CloudModelStatus = components["schemas"]["CloudModelProviderConfigOut"];

function statusLabel(status: HypothesisProposal["status"]): string {
  switch (status) {
    case "PROPOSED":
      return "предложена моделью";
    case "ACCEPTED":
      return "принята человеком";
    case "REJECTED":
      return "отклонена человеком";
  }
}

/**
 * The model only ever writes `PROPOSED`; a decision is one authenticated
 * reviewer click, never an automatic action.
 */
export function HypothesisPanel() {
  const { devEmail, customerId } = useWorkspace();
  const [rows, setRows] = useState<HypothesisProposal[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [reloadKey, setReloadKey] = useState(0);
  const [cloudModel, setCloudModel] = useState<CloudModelStatus | null>(null);

  useEffect(() => {
    if (!customerId) {
      setRows([]);
      return;
    }
    let cancelled = false;
    setRows(null);
    setError(null);
    request<HypothesisProposal[]>(
      `${BASE}/customers/${customerId}/hypothesis-proposals`,
      { devEmail },
    )
      .then((data) => {
        if (!cancelled) setRows(data);
      })
      .catch((cause: unknown) => {
        if (!cancelled) {
          setError(cause instanceof Error ? cause.message : "Ошибка");
        }
      });
    return () => {
      cancelled = true;
    };
  }, [customerId, devEmail, reloadKey]);

  useEffect(() => {
    if (!customerId) {
      setCloudModel(null);
      return;
    }
    let cancelled = false;
    request<CloudModelStatus>(
      `${BASE}/customers/${customerId}/cloud/model`,
      { devEmail },
    )
      .then((data) => {
        if (!cancelled) setCloudModel(data);
      })
      .catch(() => {
        // A tenant without configured cloud egress simply shows no indicator.
        if (!cancelled) setCloudModel(null);
      });
    return () => {
      cancelled = true;
    };
  }, [customerId, devEmail, reloadKey]);

  const decide = useCallback(
    async (proposal: HypothesisProposal, decision: Decision) => {
      setBusyId(proposal.id);
      setError(null);
      setNotice(null);
      try {
        const body: DecisionRequest = {
          expectedRevisionId: proposal.id,
          decision,
          rationale: "",
        };
        await postJson<DecisionOut>(
          `${BASE}/customers/${proposal.customerId}/hypothesis-proposals/${proposal.id}/decisions`,
          { devEmail },
          body,
        );
        setNotice(
          decision === "ACCEPT"
            ? "Гипотеза принята человеком."
            : "Гипотеза отклонена человеком.",
        );
        setReloadKey((value) => value + 1);
      } catch (cause) {
        setError(cause instanceof Error ? cause.message : "Ошибка");
      } finally {
        setBusyId(null);
      }
    },
    [devEmail],
  );

  const proposed = (rows ?? []).filter((row) => row.status === "PROPOSED");
  const decided = (rows ?? []).filter((row) => row.status !== "PROPOSED");

  return (
    <div className="page">
      <h1>Гипотезы</h1>
      <p className="muted">
        Модель предлагает только <span className="mono">PROPOSED</span>; решение
        принимает человек. Автоматических действий, уведомлений и рассылок нет.
      </p>
      {cloudModel && (
        <p className="muted mono" data-testid="cloud-model-status">
          cloud model {cloudModel.alias} / {cloudModel.modelRef} | egress{" "}
          {cloudModel.egressEnabled ? "on" : "off"}
        </p>
      )}
      {!customerId && (
        <EmptyState
          title="Организация не выбрана"
          hint="Выберите организацию в верхней панели."
        />
      )}
      {error && <ErrorBanner error={new Error(error)} />}
      {notice && (
        <p className="muted" data-testid="hypothesis-notice">
          {notice}
        </p>
      )}
      {customerId && !rows && !error && <LoadingState />}
      {customerId && rows && proposed.length === 0 && decided.length === 0 && (
        <EmptyState
          title="Предложений пока нет"
          hint="Новые гипотезы появятся здесь после запуска генерации."
        />
      )}
      {proposed.length > 0 && (
        <section aria-label="Предложенные гипотезы">
          <h2>Ожидают решения</h2>
          <div className="intel-list" data-testid="hypothesis-list">
            {proposed.map((proposal) => (
              <article
                key={proposal.id}
                className="intel-card"
                data-testid="hypothesis-proposed"
              >
                <StatusBadge spec={hypothesisProposalStatus(proposal.status)} />
                <small className="muted">{statusLabel(proposal.status)}</small>
                <strong>{proposal.title}</strong>
                <span className="intel-card__summary">
                  {proposal.techniqueId} · источники:{" "}
                  {proposal.logSources.join(", ")}
                </span>
                <span className="muted">{proposal.rationale}</span>
                <small className="mono muted">
                  rev {proposal.declarationRevisionId.slice(0, 8)}… · digest{" "}
                  {proposal.contentDigest.slice(0, 12)}…
                </small>
                <div className="row">
                  <button
                    type="button"
                    className="primary"
                    data-testid={`hypothesis-accept-${proposal.id}`}
                    disabled={busyId === proposal.id}
                    onClick={() => void decide(proposal, "ACCEPT")}
                  >
                    ACCEPT
                  </button>
                  <button
                    type="button"
                    data-testid={`hypothesis-reject-${proposal.id}`}
                    disabled={busyId === proposal.id}
                    onClick={() => void decide(proposal, "REJECT")}
                  >
                    REJECT
                  </button>
                </div>
              </article>
            ))}
          </div>
        </section>
      )}
      {decided.length > 0 && (
        <section aria-label="История решений">
          <h2>История решений</h2>
          <div className="intel-list" data-testid="hypothesis-decided">
            {decided.map((proposal) => (
              <article key={proposal.id} className="intel-card">
                <StatusBadge spec={hypothesisProposalStatus(proposal.status)} />
                <small className="muted">{statusLabel(proposal.status)}</small>
                <strong>{proposal.title}</strong>
                <span className="intel-card__summary">
                  {proposal.techniqueId} · источники:{" "}
                  {proposal.logSources.join(", ")}
                </span>
              </article>
            ))}
          </div>
        </section>
      )}
    </div>
  );
}
