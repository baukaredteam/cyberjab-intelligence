import type { StatusSpec, StatusTone } from "../../components/status";
import type {
  CandidateValidationStatus,
  ProfileStatus,
  RunStatus,
  WorkerTaskStatus,
} from "./contracts";

function spec(code: string, label: string, tone: StatusTone): StatusSpec {
  return { code, label, tone };
}

function fallback(code: string): StatusSpec {
  return spec(code, code, "neutral");
}

export function multiagentRunStatus(status: RunStatus | string): StatusSpec {
  switch (status) {
    case "QUEUED":
      return spec("QUEUED", "В очереди", "wait");
    case "RUNNING":
      return spec("RUNNING", "Выполняется", "info");
    case "CONSOLIDATING":
      return spec("CONSOLIDATING", "Консолидация", "info");
    case "AWAITING_H1":
      return spec("AWAITING_H1", "Ждёт ревью H1", "wait");
    case "REJECTED":
      return spec("REJECTED", "Отклонён", "danger");
    case "FAILED":
      return spec("FAILED", "Ошибка", "danger");
    case "CANCELLED":
      return spec("CANCELLED", "Отменён", "neutral");
    default:
      return fallback(status);
  }
}

export function workerTaskStatus(status: WorkerTaskStatus | string): StatusSpec {
  switch (status) {
    case "QUEUED":
      return spec("QUEUED", "В очереди", "wait");
    case "RUNNING":
      return spec("RUNNING", "Выполняется", "info");
    case "COMPLETED":
      return spec("COMPLETED", "Завершена", "success");
    case "BUDGET_STOPPED":
      return spec("BUDGET_STOPPED", "Остановлено бюджетом", "wait");
    case "FAILED":
      return spec("FAILED", "Ошибка", "danger");
    case "DENIED":
      return spec("DENIED", "Отказано", "danger");
    default:
      return fallback(status);
  }
}

export function candidateValidationStatus(
  status: CandidateValidationStatus | string,
): StatusSpec {
  switch (status) {
    case "PENDING":
      return spec("PENDING", "Ожидает", "wait");
    case "PASS":
      return spec("PASS", "Прошёл", "success");
    case "FAIL":
      return spec("FAIL", "Не прошёл", "danger");
    case "PROMOTED":
      return spec("PROMOTED", "Промоушен", "success");
    case "REJECTED":
      return spec("REJECTED", "Отклонён", "neutral");
    default:
      return fallback(status);
  }
}

export function agentProfileStatus(status: ProfileStatus | string): StatusSpec {
  switch (status) {
    case "PROPOSED":
      return spec("PROPOSED", "Предложен", "neutral");
    case "APPROVED":
      return spec("APPROVED", "Одобрен", "success");
    default:
      return fallback(status);
  }
}

export const ROLE_SPECIALTY_LABELS: Record<string, string> = {
  cti_analyst: "CTI-аналитик",
  threat_hunter: "Охотник за угрозами",
  detection_engineer: "Инженер детекций",
  soc_lead: "Руководитель SOC",
};

export const PROVIDER_ALIAS_LABELS: Record<string, string> = {
  in_contour: "в контуре",
  opencode: "OpenCode",
  openrouter: "OpenRouter",
  openai: "OpenAI",
  anthropic: "Anthropic",
};

export const HYPOTHESIS_CLASS_LABELS: Record<string, string> = {
  FLAMES: "FLAMES",
  EMBERS: "EMBERS",
  ALCHEMY: "ALCHEMY",
};

export const MEMORY_ENTRY_LABELS: Record<string, string> = {
  REPORT_PROCESSED: "Отчёт обработан",
  HYPOTHESIS_GENERATED: "Гипотеза сгенерирована",
  HYPOTHESIS_REJECTED: "Гипотеза отклонена",
  TOOL_RESULT_DIGEST: "Дайджест результата инструмента",
  ROUTING_DECISION: "Решение маршрутизации",
};

export const CONSOLIDATION_STRATEGY_LABELS: Record<string, string> = {
  DEDUP_RANK: "Дедупликация и ранжирование",
  ROLE_MERGE: "Слияние по ролям",
};

export const EXECUTION_EVENT_TYPE_LABELS: Record<string, string> = {
  TASK: "Задача",
  MEMORY: "Память",
};

export const TOOL_LABELS: Record<string, string> = {
  extract_ttps: "Извлечение TTP",
  map_to_attck: "Сопоставление с ATT&CK",
  check_telemetry_coverage: "Проверка покрытия телеметрией",
  draft_aql: "Черновик AQL",
  find_chokepoints: "Поиск узких мест",
};

export function label(map: Record<string, string>, code: string): string {
  return map[code] ?? code;
}
