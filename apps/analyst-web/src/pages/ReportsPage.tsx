import { EmptyState } from "../components/states";

export function ReportsPage() {
  return (
    <div className="page">
      <h1>Отчёты и уведомления</h1>
      <EmptyState
        title="Черновики уведомлений появятся в M1-06"
        hint="Черновик создаётся из утверждённой гипотезы; отправка и доставка в M1 отсутствуют."
      />
    </div>
  );
}
