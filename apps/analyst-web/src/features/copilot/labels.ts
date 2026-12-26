import type { CopilotContextRef, CopilotSuggestionTargetKind } from "./api";

export const COPILOT_CAPABLE_ROLES = [
  "hypothesis_generator",
  "hunt_planner",
  "field_onboarding",
  "field_mapper",
] as const;

export type CopilotCapableRole = (typeof COPILOT_CAPABLE_ROLES)[number];

export const COPILOT_CHAT_ROLES = [
  "ANALYST",
  "REVIEWER",
  "CUSTOMER_STEWARD",
  "SECURITY_ADMIN",
] as const;

export type CopilotChatRole = (typeof COPILOT_CHAT_ROLES)[number];

export const COPILOT_ROLE_LABELS: Record<string, string> = {
  hypothesis_generator: "Генератор гипотез",
  hunt_planner: "Планировщик охоты",
  field_onboarding: "Онбординг полей",
  field_mapper: "Сопоставление полей",
};

export const COPILOT_AGENT_ROLE_LABELS: Record<string, string> = {
  ...COPILOT_ROLE_LABELS,
  copilot: "Copilot",
};

export const SUGGESTION_TARGET_LABELS: Record<CopilotSuggestionTargetKind, string> = {
  HUNT_HYPOTHESIS: "Гипотеза охоты H1",
  HUNT_PLAN: "План охоты",
  QUERY_DRAFT: "Черновик AQL",
  FIELD_MAPPING: "Маппинг полей",
  REPORT_DRAFT: "Черновик отчёта",
  MEMORY_CANDIDATE: "Кандидат в память",
  NOTE: "Заметка",
};

export const SUGGESTION_STATUS_LABELS: Record<string, string> = {
  PROPOSED: "PROPOSED",
  APPLIED: "APPLIED",
  DISCARDED: "DISCARDED",
  SUPERSEDED: "SUPERSEDED",
};

export const CONTEXT_KIND_LABELS: Record<string, string> = {
  CLIENT: "Без объекта",
  REPORT: "Отчёт",
  HUNT_HYPOTHESIS: "Гипотеза",
  HARNESS_RUN: "Run",
  FIELD_ONBOARDING: "Онбординг",
};

export const APPLY_ROLE_HINTS: Record<CopilotSuggestionTargetKind, string> = {
  HUNT_HYPOTHESIS: "ANALYST",
  HUNT_PLAN: "ANALYST",
  QUERY_DRAFT: "ANALYST",
  FIELD_MAPPING: "CUSTOMER_STEWARD",
  REPORT_DRAFT: "REVIEWER",
  MEMORY_CANDIDATE: "REVIEWER",
  NOTE: "ANALYST",
};

export const TOOL_VERDICT_PILL: Record<string, string> = {
  ALLOW: "pill--match",
  DENY: "pill--no_match",
  STOP: "pill--unknown",
};

export function isCopilotCapableRole(role: string): role is CopilotCapableRole {
  return (COPILOT_CAPABLE_ROLES as readonly string[]).includes(role);
}

export function hasCopilotChatRole(roles: readonly string[]): boolean {
  return roles.some((role) => (COPILOT_CHAT_ROLES as readonly string[]).includes(role));
}

export function shortId(value: string | null | undefined): string {
  if (!value) {
    return "—";
  }
  return value.length > 8 ? `${value.slice(0, 8)}…` : value;
}

export function formatCopilotDate(value: string | null | undefined, fallback = "—"): string {
  if (!value) {
    return fallback;
  }
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) {
    return fallback;
  }
  try {
    return new Intl.DateTimeFormat("ru-RU", {
      day: "2-digit",
      month: "2-digit",
      year: "numeric",
      hour: "2-digit",
      minute: "2-digit",
    }).format(date);
  } catch {
    return value;
  }
}

export function formatCopilotDay(value: string | null | undefined): string {
  if (!value) {
    return "—";
  }
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) {
    return value;
  }
  try {
    return new Intl.DateTimeFormat("ru-RU", {
      day: "2-digit",
      month: "2-digit",
      year: "numeric",
    }).format(date);
  } catch {
    return value;
  }
}

export function contextChipText(context: CopilotContextRef | null | undefined): string {
  if (!context || context.kind === "CLIENT") {
    return "Без объекта";
  }
  if (context.kind === "REPORT") {
    return `Отчёт · rev ${shortId(context.reportRevisionId)}`;
  }
  if (context.kind === "HUNT_HYPOTHESIS") {
    return `Гипотеза H-${shortId(context.huntHypothesisId)}`;
  }
  if (context.kind === "HARNESS_RUN") {
    return `Run · ${shortId(context.harnessRunId)}`;
  }
  return `Онбординг · ${shortId(context.onboardingThreadId)}`;
}

export function applyRoleHint(targetKind: CopilotSuggestionTargetKind): string {
  return APPLY_ROLE_HINTS[targetKind];
}
