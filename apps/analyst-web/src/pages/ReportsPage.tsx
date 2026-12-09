import { useEffect, useState } from "react";

import { fetchProducts, type Product } from "../api/review";
import { EmptyState, ErrorBanner, LoadingState } from "../components/states";
import { DeliveryHistory } from "../features/products/DeliveryHistory";
import { ExportPanel } from "../features/products/ExportPanel";
import { useWorkspace } from "../workspace";

export function ReportsPage() {
  const { devEmail } = useWorkspace();
  const [items, setItems] = useState<Product[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    setItems(null);
    fetchProducts({ devEmail })
      .then((rows) => {
        if (!cancelled) setItems(rows);
      })
      .catch((cause: unknown) => {
        if (!cancelled) setError(cause instanceof Error ? cause.message : "Ошибка");
      });
    return () => {
      cancelled = true;
    };
  }, [devEmail]);

  return (
    <div className="page">
      <h1>Отчёты и уведомления</h1>
      <p className="muted">
        Черновики уведомлений из утверждённых гипотез. Отправка и доставка в M1 отсутствуют.
      </p>
      {error && <ErrorBanner error={new Error(error)} />}
      {!items && !error && <LoadingState />}
      {items && items.length === 0 && (
        <EmptyState
          title="Черновиков пока нет"
          hint="Утверди гипотезу на ревью и создай черновик уведомления из разбора материала."
        />
      )}
      <div className="intel-list" data-testid="product-list">
        {items?.map((product) => (
          <article key={product.id} className="card" data-testid="product-card">
            <small>Черновик · ревизия {product.current_revision.revision_no}</small>
            <h2>{product.current_revision.title}</h2>
            <p>{product.current_revision.body}</p>
            <small className="muted">
              Источники: {product.current_revision.source_refs.map((ref) => ref.entity).join(", ")}
            </small>
            <ExportPanel
              productId={product.id}
              revisionId={product.current_revision.id}
              devEmail={devEmail}
            />
            <DeliveryHistory
              productId={product.id}
              revisionId={product.current_revision.id}
              devEmail={devEmail}
            />
          </article>
        ))}
      </div>
    </div>
  );
}
