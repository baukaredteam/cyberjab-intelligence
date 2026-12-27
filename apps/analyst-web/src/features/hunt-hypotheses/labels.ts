import type { HuntHypothesisCard } from "./api";

export type HuntStatus = HuntHypothesisCard["status"];
export type HuntConfidence = HuntHypothesisCard["admiralty"]["confidence"];

export const STATUS_LABELS: Record<HuntStatus, string> = {
  PROPOSED: "Предложена",
  IN_REVIEW: "На ревью",
  ACCEPTED: "Принята к охоте",
  REJECTED: "Отклонена",
};

export const CONFIDENCE_LABELS: Record<HuntConfidence, string> = {
  LOW: "Низкая",
  MODERATE: "Средняя",
  HIGH: "Высокая",
};

export function shortId(value: string | null | undefined): string {
  if (!value) {
    return "—";
  }
  return value.length > 12 ? `${value.slice(0, 12)}…` : value;
}
