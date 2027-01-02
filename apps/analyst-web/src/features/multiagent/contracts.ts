import type { components } from "../../api/generated";

/**
 * The M15-07 analyst contract already ships every DTO; this module only re-exports the
 * generated names under short aliases so the feature never invents a parallel type.
 */
export type AgentProfileIn = components["schemas"]["AgentProfileIn"];
export type AgentProfileOut = components["schemas"]["AgentProfileOut"];
export type ProfileDecisionIn = components["schemas"]["ProfileDecisionIn"];
export type ProviderKeyEntry = components["schemas"]["ProviderKeyEntry"];
export type ProviderKeysOut = components["schemas"]["ProviderKeysOut"];
export type ToolDescriptor = components["schemas"]["ToolDescriptor"];
export type BudgetLimits = components["schemas"]["BudgetLimits"];
export type CandidateRunIn = components["schemas"]["CandidateRunIn"];
export type CandidateRunOut = components["schemas"]["CandidateRunOut"];
export type CandidateRunDetailOut = components["schemas"]["CandidateRunDetailOut"];
export type CandidateOut = components["schemas"]["CandidateOut"];
export type CandidateValidationOut = components["schemas"]["CandidateValidationOut"];
export type ConsolidationOut = components["schemas"]["ConsolidationOut"];
export type ModelCallSummaryOut = components["schemas"]["ModelCallSummaryOut"];
export type WorkerTaskOut = components["schemas"]["WorkerTaskOut"];
export type ExecutionEvent = components["schemas"]["ExecutionEvent"];
export type AgentMemoryOut = components["schemas"]["AgentMemoryOut"];
export type PromoteIn = components["schemas"]["PromoteIn"];
export type PromotionOut = components["schemas"]["PromotionOut"];

/**
 * `GET /profiles` does not expose the profile author (the M15-07 `AgentProfileOut` has no
 * `createdBy`), so the self-review guard reads it defensively and the server stays the
 * authority (it returns 403 for the author). See docs/evidence/M15-08.md.
 */
export type AgentProfileWithAuthor = AgentProfileOut & {
  readonly createdBy?: string | null;
};

export type RunStatus = CandidateRunDetailOut["status"];
export type WorkerTaskStatus = WorkerTaskOut["status"];
export type CandidateValidationStatus = CandidateOut["validationStatus"];
export type ProfileStatus = AgentProfileOut["status"];
