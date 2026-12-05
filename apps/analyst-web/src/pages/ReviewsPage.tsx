import { EmptyState } from "../components/states";

export function ReviewsPage() {
  return (
    <div className="page">
      <h1>На ревью</h1>
      <EmptyState
        title="Очередь ревью появится в M1-06"
        hint="Сюда попадут переданные ревизии гипотез с независимым решением ревьюера."
      />
    </div>
  );
}
