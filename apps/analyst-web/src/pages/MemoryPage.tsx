import { MemoryPanel } from "../features/memory/MemoryPanel";

export function MemoryPage() {
  return (
    <div className="page">
      <h1>Память решений</h1>
      <p className="muted">
        Исторические решения по выбранному scope: только своя организация и явно
        общие записи. Каждая запись привязана к точной ревизии и digest; если
        контекст изменился, запись помечается как UNKNOWN / needs-context.
      </p>
      <MemoryPanel />
    </div>
  );
}
