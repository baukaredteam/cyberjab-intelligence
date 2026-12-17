import { postJson, request, type RequestContext } from "../../api/client";
import type { components } from "../../api/generated";

/** Shared M10 DTO aliases from the generated analyst contract. */
export type HuntHypothesisCard = components["schemas"]["HuntHypothesisCard"];
export type HuntHypothesisView = components["schemas"]["HuntHypothesisView"];
export type HuntDecisionRequest = components["schemas"]["HuntDecisionRequest"];
export type HuntReviewOut = components["schemas"]["HuntReviewOut"];
export type HuntAqlDraft = components["schemas"]["HuntAqlDraft"];
export type HuntEvidenceQuote = components["schemas"]["HuntEvidenceQuote"];
export type HuntLogStructureOut = components["schemas"]["HuntLogStructureOut"];
export type HuntLogUploadIn = components["schemas"]["HuntLogUploadIn"];
export type HuntSuggestionOut = components["schemas"]["HuntSuggestionOut"];
export type HuntSuggestionPreviewOut = components["schemas"]["HuntSuggestionPreviewOut"];
export type HuntPreviewEntry = components["schemas"]["HuntPreviewEntry"];
export type RedactionConfirmIn = components["schemas"]["RedactionConfirmIn"];
export type OnboardingDecisionOut = components["schemas"]["OnboardingDecisionOut"];
export type RevisionProposalRequest = components["schemas"]["RevisionProposalRequest"];

const API = "/api/analyst/v1";

function huntBase(customerId: string): string {
  return `${API}/customers/${customerId}/hunting`;
}

export function fetchHuntQueue(
  customerId: string,
  context: RequestContext,
): Promise<HuntHypothesisView[]> {
  return request<HuntHypothesisView[]>(
    `${huntBase(customerId)}/hypotheses/queue`,
    context,
  );
}

export function fetchHuntHypothesis(
  customerId: string,
  hypothesisId: string,
  context: RequestContext,
): Promise<HuntHypothesisView> {
  return request<HuntHypothesisView>(
    `${huntBase(customerId)}/hypotheses/${hypothesisId}`,
    context,
  );
}

export function decideHuntHypothesis(
  customerId: string,
  hypothesisId: string,
  body: HuntDecisionRequest,
  context: RequestContext,
): Promise<HuntReviewOut> {
  return postJson<HuntReviewOut>(
    `${huntBase(customerId)}/hypotheses/${hypothesisId}/decisions`,
    context,
    body,
  );
}

export function uploadHuntLog(
  customerId: string,
  body: HuntLogUploadIn,
  context: RequestContext,
): Promise<HuntLogStructureOut> {
  return postJson<HuntLogStructureOut>(
    `${huntBase(customerId)}/log-onboarding/uploads`,
    context,
    body,
  );
}

export function confirmHuntRedaction(
  customerId: string,
  uploadId: string,
  body: RedactionConfirmIn,
  context: RequestContext,
): Promise<HuntLogStructureOut> {
  return postJson<HuntLogStructureOut>(
    `${huntBase(customerId)}/log-onboarding/uploads/${uploadId}/redaction-confirmations`,
    context,
    body,
  );
}

export function proposeHuntFields(
  customerId: string,
  uploadId: string,
  context: RequestContext,
): Promise<HuntSuggestionOut> {
  return postJson<HuntSuggestionOut>(
    `${huntBase(customerId)}/log-onboarding/uploads/${uploadId}/proposals`,
    context,
    {},
  );
}

export function fetchHuntSuggestionPreview(
  customerId: string,
  suggestionId: string,
  context: RequestContext,
): Promise<HuntSuggestionPreviewOut> {
  return request<HuntSuggestionPreviewOut>(
    `${huntBase(customerId)}/log-onboarding/suggestions/${suggestionId}/preview`,
    context,
  );
}

export function decideHuntSuggestion(
  customerId: string,
  suggestionId: string,
  body: RevisionProposalRequest,
  context: RequestContext,
): Promise<OnboardingDecisionOut> {
  return postJson<OnboardingDecisionOut>(
    `${huntBase(customerId)}/log-onboarding/suggestions/${suggestionId}/decisions`,
    context,
    body,
  );
}
