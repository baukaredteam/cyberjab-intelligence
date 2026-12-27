import { useEffect, useState } from "react";

import {
  fetchDeliverables,
  type DeliverableOut,
  type HarnessArtifactRefOut,
  type ProductType,
  type SourceRefOut,
} from "../api/deliverables";
import { CopyValue } from "../components/CopyValue";
import { TechnicalDetails } from "../components/TechnicalDetails";
import { EmptyState, ErrorBanner, LoadingState } from "../components/states";
import { DeliveryHistory } from "../features/products/DeliveryHistory";
import { ExportPanel } from "../features/products/ExportPanel";
import { useWorkspace } from "../workspace";

const TYPE_LABELS: Record<ProductType, string> = {
  ANALYSIS_BRIEF: "По гипотезе",
  INTEL_NOTIFICATION: "Из разведданных",
  HUNT_REPORT: "Отчёт ханта",
};

const ENTITY_LABELS: Record<SourceRefOut["entity"], string> = {
  report: "Отчёт",
  profile: "Профиль",
  match: "Матч",
  hypothesis: "Гипотеза",
};

function isArtifactRef(
  ref: SourceRefOut | HarnessArtifactRefOut,
): ref is HarnessArtifactRefOut {
  return "artifactId" in ref;
}

function visibleRefs(
  deliverable: DeliverableOut,
): (SourceRefOut | HarnessArtifactRefOut)[] {
  const refs = deliverable.current_revision.source_refs;
  if (deliverable.product_type === "HUNT_REPORT") {
    return refs.filter(isArtifactRef);
  }
  return refs.filter((ref) => !isArtifactRef(ref));
}

function refText(ref: SourceRefOut | HarnessArtifactRefOut): string {
  if (isArtifactRef(ref)) {
    return `Артефакт: ${ref.artifactId} (${ref.digest.slice(0, 12)}…)`;
  }
  return `${ENTITY_LABELS[ref.entity]} ${ref.revision_id.slice(0, 8)}… · ${ref.digest.slice(0, 12)}…`;
}

function refSummaryLabel(ref: SourceRefOut | HarnessArtifactRefOut): string {
  return isArtifactRef(ref) ? "артефакт" : ENTITY_LABELS[ref.entity].toLowerCase();
}

export type ReportsViewProps = {
  readonly items: DeliverableOut[] | null;
  readonly error: unknown;
  readonly devEmail?: string | undefined;
};

export function ReportsView({ items, error, devEmail }: ReportsViewProps) {
  return (
    <div className="page">
      <h1>Отчёты и уведомления</h1>
      <p className="muted">
        Утверждённые отчёты по гипотезам, уведомления из разведданных и отчёты ханта:
        экспорт, запись доставки человеком и триаж фидбэка.
      </p>
      {Boolean(error) && <ErrorBanner error={error} />}
      {!items && !error && <LoadingState />}
      {items && items.length === 0 && (
        <EmptyState
          title="Отчётов пока нет"
          hint="Утвердите гипотезу, создайте уведомление или завершите хант с H3 ACCEPT."
          chips={["гипотеза", "уведомление", "HUNT_REPORT"]}
        />
      )}
      <div className="intel-list" data-testid="product-list">
        {items?.map((deliverable) => {
          const revision = deliverable.current_revision;
          const refs = visibleRefs(deliverable);
          return (
            <article
              key={deliverable.id}
              className="card deliverable-card"
              data-testid="product-card"
              data-product-type={deliverable.product_type}
            >
              <div className="row spread deliverable-card__head">
                <span className="badge deliverable-badge" data-testid="deliverable-type-badge">
                  {TYPE_LABELS[deliverable.product_type]}
                </span>
                <small className="mono muted">ревизия {revision.revision_no}</small>
              </div>
              <h2>{revision.title}</h2>
              <p className="deliverable-body">{revision.body}</p>
              {refs.length > 0 ? (
                <>
                  <p
                    className="deliverable-sources"
                    data-testid="deliverable-sources-summary"
                  >
                    Источники: {refs.map(refSummaryLabel).join(" · ")}
                  </p>
                  <TechnicalDetails
                    summary="Источники и digest"
                    testId="deliverable-refs-details"
                  >
                    <ul className="deliverable-refs" data-testid="deliverable-refs">
                      {refs.map((ref, index) => (
                        <li key={`${ref.digest}-${index}`} className="deliverable-ref">
                          {refText(ref)}
                        </li>
                      ))}
                    </ul>
                    <div className="deliverable-ref-copy">
                      {refs.map((ref, index) => (
                        <CopyValue
                          key={`copy-${ref.digest}-${index}`}
                          value={ref.digest}
                          label={`digest источника ${index + 1}`}
                          display={`digest ${ref.digest.slice(0, 12)}…`}
                        />
                      ))}
                    </div>
                  </TechnicalDetails>
                </>
              ) : null}
              <ExportPanel
                productId={deliverable.id}
                revisionId={revision.id}
                devEmail={devEmail}
              />
              <DeliveryHistory
                productId={deliverable.id}
                revisionId={revision.id}
                devEmail={devEmail}
              />
            </article>
          );
        })}
      </div>
    </div>
  );
}

export function ReportsPage() {
  const { devEmail } = useWorkspace();
  const [items, setItems] = useState<DeliverableOut[] | null>(null);
  const [error, setError] = useState<unknown>(null);

  useEffect(() => {
    let cancelled = false;
    setItems(null);
    setError(null);
    fetchDeliverables({ devEmail })
      .then((rows) => {
        if (!cancelled) setItems(rows);
      })
      .catch((cause: unknown) => {
        if (!cancelled) setError(cause);
      });
    return () => {
      cancelled = true;
    };
  }, [devEmail]);

  return <ReportsView items={items} error={error} devEmail={devEmail} />;
}
