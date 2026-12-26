import type { components } from "../../api/generated";
import type { ArtifactView, GateResultView, HitDisposition, HuntOutcomeType, RunView } from "./api";

export type EventType = components["schemas"]["RunEventView"]["eventType"];
export type ArtifactType = ArtifactView["artifactType"];
export type GateOutcome = GateResultView["outcome"];

export const STAGE_LABELS: Record<string, string> = {
  S0: "Контекст",
  S1: "IntelBrief",
  S2: "Гипотезы",
  S3: "План",
  S4: "AQL",
  S6: "Итоги",
  S7: "Отчёт",
  H1: "Ревью гипотез",
  H2: "Ревью итогов",
  H3: "Ревью отчёта",
  DONE: "Готово",
};

export const RUN_STATUS_LABELS: Record<RunView["status"], string> = {
  RUNNING: "Выполняется",
  WAITING_HUMAN: "Ждёт ревью",
  COMPLETED: "Завершён",
  CANCELLED: "Отменён",
  FAILED: "Ошибка",
  NO_GO: "NO-GO",
};

export const RUN_STATUS_PILL: Record<RunView["status"], string> = {
  RUNNING: "pill pill--unknown",
  WAITING_HUMAN: "pill pill--unknown",
  COMPLETED: "pill pill--match",
  CANCELLED: "pill pill--not_applicable",
  FAILED: "pill pill--no_match",
  NO_GO: "pill pill--no_match",
};

export const ARTIFACT_TYPE_LABELS: Record<ArtifactType, string> = {
  RUN_CONTEXT: "RUN_CONTEXT · контекст",
  INTEL_BRIEF: "INTEL_BRIEF · разведсводка",
  HYPOTHESIS_PROPOSAL: "HYPOTHESIS_PROPOSAL · предложения",
  HUNT_PLAN: "HUNT_PLAN · план охоты",
  QUERY_DRAFT: "QUERY_DRAFT · AQL-черновики",
  HUNT_HYPOTHESIS_CARD_VIEW: "Хант-гипотеза",
  HUNT_OUTCOME: "HUNT_OUTCOME · итог охоты",
  HUNT_REPORT_DRAFT: "HUNT_REPORT_DRAFT · черновик",
  MEMORY_CANDIDATE: "Кандидаты памяти",
};

export const EVENT_TYPE_LABELS: Record<EventType, string> = {
  RUN_CREATED: "Run создан",
  STAGE_STARTED: "Стадия начата",
  ARTIFACT_APPENDED: "Артефакт добавлен",
  GATE_RESULT: "Гейт",
  TOOL_DECISION: "Решение policy",
  HUMAN_DECISION: "Решение человека",
  STAGE_FAILED: "Стадия остановлена",
  RUN_FINISHED: "Run завершён",
  KILLED: "Kill-switch",
  CANCELLED: "Run отменён",
};

export const GATE_OUTCOME_LABELS: Record<GateOutcome, string> = {
  PASS: "PASS",
  FAIL: "FAIL",
  NEEDS_CONTEXT: "NEEDS_CONTEXT",
  SKIP: "SKIP",
  GO: "GO",
  CONDITIONAL: "CONDITIONAL",
  NO_GO: "NO-GO",
  INCONCLUSIVE: "INCONCLUSIVE",
  ESCALATE: "ESCALATE",
  ACCEPT: "ACCEPT",
  REJECT: "REJECT",
  REQUEST_CHANGES: "REQUEST_CHANGES",
};

export const GATE_OUTCOME_PILL: Record<GateOutcome, string> = {
  PASS: "pill pill--match",
  GO: "pill pill--match",
  ACCEPT: "pill pill--match",
  CONDITIONAL: "pill pill--unknown",
  NEEDS_CONTEXT: "pill pill--unknown",
  REQUEST_CHANGES: "pill pill--unknown",
  INCONCLUSIVE: "pill pill--unknown",
  SKIP: "pill pill--not_applicable",
  FAIL: "pill pill--no_match",
  NO_GO: "pill pill--no_match",
  REJECT: "pill pill--no_match",
  ESCALATE: "pill pill--no_match",
};

export const HUNT_STATUS_LABELS: Record<string, string> = {
  PROPOSED: "Предложена",
  IN_REVIEW: "На ревью",
  ACCEPTED: "Принята к охоте",
  REJECTED: "Отклонена",
};

export const HIT_DISPOSITIONS: readonly HitDisposition[] = [
  "TP",
  "FP",
  "BENIGN",
  "UNDETERMINED",
];

export const HIT_DISPOSITION_LABELS: Record<HitDisposition, string> = {
  TP: "TP · true positive",
  FP: "FP · false positive",
  BENIGN: "BENIGN · benign",
  UNDETERMINED: "UNDETERMINED · не определено",
};

export const MVP_TYPED_OUTCOMES: readonly HuntOutcomeType[] = [
  "VISIBILITY_GAP",
  "DETECTION_OPPORTUNITY",
  "SUSPICIOUS_SECURITY_EVENT",
  "HUNT_OPPORTUNITY",
];

export const TYPED_OUTCOME_LABELS: Record<HuntOutcomeType, string> = {
  VISIBILITY_GAP: "Пробел видимости",
  DETECTION_OPPORTUNITY: "Возможность для детекта",
  SUSPICIOUS_SECURITY_EVENT: "Подозрительное событие безопасности",
  HUNT_OPPORTUNITY: "Возможность новой охоты",
};

export type RunPrimaryAction = "review" | "advance" | "outcome" | "none";

/** Exactly one primary next action for each Run state (UI-pass §5.4). */
export function runPrimaryAction(run: {
  readonly status: RunView["status"];
  readonly currentStage: string;
}): RunPrimaryAction {
  if (run.status === "WAITING_HUMAN") {
    return ["H1", "H2", "H3"].includes(run.currentStage) ? "review" : "none";
  }
  if (run.status !== "RUNNING") {
    return "none";
  }
  if (run.currentStage === "S6") {
    return "outcome";
  }
  return ["S0", "S1", "S2", "S3", "S4", "S7"].includes(run.currentStage)
    ? "advance"
    : "none";
}

export function advanceLabel(stage: string): string {
  if (stage === "S0") {
    return "Зафиксировать контекст";
  }
  if (stage === "S7") {
    return "Сформировать черновик отчёта";
  }
  return "Следующий этап";
}

export function nextStepText(run: {
  readonly status: RunView["status"];
  readonly currentStage: string;
}): string {
  if (run.status === "WAITING_HUMAN") {
    switch (run.currentStage) {
      case "H1":
        return "ревьюер принимает или отклоняет хант-гипотезы в очереди ревью";
      case "H2":
        return "ревьюер принимает итоги охоты в очереди ревью";
      case "H3":
        return "ревьюер публикует черновик отчёта; память — только после ручного H3";
      default:
        return "run ждёт решения человека";
    }
  }
  if (run.status === "RUNNING" && run.currentStage === "S6") {
    return "внесите итоги охоты в форму ниже";
  }
  if (run.status === "RUNNING") {
    return "выполните следующий этап";
  }
  return "действий не требуется";
}

export const VERDICT_LABELS: Record<string, string> = {
  SUPPORTED: "SUPPORTED · подтверждена",
  REFUTED: "REFUTED · опровергнута",
  INCONCLUSIVE: "INCONCLUSIVE · неубедительно",
};
