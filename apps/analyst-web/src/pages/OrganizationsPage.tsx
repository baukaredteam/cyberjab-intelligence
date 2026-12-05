import { EmptyState, ErrorBanner, LoadingState } from "../components/states";
import { useWorkspace } from "../workspace";

export function OrganizationsPage() {
  const { customers, customersStatus } = useWorkspace();
  if (customersStatus === "pending") {
    return <LoadingState />;
  }
  if (customersStatus === "error") {
    return <ErrorBanner error={new Error("Не удалось загрузить организации")} />;
  }
  if (customers.length === 0) {
    return <EmptyState title="Нет доступных организаций" />;
  }
  return (
    <div className="page">
      <h1>Организации</h1>
      <p className="muted">Только организации, доступные текущей учётной записи. Профили только для чтения.</p>
      <div className="card-grid">
        {customers.map((customer) => (
          <article key={customer.id} className="card">
            <small>Организация</small>
            <h2>{customer.name}</h2>
            <p className="muted">Отрасль: {customer.sector ?? "неизвестна"}</p>
            <small className="mono">{customer.id}</small>
          </article>
        ))}
      </div>
    </div>
  );
}
