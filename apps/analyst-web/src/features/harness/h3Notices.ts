import type { H3DecisionOut } from "./api";

export function h3QueueNotice(out: H3DecisionOut): string {
  if (out.decision === "REJECT") {
    return "H3 REJECT: отчёт отклонён · HUNT_REPORT не создан · память не записана · 0 доставок.";
  }
  if (out.memoryDeferred) {
    return "H3 ACCEPT: MEMORY_CANDIDATE_DEFERRED · отчёт DRAFT · 0 доставок.";
  }
  return `H3 ACCEPT: HUNT_REPORT DRAFT · memory.accept ${out.memoryRecordIds.length} · 0 доставок.`;
}

export function h3PanelNotice(out: H3DecisionOut): string {
  if (out.decision === "REJECT") {
    return "H3 REJECT · отчёт отклонён: HUNT_REPORT не создан, память не записана, 0 доставок.";
  }
  if (out.memoryDeferred) {
    return "H3 ACCEPT · MEMORY_CANDIDATE_DEFERRED: память не записана без ручной ревизии.";
  }
  return `H3 ACCEPT · HUNT_REPORT DRAFT создан · memory.accept записей ${out.memoryRecordIds.length}.`;
}
