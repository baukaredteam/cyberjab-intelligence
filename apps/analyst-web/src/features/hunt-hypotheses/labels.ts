import type { HuntHypothesisCard } from "./api";

export type HuntStatus = HuntHypothesisCard["status"];
export type HuntConfidence = HuntHypothesisCard["admiralty"]["confidence"];

export const STATUS_LABELS: Record<HuntStatus, string> = {
  PROPOSED: "На рассмотрении",
  IN_REVIEW: "На ревью",
  ACCEPTED: "Принята",
  REJECTED: "Отклонена",
};

export const STATUS_PILL: Record<HuntStatus, string> = {
  PROPOSED: "pill pill--unknown",
  IN_REVIEW: "pill pill--unknown",
  ACCEPTED: "pill pill--match",
  REJECTED: "pill pill--no_match",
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
