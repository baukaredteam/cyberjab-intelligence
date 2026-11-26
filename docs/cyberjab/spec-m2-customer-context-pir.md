# M2 — Customer Context and PIR

Status: specification draft for review. The 2026-11-26 revision aligns it with
the merged M1 at `9feee59`. No implementation is included in this branch. This
document does not approve delivery, a migration or a deployment.

## Scope

M2 adds the customer-scoped context that M4–M6 will consume:

- a manual registry of QRadar instances, domains, log source types, DSMs, event
  categories, custom properties and approved field mappings;
- per-customer bindings from customer to instance to domain, with telemetry
  availability and retention observations;
- immutable, verified inventory revisions;
- versioned PIRs with an owner, priority, validity window and review cadence;
- relevance assessments with explicit `MATCHED`, `PARTIALLY_MATCHED`,
  `NOT_MATCHED` and `UNKNOWN` states.

M2 owns the recording scaffold for relevance; independent Admiralty ratings,
business impact and lineage-aware corroboration remain M4 work.

M2 depends on M1 as merged into `main` at `9feee59`
([PR 3](https://github.com/baukaredteam/cyberjab-intelligence/pull/3),
`m1/cti-14-customer-registry`; merged by `44f3ee1`). It reuses the M1 customer
UUID, grant, admin-metadata, audit and `backend/customer_private/registry.db`
boundaries and does not change them.

Out of scope: live QRadar API calls, QRadar configuration writes, AQL execution,
offense/flow ingestion, customer search or editing beyond M1, customer deletion,
AI inference, hypothesis authoring (M5), Admiralty ratings, business-impact
scoring and lineage-aware corroboration (M4), external delivery, scheduled jobs
and any frontend redesign beyond additive screens.

## Sources of truth

| Source | Use |
| --- | --- |
| [`GLOSSARY.md`](https://github.com/baukaredteam/cyberjab-intelligence/blob/m0/project-foundation/GLOSSARY.md) | Customer, customer context, PIR, customer relevance, hypothesis, not observed |
| [`docs/cyberjab/product-spec.md`](https://github.com/baukaredteam/cyberjab-intelligence/blob/m0/project-foundation/docs/cyberjab/product-spec.md) | M2 acceptance intent and delivery order |
| [`docs/cyberjab/security-model.md`](https://github.com/baukaredteam/cyberjab-intelligence/blob/m0/project-foundation/docs/cyberjab/security-model.md) | Workforce, shared, customer-private and restricted boundaries |
| [`ADR 0002`](https://github.com/baukaredteam/cyberjab-intelligence/blob/916e20b/docs/adr/0002-customer-registry-boundaries.md) | M1 authorization, store and audit boundaries |
| [`PR 3`](https://github.com/baukaredteam/cyberjab-intelligence/pull/3) | M1 routes, permissions and storage at `9feee59` |
| `docs/customer-registry.md` | M1 verification record and its inherited workforce-creation limit |
| `backend/native_query_converter.py` | Existing MANTIS QRadar field defaults (unverified, see below) |
| `backend/sigma_converter.py` | Existing MANTIS AQL conversion behavior (not reused for storage) |
| `backend/auth_service.py` | Workforce roles: `admin` and `analyst` only |
| `backend/main.py` | `get_current_user` and `require_admin_user` dependencies |

MANTIS, MISP and HEFAISTOS are referenced only as sources or prior art; their
code is not copied into M2.

### Terminology

The glossary definitions apply unchanged. M2 adds three implementation terms:

- **Inventory revision** — an immutable, analyst-asserted snapshot of the
  customer's QRadar bindings, observability and approved field mappings, with a
  verifier distinct from its author.
- **Inventory state** — the derived freshness of a customer's verified
  inventory: `NONE`, `DRAFT_ONLY`, `VERIFIED` or `STALE`.
- **Relevance assessment** — a recorded, attributed judgment of a claim's
  applicability, PIR alignment and telemetry feasibility for one customer. It
  is not an Admiralty assessment and not a hypothesis.

## Trust boundary and permissions

M2 stays inside the M1 boundary:

- Every request needs a verified workforce session in Team Server mode. A
  deployment that is not a Team Server refuses with `403` before the session
  check.
- Customer content needs a current M1 grant. Every
  `/api/mssp/customers/{customer_id}/…` endpoint returns the same `404` for a
  missing, foreign or inaccessible customer. Identifier-only admin endpoints and
  the QRadar dictionary take no customer ID and are not covered by that rule.
- M2 never queries `registry.db` directly. The route calls the M1
  `CustomerRegistry.open(actor, customer_id)` first and treats its `404` as the
  authorization result. This keeps one grant implementation.
- M2 stores no QRadar credentials, API tokens, certificates, cookies or
  connection strings. The instance registry holds non-secret identity and
  analyst-entered observations only.
- Administrators without a customer grant cannot read inventory, PIR or
  relevance content. They can read identifier-only audit, provision
  capabilities and maintain the QRadar instance dictionary, matching M1.
- Administrator refusal is `403` with the detail `Administrator role required`.
  M1 writes that text without a trailing period in the service and with a
  period in `require_admin_user`, so clients and tests assert the status, not
  the text.
- `admin` and `analyst` are the only MANTIS roles. No `lead` role is invented.
  Lead aggregate behavior from the product spec waits for an owner decision.

### Capabilities

M1 has no capability framework: `create_permissions` is a single boolean per
user. M2 does not extend it. M2 adds `context_permissions`, keyed by
`(user_id, capability)`, under the same rules: provisioned by an administrator,
absent by default, never implied by a role, and effective only together with a
current customer grant.

| Capability | Allows |
| --- | --- |
| `INVENTORY_MANAGE` | Create draft inventory revisions |
| `INVENTORY_VERIFY` | Verify or reject a draft revision; verify individual field mappings |
| `PIR_MANAGE` | Create PIRs and draft revisions; record relevance assessments |
| `PIR_APPROVE` | Activate or retire a PIR revision |

An administrator provisions another active workforce user. Only enabling one's
own capability is refused with `403`; self-disable stays allowed, as in M1.
Verification and activation require a different active workforce account from
the revision author: actor-level separation, not a two-person control. One
administrator can create a second active account through the inherited M1
`POST /api/auth/users` route, grant it the capability and verify with it. M1
records this inherited limit in `docs/customer-registry.md` ("Inherited
workforce-creation limit"); M2 adds no approver and does not refuse grants to
accounts created by the granting administrator. What M2 does enforce: the
verifying or approving actor is a distinct active workforce UUID from
`created_by`, and no actor can verify or approve their own revision.

## Data model

### Store placement

New store: `backend/customer_private/context.db`, a sibling of
`registry.db` in the M1 private directory, which is already ignored by Git.
The M2 store is its own SQLite database with `PRAGMA user_version = 1`, WAL,
foreign keys and a 5 s busy timeout. It claims no cross-database foreign key to
`registry.db` or the workforce store; `customer_id` is an opaque M1 UUID and
`user_id` is an opaque workforce UUID, both validated by the calling route.

Instance-registry rows contain no customer content but live in the same private
store to keep one schema boundary. They are readable only through the M2 routes
below; the store is not exposed as a general configuration API.

### Tables

All timestamps are UTC ISO-8601 strings. PIR `valid_from` and `valid_until` are
UTC calendar dates, so an analyst in another zone may see a one-day boundary
difference; M2 has no per-customer timezone. All IDs are server-generated UUIDs
unless stated. Every table is created inside one transactional schema
initialization; an unknown schema version fails closed.

#### `instances`

| Column | Type | Constraints |
| --- | --- | --- |
| `id` | TEXT | PK, UUID |
| `display_name` | TEXT | NOT NULL, 1–200 chars, unique |
| `deployment_label` | TEXT | NOT NULL, 1–200 chars; free label such as `EU managed console` |
| `console_version` | TEXT | NULL, ≤80 chars; analyst-entered, unverified |
| `status` | TEXT | `ACTIVE` or `RETIRED` |
| `created_at` | TEXT | NOT NULL |
| `created_by` | TEXT | NOT NULL, workforce UUID |
| `updated_at` | TEXT | NOT NULL |

No endpoint, key, certificate or password column exists. `console_version` is a
label, not a claim of support.

#### `domains`

| Column | Type | Constraints |
| --- | --- | --- |
| `id` | TEXT | PK, UUID |
| `instance_id` | TEXT | NOT NULL, FK `instances(id)` |
| `name` | TEXT | NOT NULL, 1–200 chars |
| `description` | TEXT | NOT NULL default `''`, ≤1000 chars |
| `retention_days` | INTEGER | NULL or ≥0; `NULL` means unknown |
| `status` | TEXT | `ACTIVE` or `RETIRED` |
| `created_at`, `created_by`, `updated_at` | TEXT | NOT NULL |

Unique `(instance_id, name)`. A binding always names a domain; "all domains" is
not a valid shorthand.

#### `log_source_types`

| Column | Type | Constraints |
| --- | --- | --- |
| `id` | TEXT | PK, UUID |
| `instance_id` | TEXT | NOT NULL, FK `instances(id)` |
| `name` | TEXT | NOT NULL, 1–200 chars; exact console label |
| `dsm_name` | TEXT | NOT NULL, 1–200 chars; exact DSM label |
| `dsm_version` | TEXT | NULL, ≤80 chars |
| `vendor` | TEXT | NULL, ≤120 chars |
| `product` | TEXT | NULL, ≤120 chars |
| `status` | TEXT | `ACTIVE` or `RETIRED` |
| `created_at`, `created_by`, `updated_at` | TEXT | NOT NULL |

Unique `(instance_id, name)`. These are labels entered by an analyst from the
console; no parser capability is inferred.

#### `event_categories`

| Column | Type | Constraints |
| --- | --- | --- |
| `id` | TEXT | PK, UUID |
| `instance_id` | TEXT | NOT NULL, FK `instances(id)` |
| `category_key` | TEXT | NOT NULL, 1–120 chars; the identifier or label shown in the console |
| `name` | TEXT | NOT NULL, 1–200 chars |
| `parent_key` | TEXT | NULL, ≤120 chars |
| `status` | TEXT | `ACTIVE` or `RETIRED` |
| `created_at`, `created_by`, `updated_at` | TEXT | NOT NULL |

Unique `(instance_id, category_key)`. M2 does not assert numeric category IDs or
a taxonomy; the analyst records what the console documents.

#### `custom_properties`

| Column | Type | Constraints |
| --- | --- | --- |
| `id` | TEXT | PK, UUID |
| `instance_id` | TEXT | NOT NULL, FK `instances(id)` |
| `name` | TEXT | NOT NULL, 1–200 chars |
| `description` | TEXT | NOT NULL default `''`, ≤1000 chars |
| `status` | TEXT | `ACTIVE` or `RETIRED` |
| `created_at`, `created_by`, `updated_at` | TEXT | NOT NULL |

Unique `(instance_id, name)`. Only the property name and the analyst's note are
stored. Property extraction logic stays in QRadar.

#### `inventory_revisions`

| Column | Type | Constraints |
| --- | --- | --- |
| `id` | TEXT | PK, UUID |
| `customer_id` | TEXT | NOT NULL, M1 UUID |
| `revision` | INTEGER | NOT NULL, ≥1 |
| `status` | TEXT | `DRAFT`, `VERIFIED`, `REJECTED` |
| `source_note` | TEXT | NOT NULL, 1–2000 chars; how the data was obtained |
| `content_hash` | TEXT | NOT NULL, SHA-256 over the canonical revision payload |
| `created_at` | TEXT | NOT NULL |
| `created_by` | TEXT | NOT NULL |
| `verified_at` | TEXT | NULL |
| `verified_by` | TEXT | NULL |
| `verification_note` | TEXT | NULL, ≤2000 chars |

Unique `(customer_id, revision)`. `VERIFIED` requires `verified_at`,
`verified_by`, a non-empty verification note and `verified_by != created_by`.
`REJECTED` requires a non-empty verification note. Child rows may be inserted
only while the revision is `DRAFT`; triggers reject `INSERT`, `UPDATE` and
`DELETE` on child tables for non-draft revisions. `content_hash` is recomputed
at verification and must match, otherwise verification returns `409`.

`inventory_state` is derived, never stored:

- `NONE` — no `VERIFIED` revision exists;
- `DRAFT_ONLY` — at least one draft, no verified revision;
- `VERIFIED` — the newest verified revision is at most
  `INVENTORY_MAX_AGE_DAYS` old (default 90);
- `STALE` — the newest verified revision is older than that.

#### Revision snapshot tables

Each snapshot row copies the label it referenced, so later dictionary edits do
not rewrite history.

| Table | Columns |
| --- | --- |
| `revision_bindings` | `revision_id` FK, `instance_id`, `instance_name`, `domain_id`, `domain_name`; PK `(revision_id, domain_id)` |
| `revision_log_sources` | `revision_id` FK, `instance_id`, `log_source_type_id`, `log_source_name`, `dsm_name`, `dsm_version`; PK `(revision_id, log_source_type_id)` |
| `revision_categories` | `revision_id` FK, `event_category_id`, `category_key`, `name`; PK `(revision_id, event_category_id)` |
| `revision_field_mappings` | `revision_id` FK, `instance_id`, `concept`, `qradar_field`, `field_kind`, `verification_status`, `verified_by`, `verified_at`, `verification_note`; PK `(revision_id, instance_id, concept, qradar_field)` |
| `revision_telemetry` | `revision_id` FK, `instance_id`, `domain_id`, `log_source_type_id`, `event_category_id` NULL, `state`, `retention_days` NULL, `observed_from` NULL, `observed_to` NULL, `note` |

`revision_bindings` has a trigger requiring the domain to belong to the named
instance. `revision_field_mappings.field_kind` is `EVENT_FIELD` or
`CUSTOM_PROPERTY`; a `CUSTOM_PROPERTY` row must reference an existing
`custom_properties.name` for the same `instance_id`, checked by the service
inside the same transaction. `revision_telemetry.state` is `AVAILABLE`,
`PARTIAL`, `UNAVAILABLE` or `UNKNOWN`; `PARTIAL` and `UNAVAILABLE` require a
non-empty note. Every telemetry row must reference an existing
`(revision_id, domain_id)` binding and a log source whose `instance_id` matches
that binding; the service validates both inside the transaction. A telemetry
`retention_days` is the observed value for that scope and takes precedence over
the domain default. A unique expression index on
`(revision_id, instance_id, domain_id, log_source_type_id, COALESCE(event_category_id, ''))`
prevents duplicate observations.

`concept` is a CyberJab concept, never a QRadar field name. The controlled list
for M2 is: `source_ip`, `destination_ip`, `destination_port`, `url`,
`file_name`, `file_hash_sha256`, `process_name`, `command_line`,
`parent_process`, `user_name`, `event_id`, `qid`, `event_category`,
`log_source_type`. Extending the list is a spec change.

#### `field_mappings` and QRadar names

MANTIS already ships example QRadar mappings in
`backend/native_query_converter.py`: `process_name -> "Image"`,
`command_line -> "CommandLine"`, `parent_process -> "ParentImage"`,
`user -> "UserName"`, `event_id -> "EventID"`. Those are example values, not
verified QRadar custom-property names; they look like Windows event fields and
must not be treated as evidence about a customer's deployment. In M2 every
mapping starts `UNVERIFIED`, and only an `INVENTORY_VERIFY` actor other than
the author can mark it `VERIFIED` or `REJECTED`, with a note.

The only QRadar concepts M2 names are documented concepts: log source type, DSM,
event category, Custom Event Property, event field, QID, domain and retention.
M2 does not name API endpoints, JSON response fields, AQL fields or console
paths, because none were verified for this spec. Those belong to the analyst's
console and to a future live-integration review.

#### `pirs`

| Column | Type | Constraints |
| --- | --- | --- |
| `id` | TEXT | PK, UUID |
| `customer_id` | TEXT | NOT NULL, M1 UUID |
| `active_revision_id` | TEXT | NULL, FK `pir_revisions(id)` |
| `retired_at` | TEXT | NULL |
| `retired_by` | TEXT | NULL |
| `created_at` | TEXT | NOT NULL |
| `created_by` | TEXT | NOT NULL |

#### `pir_revisions`

| Column | Type | Constraints |
| --- | --- | --- |
| `id` | TEXT | PK, UUID |
| `pir_id` | TEXT | NOT NULL, FK `pirs(id)` |
| `revision` | INTEGER | NOT NULL, ≥1 |
| `decision` | TEXT | NOT NULL, 1–500 chars |
| `question` | TEXT | NOT NULL, 1–2000 chars |
| `owner_user_id` | TEXT | NOT NULL, active workforce UUID |
| `priority` | TEXT | `P1`, `P2` or `P3`; `P1` is highest |
| `valid_from` | TEXT | NOT NULL, date |
| `valid_until` | TEXT | NOT NULL, date, `>= valid_from` |
| `review_interval_days` | INTEGER | NOT NULL, 1–365 |
| `rationale` | TEXT | NOT NULL, 1–2000 chars |
| `approval_state` | TEXT | `DRAFT` or `APPROVED` |
| `created_at` | TEXT | NOT NULL |
| `created_by` | TEXT | NOT NULL |
| `approved_at`, `approved_by` | TEXT | NULL |
| `approval_note` | TEXT | NULL, ≤2000 chars |

Unique `(pir_id, revision)`. An `APPROVED` revision requires an approver
different from the author. Revision content is immutable; the approval fields
move once from empty to set at activation, and cannot be changed afterward.

The activate endpoint is the only approval transition: in one transaction it
sets `approval_state=APPROVED`, `approved_at`, `approved_by` and
`approval_note`, then swaps `pirs.active_revision_id`. There is no separate
approve endpoint and no `REJECTED` revision state; an unwanted draft is simply
never activated.

The owner defaults to the creating actor. A non-admin may not name another
owner, because M1 exposes no cross-user grant check to a non-admin and M2 must
not read `registry.db` directly. An admin may name another active workforce
user after confirming that user's grant through M1 administration metadata.
An unknown or inactive owner is `422 Active workforce target required` before
any grant check; an active user without a verifiable grant returns
`403 OWNER_GRANT_UNVERIFIABLE`. The same rule applies when the owner is changed
in a later revision.

Derived PIR status, never stored:

- `DRAFT` — no active revision;
- `SCHEDULED` — active revision exists, not retired and `today < valid_from`;
- `ACTIVE` — active revision exists, not retired and
  `valid_from <= today <= valid_until`;
- `EXPIRED` — active revision exists, not retired and `today > valid_until`;
- `RETIRED` — `retired_at` is set.

`next_review_at` is derived as `approved_at + review_interval_days`, and
`review_overdue` is true when `today > next_review_at` for an active or scheduled
PIR. Overdue review does not expire a PIR and starts no job; it is a read-time
flag.

Expiry is computed on read. No scheduler, cron job or background task is added.
An expired or scheduled PIR stays readable and auditable; it cannot receive a
`pir_alignment` other than `UNKNOWN` until it is active.

#### `relevance_assessments`

| Column | Type | Constraints |
| --- | --- | --- |
| `id` | TEXT | PK, UUID |
| `customer_id` | TEXT | NOT NULL |
| `pir_revision_id` | TEXT | NOT NULL, FK `pir_revisions(id)` |
| `evidence_record_id` | TEXT | NULL, M3 UUID |
| `claim_id` | TEXT | NULL, M3 UUID |
| `applicability` | TEXT | `MATCHED`, `PARTIALLY_MATCHED`, `NOT_MATCHED`, `UNKNOWN` |
| `pir_alignment` | TEXT | `ALIGNED`, `PARTIAL`, `NOT_ALIGNED`, `UNKNOWN` |
| `telemetry_feasibility` | TEXT | `AVAILABLE`, `PARTIAL`, `UNAVAILABLE`, `UNKNOWN` |
| `rationale` | TEXT | NOT NULL, 1–2000 chars |
| `inventory_revision_id` | TEXT | NULL, FK `inventory_revisions(id)` |
| `telemetry_instance_id` | TEXT | NULL; scope of the telemetry judgment |
| `telemetry_domain_id` | TEXT | NULL, set with `telemetry_instance_id` |
| `telemetry_log_source_type_id` | TEXT | NULL, set with `telemetry_instance_id` |
| `telemetry_event_category_id` | TEXT | NULL, optional category within the log source |
| `reason_code` | TEXT | NULL; machine-readable downgrade reason |
| `supersedes_id` | TEXT | NULL, FK `relevance_assessments(id)` |
| `created_at`, `created_by` | TEXT | NOT NULL |

Exactly one of `evidence_record_id` and `claim_id` is non-null. Rows are
append-only; a correction inserts a new assessment and references it through an
optional `supersedes_id` column (same table, nullable). No Admiralty ratings,
impact scores or hypothesis rows are stored in M2. Hypothesis linkage is a
contract, not a table: M5 stores the immutable `pir_revision_id` it used, and M2
guarantees that a revision id never changes meaning.

`inventory_revision_id` is the verified inventory revision the assessment used;
`NULL` means no verified inventory existed at that time. The telemetry scope
names the instance, domain and log source (and optionally the event category)
the telemetry judgment is about; the three required scope columns are set
together or all left null.

#### `context_permissions`

`user_id TEXT`, `capability TEXT`, `enabled INTEGER CHECK(enabled IN (0,1))`,
PK `(user_id, capability)`, `capability` in the four values above.

#### `context_audit`

`sequence INTEGER PK AUTOINCREMENT`, `id TEXT UNIQUE`, `actor_id`, `action`,
`customer_id` NULL, `entity_type`, `entity_id` NULL, `revision` NULL,
`decision` (`allow`/`deny`), `reason_code` NULL, `request_id`, `timestamp`.
Append-only triggers block `UPDATE` and `DELETE`. No names, questions,
descriptions, notes or field values are written.

### Relationship summary

```
Customer (registry.db)
  └─ inventory_revision (context.db) ─┬─ revision_binding → instance → domain
                                      ├─ revision_log_source → instance
                                      ├─ revision_category → event_category
                                      ├─ revision_field_mapping → concept
                                      └─ revision_telemetry → binding
  └─ PIR ── pir_revision ── relevance_assessment ─→ evidence/claim (M3 UUIDs)
Instance ── domain / log_source_type / event_category / custom_property
```

## Relevance rules

These rules are normative and each has a test.

1. No verified inventory (`MISSING`): `applicability` and
   `telemetry_feasibility` are forced to `UNKNOWN` with
   `reason_code=INVENTORY_MISSING`, regardless of the submitted values.
   `NOT_MATCHED` is never returned in this state.
2. Stale verified inventory (`STALE`): both dimensions are forced to `UNKNOWN`
   with `reason_code=INVENTORY_STALE`.
3. Telemetry is judged against the assessment's recorded inventory revision
   (rule 7) and, when present, its `telemetry_scope`. With no scope, telemetry
   is accepted only as `UNKNOWN`; any other submitted value is downgraded to
   `UNKNOWN` with `reason_code=TELEMETRY_UNOBSERVED`. With a scope, the service
   looks for an observation for that instance, domain and log source in the
   recorded revision: no observation downgrades to `UNKNOWN` with
   `TELEMETRY_UNOBSERVED`; a submitted `UNAVAILABLE` is kept only when the
   observation is `UNAVAILABLE` with a non-empty note, otherwise it is
   downgraded to `UNKNOWN` with `TELEMETRY_UNVERIFIED`; other submitted values
   are kept. If several observations match the instance, domain and log source,
   `UNAVAILABLE` is kept only when all of them are `UNAVAILABLE` with a
   non-empty note. `event_category_id` is validated and echoed but does not
   narrow this lookup.
4. A PIR that is `DRAFT`, `SCHEDULED`, `EXPIRED` or `RETIRED` forces
   `pir_alignment=UNKNOWN` with `reason_code=PIR_NOT_ACTIVE`. `applicability` and
   telemetry may still be assessed.
5. `NOT_MATCHED` and `PARTIALLY_MATCHED` require a current verified inventory
   and a non-empty rationale at write time. A historical row whose recorded
   revision later becomes `SUPERSEDED` keeps the values it recorded; it is not
   re-judged against the newer inventory, and it still carries
   `INVENTORY_STALE` when the recorded revision passes the maximum age.
6. Absence of events is never recorded as absence of a threat. M2 stores no
   event counts; the rule exists so M4–M6 cannot treat a quiet window as
   `NOT_MATCHED`.
7. Every assessment records the `inventory_revision_id` used. If that revision
   is later superseded, the historical row keeps its reference and the API
   returns `inventory_revision_state=SUPERSEDED`.

When more than one rule applies, the response returns every applicable code in
a derived `reason_codes` list ordered `INVENTORY_MISSING`, `INVENTORY_STALE`,
`TELEMETRY_UNOBSERVED`, `TELEMETRY_UNVERIFIED`, `PIR_NOT_ACTIVE`, and
`reason_code` equals the first entry. Inventory state outranks telemetry, and
telemetry outranks PIR state: inventory decides applicability and telemetry,
telemetry decides feasibility, PIR state decides alignment only; an inactive PIR
therefore never hides a missing or stale inventory or an unobserved telemetry
scope.

Read responses return both the recorded values and the effective values
computed now, so a later staleness cannot silently rewrite history. They also
return a derived `overall` value:

- `NOT_MATCHED` only when `applicability=NOT_MATCHED`;
- `MATCHED` only when all three dimensions are positive;
- `PARTIALLY_MATCHED` when some dimensions are positive and none is `UNKNOWN`;
- `UNKNOWN` when any dimension is `UNKNOWN`.

`overall` is never derived from event volume or silence.

## HTTP contract

Base prefix `/api/mssp`, same as M1. All responses set `Cache-Control: no-store`
and `X-Request-ID`; a bounded client `X-Request-ID` is preserved, otherwise the
server generates one. Errors use FastAPI's `{"detail": "<string>"}` shape, as in
M1.

| Status | Meaning |
| --- | --- |
| `401` | Missing or invalid workforce session |
| `403` | Not a Team Server (checked before the session), administrator role required, capability required, or separation of duties |
| `404` | Missing, foreign or inaccessible customer content, on `/api/mssp/customers/{customer_id}/…` only |
| `409` | State or revision conflict |
| `422` | Validation, including an unknown or inactive workforce target |
| `503` | Storage, schema or audit unavailability |

A malformed customer UUID returns the same `404` body as a foreign or missing
one. An unknown or inactive workforce `user_id` — grant target, capability
target or PIR owner — is `422` (`Active workforce target required`), never
`404`: only customer content uses the uniform `404`. Clients and tests assert
the status code, not the detail text. A successful private read is not returned
if its audit event cannot be committed.

### Endpoints

| Method and path | Permission | Purpose |
| --- | --- | --- |
| `GET /qradar/instances` | Active workforce session | Instance registry with domains, log sources, categories, properties |
| `POST /qradar/instances` | Admin | Create an instance entry |
| `PUT /qradar/instances/{instance_id}` | Admin | Rename, relabel or retire an instance |
| `POST /qradar/instances/{instance_id}/domains` | Admin | Add a domain |
| `PUT /qradar/instances/{instance_id}/domains/{domain_id}` | Admin | Update or retire a domain |
| `POST /qradar/instances/{instance_id}/log-sources` | Admin | Add a log source type and DSM label |
| `PUT /qradar/instances/{instance_id}/log-sources/{log_source_type_id}` | Admin | Update or retire a log source type |
| `POST /qradar/instances/{instance_id}/event-categories` | Admin | Add an event category |
| `PUT /qradar/instances/{instance_id}/event-categories/{event_category_id}` | Admin | Update or retire an event category |
| `POST /qradar/instances/{instance_id}/custom-properties` | Admin | Add a custom property name |
| `PUT /qradar/instances/{instance_id}/custom-properties/{custom_property_id}` | Admin | Update or retire a custom property |
| `GET /customers/{customer_id}/inventory` | Grant | Current state, verified revision, counts |
| `POST /customers/{customer_id}/inventory/revisions` | Grant + `INVENTORY_MANAGE` | Create a `DRAFT` revision |
| `GET /customers/{customer_id}/inventory/revisions?limit=&offset=` | Grant | Revision summaries, newest first |
| `GET /customers/{customer_id}/inventory/revisions/{revision_id}` | Grant | Full immutable snapshot |
| `POST /customers/{customer_id}/inventory/revisions/{revision_id}/verify` | Grant + `INVENTORY_VERIFY`, actor ≠ author | Verify or reject a draft |
| `GET /customers/{customer_id}/pirs?status=&limit=&offset=` | Grant | PIR list with derived status |
| `POST /customers/{customer_id}/pirs` | Grant + `PIR_MANAGE` | Create PIR and draft revision 1 |
| `GET /customers/{customer_id}/pirs/{pir_id}` | Grant | PIR, active revision, derived status |
| `POST /customers/{customer_id}/pirs/{pir_id}/revisions` | Grant + `PIR_MANAGE` | Create the next draft revision |
| `POST /customers/{customer_id}/pirs/{pir_id}/revisions/{revision_id}/activate` | Grant + `PIR_APPROVE`, actor ≠ author | Atomically swap the active revision |
| `POST /customers/{customer_id}/pirs/{pir_id}/retire` | Grant + `PIR_APPROVE` | Retire; history retained |
| `GET /customers/{customer_id}/pirs/{pir_id}/revisions?limit=&offset=` | Grant | Revision history |
| `POST /customers/{customer_id}/pirs/{pir_id}/relevance` | Grant + `PIR_MANAGE` | Record an assessment |
| `GET /customers/{customer_id}/pirs/{pir_id}/relevance?limit=&offset=` | Grant | Assessment history |
| `PUT /admin/context-permissions/{user_id}/{capability}` | Admin | Enable or disable one capability |
| `GET /admin/context-permissions` | Admin | Capability matrix, no content |
| `GET /admin/context-audit?customer_id=&limit=&offset=` | Admin | Identifier-only audit |

Pagination: `limit` 1–100 default 50, `offset` ≥ 0. Customer filtering happens
before counts and pagination, as in M1.

The QRadar instance registry is internal configuration, not customer content.
Writes are admin-only because the security model classifies instance and egress
configuration as restricted; reads need only an active workforce session so an
analyst can build an inventory. Dictionary writes are audited and never accept
credentials. `PUT` bodies accept only the display fields shown in the tables;
`status=RETIRED` hides an entry from new revisions without deleting history.

Capability provisioning body:

```json
{"enabled": true}
```

Unknown keys are rejected. The response is
`{"user_id": "…", "capability": "INVENTORY_MANAGE", "enabled": true}`.

### Request and response shapes

`POST /customers/{customer_id}/inventory/revisions`:

```json
{
  "source_note": "manual console walkthrough, synthetic fixture",
  "bindings": [{"instance_id": "…", "domain_id": "…"}],
  "log_sources": [{"log_source_type_id": "…"}],
  "event_categories": [{"event_category_id": "…"}],
  "field_mappings": [
    {"instance_id": "…", "concept": "process_name", "qradar_field": "Image",
     "field_kind": "CUSTOM_PROPERTY"}
  ],
  "telemetry": [
    {"instance_id": "…", "domain_id": "…", "log_source_type_id": "…",
     "event_category_id": null, "state": "PARTIAL", "retention_days": 30,
     "observed_from": "2026-09-01", "observed_to": "2026-11-20",
     "note": "process creation only; no command line on this DSM"}
  ]
}
```

The draft body never sets mapping verification. Unknown keys are rejected
(`422`). Every referenced instance, domain, log source, category and custom
property must exist and be `ACTIVE`; otherwise `422` and no row is written.

`POST …/verify`:

```json
{"decision": "VERIFIED", "note": "checked against console export",
 "verified_mappings": [{"instance_id": "…", "concept": "process_name", "qradar_field": "Image"}],
 "rejected_mappings": [{"instance_id": "…", "concept": "user_name", "qradar_field": "UserName",
                        "note": "field absent on this DSM"}]}
```

`decision` is `VERIFIED` or `REJECTED`. On `VERIFIED`, unlisted mappings stay
`UNVERIFIED`; the response reports counts so the UI cannot imply full coverage.
If `content_hash` no longer matches, `409` and no state change.

`POST /pirs` and `POST /pirs/{id}/revisions`:

```json
{
  "decision": "Decide whether to fund EDR coverage for the finance segment",
  "question": "Which finance-segment hosts lack process-lineage telemetry?",
  "owner_user_id": "…",
  "priority": "P1",
  "valid_from": "2026-12-01",
  "valid_until": "2027-03-01",
  "review_interval_days": 30,
  "rationale": "Budget decision due in Q1"
}
```

`owner_user_id` is optional and defaults to the requesting actor; another owner
is allowed only under the rule above.

Creation returns `201` with the PIR, the draft revision and derived `status`.
Activation returns the swapped pointers and both revision IDs. Self-approval
returns `403`. Activating an expired revision, a revision that does not belong to
the PIR, or the already-active revision returns `409`. Every refusal writes a
deny audit event.

`POST …/relevance`:

```json
{"claim_id": "…", "pir_revision_id": "…",
 "telemetry_scope": {"instance_id": "…", "domain_id": "…",
                     "log_source_type_id": "…", "event_category_id": "…"},
 "applicability": "MATCHED", "pir_alignment": "ALIGNED",
 "telemetry_feasibility": "AVAILABLE", "rationale": "claim matches P1 scope"}
```

`pir_revision_id` is optional and defaults to the active revision; naming a
non-active or expired revision forces `pir_alignment=UNKNOWN` with
`reason_code=PIR_NOT_ACTIVE`. `telemetry_scope` is optional; `event_category_id`
inside it is optional. The scope is validated against the recorded inventory
revision and stored with the assessment.

The response includes `recorded`, `effective` and `overall` objects, plus
`reason_code`, `reason_codes`, `inventory_revision_id`, `telemetry_scope` and
`inventory_revision_state`. If the service forced a value, the recorded value is
echoed for audit but the effective value is the forced one.

The effective values and `inventory_revision_state` are derived from the
assessment's own `inventory_revision_id`, not from the current inventory:
`NULL` stays `MISSING` permanently; a recorded revision keeps its own telemetry
and age; it becomes `SUPERSEDED` once it is no longer the newest verified
revision; and a recorded revision older than the maximum age also carries
`INVENTORY_STALE`. `inventory_revision_state` is one of `MISSING`, `VERIFIED`,
`STALE` or `SUPERSEDED`.

### Inventory response

```json
{
  "customer_id": "…",
  "state": "VERIFIED",
  "verified_revision_id": "…",
  "verified_age_days": 4,
  "max_age_days": 90,
  "counts": {"bindings": 2, "log_sources": 7, "field_mappings": 5,
             "verified_field_mappings": 3},
  "revisions": [{"id": "…", "revision": 2, "status": "VERIFIED",
                 "created_at": "…", "verified_at": "…"}]
}
```

No QRadar credentials or raw console exports are returned. `max_age_days` is
server policy, not client input.

## Migrations

1. A new store starts at `user_version=1` in one `BEGIN IMMEDIATE` transaction,
   including all tables, indexes, triggers and the audit seed.
2. `user_version=0` initializes; `user_version=1` opens; any other value raises
   `RuntimeError`, which the route maps to `503`. There is no downgrade and no
   silent reset.
3. Additive changes inside version 1 are limited to idempotent `CREATE TABLE`,
   `CREATE INDEX` and `CREATE TRIGGER` statements using `IF NOT EXISTS`, and
   `ALTER TABLE … ADD COLUMN` with a constant default. They run on every open
   before serving, in one transaction; a fresh store (`user_version=0`) creates
   the full schema. When an open actually adds an object or column, exactly one
   `schema.ensure` audit event is written; an open with no changes writes none.
   Destructive or rewriting migrations require a new version and an
   owner-approved plan.
4. The store is independent of `registry.db`; no migration touches M1 tables.
   Rolling back M2 means stopping the service and restoring the previous
   `context.db`; M1 remains intact.
5. Operators back up `backend/customer_private/` as a unit with the workforce
   database, as already required by M1. M2 adds no new backup format.
6. On POSIX the directory is `0700`; the database, WAL and SHM files are `0600`.
   Windows keeps the private placement and does not fail on permission bits.

## Synthetic fixtures

Fixtures are deterministic and contain no real customer, staff or QRadar data:

- users: `admin`, `analyst_a`, `analyst_b`, `verifier`, `unassigned`;
- customers: `Synthetic A` and `Synthetic B` with fixed UUIDs;
- instances: `Synthetic Console 1` (two domains) and `Synthetic Console 2`
  (one domain, retired log source);
- telemetry: one `AVAILABLE`, one `PARTIAL` with a note, one absent entry;
- mappings: one verified, one unverified, one rejected;
- PIRs: one active, one draft, one expired, one retired.

Fixture generation is code plus JSON in the test module; no checked-in database
binary is required. A test may create the same fixture twice and must get the
same IDs and hashes.

## Test scenarios

1. Fresh store initializes at version 1; reopening preserves rows; an unknown
   version fails closed with `503`.
2. `analyst_a` cannot list or read customer B inventory, PIRs or relevance
   (`404`), and counts do not reveal B.
3. A granted analyst without `INVENTORY_MANAGE` gets `403`; no row and a deny
   audit event are written.
4. Draft creation is atomic: a bad binding writes no revision and no children.
5. Author cannot verify their own revision (`403`); a different verifier can.
6. A verified revision's children reject direct SQL `UPDATE`, `INSERT` and
   `DELETE`; a hash mismatch returns `409`.
7. Field mappings start `UNVERIFIED`; only the verifier marks `VERIFIED` or
   `REJECTED`; `CUSTOM_PROPERTY` must exist in the instance dictionary.
8. No verified inventory → relevance is `UNKNOWN` with `INVENTORY_MISSING`,
   even when the client submits `NOT_MATCHED`; `overall` is also `UNKNOWN`.
9. Verified inventory older than `max_age_days` → `UNKNOWN` with
   `INVENTORY_STALE`.
10. With a telemetry scope, a missing observation downgrades telemetry to
    `UNKNOWN`; an explicit `UNAVAILABLE` observation with a note is preserved;
    without a scope, telemetry is `UNKNOWN`.
11. `NOT_MATCHED` without a non-empty rationale is rejected (`422`); with no
    current verified inventory it is downgraded to `UNKNOWN`, never rejected.
12. PIR creation makes a `DRAFT` revision; activation by a second user swaps the
    pointer; the old revision remains readable.
13. Editing an active PIR creates a draft without changing the active revision.
14. Expired PIR is readable, cannot be activated, and forces
    `pir_alignment=UNKNOWN`; a future-dated PIR is `SCHEDULED` and also forces
    `UNKNOWN`.
15. Retired PIR is readable and cannot be edited.
16. PIR owner without a current grant is rejected; a non-admin cannot name
    another owner; revocation takes effect on the next request.
17. A PIR whose review date has passed reports `review_overdue=true` without a
    status change or a background job.
18. Audit is append-only, contains no names/questions/notes, records allow and
    deny, and carries the request ID.
19. Pagination filters by customer before count and offset.
20. A restart in a new process with the same files returns the same profile,
    revision, PIR and audit sequence.
21. Tests install a socket guard; no provider, QRadar or AI call is attempted.
22. Schema contains no credential columns; a scan for `token`, `password`,
    `secret` and `api_key` in the schema finds none.
23. A simulated audit-write failure prevents returning private content.
24. QRadar dictionary writes by an analyst return `403`; admin writes are
    audited; a retired dictionary entry cannot be referenced by a new revision.
25. A telemetry row whose domain is not bound in the same revision, or whose log
    source belongs to another instance, is rejected `422` with no partial write.

## Owner decisions and gaps

1. Closed. M1 is merged into `main` at `9feee59`; this revision re-checks the
   authorization composition, error semantics and store placement against that
   commit and against `44f3ee1`. No further re-check is required before M2
   implementation starts; later M1 changes need a new review.
2. MANTIS has no `lead` role. The product-spec lead aggregate view is not
   implementable in M2 without a new role or explicit capability; M2 defers it.
3. QRadar field names are analyst-asserted only. The MANTIS defaults (`Image`,
   `CommandLine`, `ParentImage`, `UserName`, `EventID`) are not verified for any
   instance. A read-only console export or a documented field list from the
   owner is required before any mapping can be marked `VERIFIED`.
4. `INVENTORY_MAX_AGE_DAYS = 90` is adopted by Chief CTI as the default until
   the owner decides; the owner may accept it or set a customer-specific
   policy, which M2 does not model per customer.
5. Separation of duties is actor-level and needs two distinct active workforce
   accounts, not a two-person control: one administrator can create the second
   account and verify with it, as M1 documents. Operational sign-off for that
   inherited limit is still required.
6. M1 has no customer edit, archive, search or deletion contract. M2 therefore
   has no inventory/PIR deletion or export contract, and retention is "keep with
   the installation" until the owner sets a policy.
7. The M2 store is a separate database, not an extension of `registry.db`.
   Reusing one store would require changing M1's version gate, which this slice
   must not do. The trade-off is two databases to back up together.
8. No QRadar API, AQL execution or live validation is in scope. "Verified"
   means a human confirmed the assertion, not that QRadar answered.
9. QRadar dictionary writes are admin-only. Giving analysts dictionary write
   access would need a new shared-config capability and a separate review; M2
   keeps the restricted-config boundary from the security model.
10. PIR validity uses UTC calendar dates, adopted by Chief CTI as the default
    until the owner decides. A per-customer timezone is not modeled; the owner
    may confirm this is acceptable or add a policy later.

## Non-goals

No live QRadar integration, no automatic inventory discovery, no offense or flow
data, no model calls, no hypothesis generation, no Admiralty rating, no external
export, no scheduler, no customer portal and no change to upstream MANTIS
features.

## Acceptance

A1. `docs/cyberjab/spec-m2-customer-context-pir.md` is merged into `main` at
`44f3ee1`; this alignment revision lands from that commit on
`docs/m2-spec-align` and changes no file outside `docs/cyberjab/`.

A2. For a customer with no verified inventory, every relevance response has
`effective.applicability=UNKNOWN`, `overall=UNKNOWN` and `INVENTORY_MISSING` as
the first entry of `reason_codes` (and therefore as `reason_code`);
`PIR_NOT_ACTIVE` may follow when the PIR is not active. A test submits
`NOT_MATCHED` and asserts the downgrade and the code order.

A3. With a verified inventory older than the configured maximum age, the
response has `reason_code=INVENTORY_STALE`.

A4. A second user with `INVENTORY_VERIFY` can verify a draft; the author
receives `403` when attempting self-verification; direct SQL mutation of a
verified snapshot fails.

A5. A PIR has immutable revision content, one active pointer, a derived status,
a derived review-overdue flag and no background job; expiry and scheduling are
asserted by injecting a clock.

A6. Every `/api/mssp/customers/{customer_id}/…` endpoint returns `404` for a
foreign customer UUID and for a missing or malformed one, with the same body and
headers; identifier-only admin endpoints are outside this rule.

A7. `backend/customer_private/context.db` opens at `user_version=1`; an unknown
version yields `503` with no write.

A8. Audit rows contain `customer_id`, `entity_type`, `entity_id`, `revision`,
`action`, `decision`, `reason_code`, `request_id`, `actor_id` and `timestamp`
only, where `reason_code` is a fixed machine code and never free text; no names,
PIR questions, rationales, notes, field values or secrets appear. A test greps
for fixture names, PIR questions and notes and finds none.

A9. The HTTP test runs with an injected audit failure and asserts private
content is not returned.

A10. A fresh process reopening the same directory sees the same verified
revision, active PIR and audit sequence.
