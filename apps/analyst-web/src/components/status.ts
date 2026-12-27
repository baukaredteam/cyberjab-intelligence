export type StatusTone = "neutral" | "info" | "wait" | "success" | "danger";

export type StatusSpec = {
  readonly code: string;
  readonly label: string;
  readonly tone: StatusTone;
};

function spec(code: string, label: string, tone: StatusTone): StatusSpec {
  return { code, label, tone };
}

const fallback = (code: string): StatusSpec => spec(code, code, "neutral");

export function runStatus(status: string, stage?: string | null): StatusSpec {
  switch (status) {
    case "RUNNING":
      return spec("RUNNING", "Выполняется", "info");
    case "WAITING_HUMAN":
      return ["H1", "H2", "H3"].includes(stage ?? "")
        ? spec("WAITING_HUMAN", "Ждёт ревью", "wait")
        : spec("WAITING_HUMAN", "Ждёт решения", "wait");
    case "COMPLETED":
      return spec("COMPLETED", "Завершён", "success");
    case "CANCELLED":
      return spec("CANCELLED", "Отменён", "neutral");
    case "FAILED":
      return spec("FAILED", "Ошибка", "danger");
    case "NO_GO":
      return spec("NO_GO", "NO-GO", "danger");
    default:
      return fallback(status);
  }
}

export function huntStatus(status: string): StatusSpec {
  switch (status) {
    case "PROPOSED":
      return spec("PROPOSED", "Предложена", "neutral");
    case "IN_REVIEW":
      return spec("IN_REVIEW", "На ревью", "wait");
    case "ACCEPTED":
      return spec("ACCEPTED", "Принята к охоте", "success");
    case "REJECTED":
      return spec("REJECTED", "Отклонена", "danger");
    default:
      return fallback(status);
  }
}

export function copilotSuggestionStatus(status: string): StatusSpec {
  switch (status) {
    case "PROPOSED":
      return spec("PROPOSED", "Предложение", "neutral");
    case "APPLIED":
      return spec("APPLIED", "Применено", "success");
    case "DISCARDED":
      return spec("DISCARDED", "Отклонено", "neutral");
    case "SUPERSEDED":
      return spec("SUPERSEDED", "Заменено", "neutral");
    default:
      return fallback(status);
  }
}

export function gateStatus(outcome: string): StatusSpec {
  switch (outcome) {
    case "PASS":
    case "GO":
    case "ACCEPT":
      return spec(outcome, outcome, "success");
    case "FAIL":
    case "REJECT":
    case "ESCALATE":
      return spec(outcome, outcome, "danger");
    case "NO_GO":
      return spec("NO_GO", "NO-GO", "danger");
    case "CONDITIONAL":
    case "NEEDS_CONTEXT":
    case "REQUEST_CHANGES":
      return spec(outcome, outcome, "wait");
    case "INCONCLUSIVE":
    case "SKIP":
      return spec(outcome, outcome, "neutral");
    default:
      return fallback(outcome);
  }
}

export function artifactStatus(status: string, huntCard = false): StatusSpec {
  if (huntCard) {
    return huntStatus(status);
  }
  switch (status) {
    case "ACCEPTED":
      return spec("ACCEPTED", "Принят", "success");
    case "REJECTED":
      return spec("REJECTED", "Отклонён", "danger");
    case "PROPOSED":
      return spec("PROPOSED", "Предложен", "neutral");
    default:
      return fallback(status);
  }
}

export function agentDefinitionStatus(status: string): StatusSpec {
  switch (status) {
    case "APPROVED":
      return spec("APPROVED", "Одобрен", "success");
    case "REJECTED":
      return spec("REJECTED", "Отклонён", "danger");
    case "PROPOSED":
      return spec("PROPOSED", "Предложен", "neutral");
    default:
      return fallback(status);
  }
}

export function sessionStatus(status: string): StatusSpec {
  switch (status) {
    case "completed":
    case "COMPLETED":
      return spec(status, "Завершена", "success");
    case "failed":
    case "FAILED":
      return spec(status, "Ошибка", "danger");
    case "running":
    case "RUNNING":
      return spec(status, "Выполняется", "info");
    case "queued":
    case "QUEUED":
    case "pending":
    case "PENDING":
      return spec(status, "В очереди", "wait");
    default:
      return fallback(status);
  }
}

export function agentRunStatus(status: string): StatusSpec {
  switch (status) {
    case "SUCCEEDED":
    case "SUCCESS":
      return spec(status, "Завершён", "success");
    case "FAILED":
    case "ERROR":
      return spec(status, "Ошибка", "danger");
    case "RUNNING":
      return spec(status, "Выполняется", "info");
    default:
      return fallback(status);
  }
}

export function hypothesisProposalStatus(status: string): StatusSpec {
  switch (status) {
    case "PROPOSED":
      return spec("PROPOSED", "Предложена", "neutral");
    case "ACCEPTED":
      return spec("ACCEPTED", "Принята", "success");
    case "REJECTED":
      return spec("REJECTED", "Отклонена", "danger");
    default:
      return fallback(status);
  }
}

export function reviewQueueStatus(): StatusSpec {
  return spec("UNDER_REVIEW", "Ждёт решения", "wait");
}

export function feedbackStatus(status: string): StatusSpec {
  switch (status) {
    case "TRIAGED":
      return spec("TRIAGED", "Триаж выполнен", "success");
    case "DRAFT":
      return spec("DRAFT", "Черновик", "wait");
    case "HUMAN_RECORDED":
      return spec("HUMAN_RECORDED", "Зафиксирована человеком", "neutral");
    default:
      return fallback(status);
  }
}
