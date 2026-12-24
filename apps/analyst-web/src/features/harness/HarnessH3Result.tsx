import type { H3DecisionOut } from "./api";

export function HarnessH3Result({ result }: { readonly result: H3DecisionOut }) {
  const rejected = result.decision === "REJECT";
  return (
    <section className="harness-h3-result" data-testid="harness-h3-result">
      <h4>Результат H3</h4>
      <p>
        <strong>
          H3 {result.decision} · {result.gateResult.reasonCode}
        </strong>
      </p>
      <p>
        {rejected
          ? "Продукт HUNT_REPORT не создан (не публиковался) · 0 доставок"
          : result.productRevisionId
            ? `HUNT_REPORT DRAFT создан · productRevisionId ${result.productRevisionId} · 0 доставок`
            : "HUNT_REPORT DRAFT не создан · 0 доставок"}
      </p>
      {rejected ? (
        <p data-testid="harness-h3-memory-result">память не записывалась</p>
      ) : result.memoryDeferred ? (
        <p data-testid="harness-h3-memory-result">
          MEMORY_CANDIDATE_DEFERRED · память отложена до ручного memoryRevisionId
        </p>
      ) : (
        <p data-testid="harness-h3-memory-result">
          memory.accept · записей памяти {result.memoryRecordIds.length}
        </p>
      )}
      <p className="muted">
        Run: {result.run.status} / {result.run.currentStage}. Авто-доставок и уведомлений
        нет.
      </p>
    </section>
  );
}
