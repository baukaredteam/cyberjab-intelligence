# CyberJab Intelligence Center

Status: M0 draft, pending independent review and baseline acceptance.

CyberJab extends MANTIS for internal CTI analysts, hunters, SOC staff, detection engineers, leads and administrators. One centralized application holds shared intelligence and customer-private contexts. Customers are serviced organizations. Customer authentication, portal features, public onboarding, billing, external delivery, separate customer deployments and live QRadar integration are outside this release. Use synthetic fixtures. Future DRAPE, Athar and brand-monitoring research has no MVP dependencies.

## Product behavior

- Internal users authenticate and work only within explicit grants. Leads view aggregate metrics over authorized contexts. Administrators manage grants and restricted configuration. Analysts can switch between assigned contexts within one authenticated session.
- Customer Registry supports creation, editing, archiving and search by immutable ID, with business, geography, industry, retention, confidentiality and analyst assignments. Manual QRadar inventory records instance and domain associations, log-source types, DSMs, event categories, approved field mappings, telemetry, retention, verification and revisions.
- Versioned PIRs record a decision, question, owner, priority, criteria and review cadence. A relevance record covers industry, geography, technology, PIR alignment and freshness. Impact and feasibility are separate dimensions. An absent or stale inventory leaves applicability or feasibility unknown when evidence is insufficient.
- Threadlinqs is the primary additional provider. Validate authentication, access, pagination, rate limits, stable IDs, licensing and permitted retention before enabling live ingestion. Preserve provider identifier, timestamps, artifact version, references, visibility and claim provenance. Idempotent fixture reimport creates no duplicate claims. Assess source reliability and claim credibility independently on the Admiralty scale. Distinguish source lineage when evaluating corroboration.
- Hypothesis Studio supports single customer, selected customers and global triage over authorized profiles. Each customer gets an isolated input and result, based on shared evidence and that customer's selected revisions. Drafts include claim references, PIR alignment, rationale, expected observations, alternatives, falsification conditions, required and available telemetry, evidence gaps, confidence rationale, reviewer, state and version. Proposals that are unsupported, duplicated, non-falsifiable, irrelevant or contradicted are rejected or returned for evidence; unknown credibility and missing telemetry are recorded caveats, never automatic rejection. Manual authoring remains supported. AI-assisted generation and a structured AI challenge consume only accepted assessments, active PIRs and authorized customer context, run on a mock provider until the egress policy is approved, and always require independent human review. Analyst review precedes approval.
- Base lifecycle is DRAFT → UNDER_REVIEW → APPROVED → VALIDATION_PENDING → VALIDATION_IN_PROGRESS → CONFIRMED, NOT_OBSERVED or INCONCLUSIVE → CLOSED. NEEDS_EVIDENCE, DATA_GAP and REJECTED require explicit permitted transitions, reasons and audit evidence. Validate manually using authorized processes. Record scope, outcome, visibility and limits. Allow version history, archive and authorized internal report export.
- Configure application and organization name, logo, favicon, login identity, sidebar, title and reports. Use the owner-supplied assets when available.

## Delivery sequence

| Milestone | Depends on | Acceptance |
| --- | --- | --- |
| M0 | Upstream and project access | Exact import, signed-off transition, runtime and preservation baseline, independent security review |
| M1 | M0 GO | Authorized analyst creates/selects one persistent customer. Unassigned analyst cannot list/read/update/select it. Audit and original MANTIS login work |
| M2 | M1 | Synthetic inventory and PIR round trip, scoped read/write, revision audit and unknown-data behavior |
| M3 | M1 | Idempotent fixture ingestion, claim provenance, rejected invalid/restricted data, verified provider contract |
| M4 | M2 and M3 | Independent ratings, scoped relevance, feasibility and lineage-aware corroboration |
| M5 | M4 | Manual and AI-assisted evidence-linked drafts with deterministic gates and independent human review, followed by verified isolated multi-customer and global triage; AI runs on a mock provider until the egress policy is approved |
| M6 | M5 | Audited manual validation, scoped results, findings and internal export |
| M7 | M6 | Full upstream regression, upgrade, recovery and independent security evidence |

See [security model](security-model.md), [upstream baseline](upstream-baseline.md), [preservation matrix](preservation-matrix.md) and [M5 scope](scope-m5-hypothesis-studio.md).
