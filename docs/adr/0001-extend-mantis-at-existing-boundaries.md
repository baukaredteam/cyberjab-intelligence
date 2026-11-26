# 0001 Extend MANTIS at existing boundaries

Status: proposed, pending M0 acceptance.

## Context

The pinned MANTIS platform serves its analyst UI as static HTML, CSS and JavaScript from a FastAPI application. The application stores data in feature-specific SQLite databases and local files. It already has workstation and authenticated team-server modes, a personal credential vault and MANTIS AI provider configuration. CyberJab needs mandatory workforce authorization for its customer-scoped workflows and auditable separation of shared intelligence from private context.

## Decision

Extend the FastAPI application and existing analyst navigation. Use additive routers and one explicit application service boundary for customer authorization and workflow transitions. Evaluate SQLite for versioned CyberJab entities within the current deployment model. Reuse team-server workforce identity and existing AI provider configuration subject to independent review. Enable MSSP workflows only with workforce identity and customer grants.

## Consequences

Upstream deployment modes and existing contracts remain part of the preservation baseline. Customer authorization must apply at every data and egress boundary. Confirm migration safety, concurrent writes and recovery before committing to a production persistence contract. Use the existing frontend structure and branding assets as extension points.
