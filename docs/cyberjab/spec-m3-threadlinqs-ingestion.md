# M3 — Threadlinqs ingestion

Status: specification draft for review. No implementation, live import or
provider spend is included in this branch.

## Scope

M3 adds authorized ingestion of Threadlinqs Intelligence material into CyberJab's
**shared** evidence model:

- a stdlib-only MCP adapter with an injectable transport;
- a documented mapping from provider tools and objects to evidence records and
  claims;
- provenance, content versioning and idempotent deduplication;
- client-side quotas, provider error handling and spend refusal;
- a fixture-only test mode that cannot open a socket;
- structural isolation of untrusted feed text from prompts and agents.

M3 does not add customer scoping, Admiralty ratings, hypotheses, detection
deployment, report export or scheduled imports. Those are M4–M6. M3 adds one
narrow relevance slice (CTI-31): an assessment that links an imported
evidence_record to a customer's PIR using the M2 relevance contract and the
customer's recorded inventory revision. It stores no event counts and does not
judge source credibility.

## Verified provider contract

Checked on 2026-11-26 without an authenticated call. Sources:

| Source | What it establishes |
| --- | --- |
| `https://intel.threadlinqs.com/mcp/catalog.json` | Server `threadlinqs-intelligence` 9.0.0, protocol versions, 25 tools, input schemas, access facts |
| `https://intel.threadlinqs.com/mcp.md` | Human MCP page, auth/tiering, TL Creds, tools, views |
| `https://intel.threadlinqs.com/auth.md` (last reviewed 2026-11-05) | Credential schemes, tiers, limits, HTTP and JSON-RPC errors |
| `https://intel.threadlinqs.com/mcp/skill.md` | Result vocabulary, caveats, cache, routing |
| `https://intel.threadlinqs.com/llms.txt` (generated 2026-11-26T12:00:44Z) | Licensing and citation terms |
| Live probe, this task | `initialize` without a key returned HTTP 200 with an SSE `data:` frame; `tools/list` without a key returned HTTP 401 and `WWW-Authenticate: Bearer realm="threadlinqs-mcp" … scope="mcp"` |

### Transport and authentication

- Endpoint: `POST https://intel.threadlinqs.com/mcp`, JSON-RPC 2.0.
- `initialize` is answered without a credential; gated methods are not. The
  adapter must authenticate before `tools/list` or `tools/call`.
- Authentication accepted by the server: OAuth 2.1 + PKCE, or a Bearer `tl_`
  API key. M3 uses a Bearer key from the environment; it never starts an OAuth
  flow, never opens a browser and never stores the key.
- Full MCP access requires Purple (or Gold). A free account gets two calls per
  day; a self-registered `tla_` agent key reaches MCP only after a human claims
  it.
- The catalog advertises `stateless: true`; M3 sends no `Mcp-Session-Id` and
  tolerates one in a response. It never assumes a pinned session.
- Responses can be `application/json` or SSE (`text/event-stream` with `data:`
  frames). The live probe returned SSE for `initialize`; the adapter must parse
  both.
- The catalog advertises protocol `2026-07-28`; a probe asking for `2026-07-28`
  negotiated `2025-11-25`. The adapter records the server's answer and accepts
  it only if it is in the advertised supported list
  (`2026-07-28`, `2025-11-25`, `2025-06-18`, `2025-03-26`, `2024-11-05`).

### Tools M3 may call

The catalog lists 25 tools. M3 pins these and sends no other tool name:

| Tool | M3 use | Input constraints |
| --- | --- | --- |
| `status` | Contract and freshness check before a run | `include` optional |
| `account` | Plan, TL Creds balance, spend before a live run | none |
| `search_threats` | Find candidate threats by documented filters | keyword mode only, `limit` ≤ 50 |
| `resolve_entity` | Normalize an actor, malware or tool name before a dossier read | one name, optional type |
| `get_threat` | Threat dossier by stable id | at most one id per call; explicit `sections` |
| `search_iocs` | Find indicators by value | `value` required, `limit` ≤ 100, cursor paging |
| `get_ioc` | One exact indicator dossier | exact value, `limit` ≤ 50 |
| `get_detection` | One detection by id | one id |
| `get_actor` | One actor profile | one actor |
| `get_entity` | One malware/tool/campaign | one entity |
| `get_cve` | One CVE | one id |

`export` is deliberately excluded: it returns a short-lived download link and is
priced per kind. M3 imports dossiers, not files. Exports belong to a later,
separately authorized slice.

Unknown arguments are rejected by the provider, not ignored. The adapter
validates its request against a pinned allowlist and never forwards client input
verbatim. It never calls `search_iocs` without a value to list the newest
indicators, and it never uses `search_threats` with no filter as a bulk pull;
every run must name ids, an explicit query or a fixture.

### Documented result vocabulary

- `page {returned, total?, has_more, next_cursor, query?}`;
  `next_cursor` is opaque and only valid for the next call.
- `meta {as_of, freshness[], truncated[], partial[], notes[], spend[]}`;
  `freshness[]` entries carry `source`, `status` (`ok`, `stale`, `offline`,
  `empty`, `unknown`), and optionally `last_computed`/`age_h`.
- A locked threat is a successful read with `locked: true` and
  `unlock.code`, `unlock.reset_at`; it is not a miss.
- An empty result is not an error and is not evidence of absence.
- `actor.basis = "source_label"` is the feed's label, not an assessment;
  `actor.assessment.state` says whether research exists.
- Correlation, similarity and predictions are machine-derived leads; community
  OSINT is unverified; DNS data is stored, not live.
- `status` exposes feed outages and stale engines; a stale source is recorded,
  not silently trusted.

### Limits and errors

| Condition | Signal | M3 behavior |
| --- | --- | --- |
| Missing/invalid credential | HTTP 401, `WWW-Authenticate`; or JSON-RPC `-32001` | `REFUSED_AUTH`, no retry |
| Insufficient tier | HTTP 403; JSON-RPC `-32002` with `required_tier` | `REFUSED_TIER`, no retry |
| Too few TL Creds | `isError: true`, `error.code=credits_required`, `details.cost`, `details.reset_at` when present | `REFUSED_BUDGET`, no retry, record reset |
| Daily spend cap | `error.code=api_cap_reached`, `details.used/cap/reset_at`, `retry_after_s` | `REFUSED_BUDGET`, no retry before reset |
| Free-plan refusal | `free_mcp_tool_excluded` or `free_mcp_limit_reached` | `REFUSED_PLAN`, no retry |
| Invalid arguments | `error.code=invalid_argument` | `FAILED_CONTRACT`, no retry; adapter bug or bad mapping |
| Unknown id | `error.code=not_found` | item `REJECTED`; run `PARTIAL`, no retry |
| Spend confirmation | `error.code=confirmation_required` | `REFUSED_CONFIRMATION`, no retry; never auto-send `confirm=true` |
| Tier / credential | `error.code=tier_required` or `unauthenticated` | `REFUSED_TIER` / `REFUSED_AUTH`, no retry |
| Rate limit | HTTP 429; or `error.code=rate_limited` with `retryable` | retry once after `Retry-After` / `retry_after_s`, then `PARTIAL` when any record was accepted, otherwise `FAILED` |
| Upstream overload | `error.code=upstream_overloaded` | retry once after `retry_after_s`, then `PARTIAL` when any record was accepted, otherwise `FAILED` |
| Transient tool error | `error.retryable=true`, optional `retry_after_s` | retry once after the delay, then `FAILED` |
| Non-retryable tool error | `error.retryable=false` | `FAILED`, no retry |
| 5xx / timeout / connection reset | transport | retry once with bounded backoff, then `FAILED` |
| Oversized body | adapter limit | `FAILED_RESPONSE_TOO_LARGE`, no partial parse |
| Malformed JSON/SSE | adapter validation | `FAILED_CONTRACT`, no retry |

`structuredContent.error` is normally an object with `code`, `message`,
`retryable`, optional `retry_after_s`, `reset_at`, `hint` and `details`. For
free-plan refusals it can be a bare string code with a message and `upgrade_url`.
The adapter normalizes both shapes before mapping; an unrecognized shape is
`FAILED_CONTRACT`, never guessed. A non-boolean `retryable` is not guessed
either: with an unrecognized error code it is `FAILED_CONTRACT` and is not
retried. A documented code keeps its own rule regardless of the flag:
`credits_required` and `api_cap_reached` refuse without retry,
`tier_required` and `unauthenticated` refuse without retry, and `rate_limited`
and `upstream_overloaded` retry once.

Run read responses expose `status`, `error_code`, `retry_after_at` and per-item
`outcome`/`reason_code`. The bounded `error_message` and item `detail` stay in
the store and are not returned, so untrusted provider error text is not returned
to a client.

The provider is authoritative for caps. M3's local limits are a second, lower
ceiling so a bug cannot spend a plan:

- 20 tool calls per run, 200 accepted records, 5 MiB of response bytes;
- 30 s per call, 300 s per run, concurrency 1, no parallel bursts;
- one retry maximum per call and only for the conditions above;
- `credits_required`, `api_cap_reached`, `free_mcp_limit_reached` and
  `free_mcp_tool_excluded` are never retried.

### Licensing and retention

`llms.txt` states: free to read, quote and cite, with attribution to Threadlinqs
Intelligence and a link back to the page; bulk redistribution of the corpus as a
dataset is not permitted. M3 therefore:

- stores identifiers, bounded quoted summaries, rule text needed for evidence,
  a canonical source URL and attribution;
- never mirrors the corpus, never builds a bulk dataset and never re-exports it;
- records `license_class = QUOTE_CITE_ATTRIBUTION` and
  `attribution = "Threadlinqs Intelligence"` plus the source URL when present;
- supports an administrator tombstone that purges text while retaining the
  identifier, hash and audit trail.

The provider does not publish a customer-side retention period in the sources
read. M3 sets no automatic expiry; live import stays disabled until the owner
confirms retention and derivative-work terms.

## Data model

### Store placement

New store: `backend/cyberjab_shared/intel.db`, outside `backend/data` and outside
`customer_private`, because shared intelligence is not customer-private and has a
different retention and deletion contract. The directory is added to
`.gitignore` as `/backend/cyberjab_shared/`. POSIX mode is `0700` for the
directory, `0600` for the database, WAL and SHM files.

Shared does not mean public: every route requires an active workforce session.
Import, tombstone and audit read require an administrator. No customer grant is
consulted; M4 decides relevance per customer.

### Tables

Schema version 1, WAL, foreign keys, 5 s busy timeout, transactional
initialization, unknown version fails closed. Version 1 is the first schema:
pre-release databases are recreated from scratch and there is no migration
path.

#### `providers`

`id TEXT PK` (`threadlinqs`), `name`, `endpoint`, `contract_version` (`9.0.0`),
`protocol_version`, `live_enabled INTEGER DEFAULT 0`, `updated_at`. No secret
column.

#### `import_runs`

`id UUID PK`, `provider_id`, `mode` (`FIXTURE`/`LIVE`), `requested_by`,
`requested_at`, `started_at`, `finished_at`, `status`
(`RUNNING`/`SUCCEEDED`/`PARTIAL`/`REFUSED`/`FAILED`), `selection_json`,
`max_calls`, `max_records`, `calls_made`, `records_seen`, `records_accepted`,
`records_rejected`, `records_unchanged`, `records_locked`, `bytes_received`,
`spend_json`, `freshness_json`, `error_code`, `error_message` (bounded, redacted),
`retry_after_at`, `request_id`.

`selection_json` holds only ids, filters or fixture names. It never holds a key,
header or raw response.

#### `import_items`

`id UUID PK`, `import_run_id` FK, `external_id`, `object_type`, `outcome`
(`CREATED`/`UPDATED`/`UNCHANGED`/`REJECTED`/`LOCKED`/`TOMBSTONED`),
`reason_code`, `detail` (bounded, no raw text). Unique `(import_run_id,
object_type, external_id)`.

#### `evidence_records`

| Column | Meaning |
| --- | --- |
| `id` | UUID PK |
| `provider_id` | `threadlinqs` |
| `tool_name` | MCP tool that produced the record |
| `object_type` | `THREAT`, `IOC`, `DETECTION`, `ACTOR`, `CVE`, `ENTITY` |
| `external_id` | Provider id; for IOCs `type:normalized_value` |
| `version` | Our monotonic version, starting at 1 |
| `is_current` | 1 for the newest version of the object |
| `content_hash` | SHA-256 of the canonical mapped content, excluding retrieval metadata |
| `title` | Bounded text, ≤500 chars |
| `summary` | Bounded quoted text, ≤4000 chars |
| `body` | Optional quoted text for a detection rule, ≤20000 chars; `NULL` otherwise |
| `fields_json` | Bounded provider values, ≤ 20 KB, default `'{}'`; excess values are dropped and the record is flagged `truncated` |
| `source_url` | Documented provider page, https only, or `NULL` |
| `attribution` | `Threadlinqs Intelligence` plus the source URL |
| `published_at`, `provider_updated_at` | Provider timestamps when the documented field exists, else `NULL` |
| `retrieved_at` | Adapter clock |
| `as_of` | `meta.as_of` from the response, else `NULL` |
| `freshness_json` | `meta.freshness` and outage notes |
| `license_class` | `QUOTE_CITE_ATTRIBUTION` |
| `retention_until` | `NULL` until the owner sets a policy |
| `truncated` | 1 when the provider text was cut to a bound |
| `trust_level` | Always `UNTRUSTED_EXTERNAL` |
| `state` | `ACTIVE`, `LOCKED` or `TOMBSTONED` |
| `import_run_id` | FK |
| `supersedes_id` | Previous version UUID, nullable |
| `created_at`, `deleted_at`, `deleted_by` | Audit metadata |

Constraints: unique `(provider_id, object_type, external_id, version)`; partial
unique index on `(provider_id, object_type, external_id)` where `is_current=1`;
`TOMBSTONED` rows have empty `title`, `summary` and `body`. A tombstone applies
to the object identity, not one version: all versions are purged and a
`tombstoned_at` marker blocks reimport of that external id until an administrator
clears it explicitly. This keeps a takedown effective across later runs.

#### `evidence_claims`

`id UUID PK`, `evidence_id` FK, `subject_type`, `subject_value`, `predicate`,
`object_type`, `object_value`, `provider_basis` (nullable; e.g. `source_label`),
`extraction_method` (`ADAPTER_DIRECT` or `ANALYST`), `review_state`
(`PROPOSED`/`ACCEPTED`/`REJECTED`), `created_at`.

Unique `(evidence_id, subject_type, subject_value, predicate, object_type,
object_value)`: uniqueness is scoped to one evidence version. Cross-version
claim deduplication is M4. No reliability or credibility column: Admiralty is
M4.

Claims imported by the adapter default to `PROPOSED`. M3 does not add a review
UI; an analyst acceptance API is M4. This prevents provider claims from silently
becoming trusted knowledge.

#### `provider_usage`

`provider_id`, `window_start`, `window_end`, `calls`, `credits_spent`,
`updated_at`; PK `(provider_id, window_start)`. Populated from `account` before a
live run and from `meta.spend` after each call. The two sources can overlap, so a
reader takes the latest snapshot and never sums them. Advisory only; the provider
enforces the real cap.

#### `shared_audit`

`sequence`, `id`, `actor_id`, `action`, `decision`, `entity_type`, `entity_id`,
`import_run_id`, `request_id`, `timestamp`, `detail_code`. Append-only triggers;
no titles, summaries, rule text or keys. M3 writes only `allow` decisions;
`deny` events are M4.

### Normalization and dedup

Identity:

- threats: the stable `TL-YYYY-NNNN` id, matched case-insensitively and stored uppercase; input case never changes identity;
- actors/entities/campaigns: the provider's canonical name or id as returned by
  `resolve_entity`/`get_actor`/`get_entity`;
- CVEs: uppercase `CVE-YYYY-NNNN`;
- detections: provider rule id;
- IOCs: `type:normalized_value`, where domains are lowercased with a trailing
  dot removed, IPs are canonicalized with `ipaddress`, hashes are lowercase hex,
  and URLs keep their path and query but lowercase the scheme and host. No DNS
  resolution and no defanging are performed on stored values.

Content hash covers mapped semantic fields only, sorted by key, UTF-8, with
retrieval time, `as_of` and run id excluded. `retrieved_at`, `as_of` and
`freshness_json` are refreshed on the current row when the hash is unchanged;
`version`, `content_hash` and claims do not change and no new row is written.

Identity is scoped by `provider_id`: the same `object_type` and `external_id`
under two providers are distinct objects with independent version chains and
current rows. Read paths expose only this installation's provider.

Outcomes:

- same hash → `UNCHANGED`, no new evidence row, no new claims;
- different hash → new version in one transaction, previous `is_current=0`,
  `supersedes_id` set, `UPDATED`;
- duplicate claim key → ignored, not duplicated;
- `title`, `summary` or `body` longer than its bound is truncated, and the record
  is flagged `truncated=true`; `truncated=true` means the content is incomplete
  for any reason, our bound or the provider's own metadata, and the details
  stay in `freshness_json`; truncation is not treated as complete content;
- locked object → `LOCKED` evidence row with no claims; never treated as
  `MISSING` or empty;
- `records_accepted` includes `CREATED`, `UPDATED`, `UNCHANGED` and `LOCKED`;
  `SUCCEEDED` with a `LOCKED` row is a successful read, not an absence of the
  object; a completed run where `accepted=0` and `rejected>0`, with no contract
  or transport error, ends `PARTIAL`;
- tombstoned identity → skipped with outcome `TOMBSTONED`; M3 has no clear or
  restore path, so a later import cannot resurrect it;
- invalid or restricted input → `REJECTED` with a reason code and no evidence:
  a missing or wrong-typed required field, an unsupported object type, a
  non-https or foreign source URL, an unknown licence class, or a value that
  fails normalization. Unknown classification is never imported as if it were
  cleared;
- empty result → run succeeds with zero evidence; not evidence of absence;
- `meta.truncated` or `partial` → run `PARTIAL`, flags recorded; the adapter does
  not claim completeness.

Concurrency: one importer, `BEGIN IMMEDIATE` per object, unique indexes as the
final guard. No queue and no background worker in M3.

## Adapter design

### MANTIS integration points

- The M3 router is additive and is included in `backend/main.py` beside the
  existing `include_router` calls. It reuses `get_current_user` and
  `require_admin_user`; no second authentication path is introduced.
- Roles stay `admin` and `analyst` (`backend/auth_service.py`), which is why
  import is admin-only.
- The new store lives outside `backend/data`; no legacy table or database is
  altered. `.gitignore` gains `/backend/cyberjab_shared/`.
- Tests follow the existing `backend/test_*.py` `unittest` pattern and reject
  external sockets.

New module `backend/threadlinqs_client.py`, standard library only
(`urllib.request`, `json`, `ssl`, `hashlib`, `ipaddress`, `datetime`). No new
dependency and no reuse of the AI provider stack.

```text
ThreadlinqsClient(endpoint, api_key, transport=None, clock=None, sleeper=None)
  initialize() -> ContractInfo
  call_tool(name, arguments) -> ToolResult
```

`transport` is the only network boundary. The default transport:

- accepts only `https`, only the pinned host `intel.threadlinqs.com`, and the
  exact `/mcp` path;
- refuses redirects, proxies from environment variables, and non-JSON/SSE
  content types;
- enforces a 30 s timeout and a 5 MiB body cap before parsing;
- sends `Accept: application/json, text/event-stream` and `Content-Type:
  application/json`;
- adds `Authorization: Bearer <key>` only from the in-memory value;
- never logs headers, bodies, titles or summaries.

The adapter:

- validates the JSON-RPC envelope and the documented `result`/`error` shape;
- parses both JSON and SSE `data:` frames, ignoring comments and other events;
- records the negotiated protocol version and rejects one outside the supported
  list;
- sends no unknown tool arguments;
- maps typed fields only; free text never selects the next tool, never becomes a
  URL and never triggers an extra call;
- redacts the key from every exception and error message.

### Credential source

`THREADLINQS_API_KEY` from the process environment, read at import start. The
key is not written to SQLite, not returned by any API, not sent to a model and
not copied into logs. `.env.example` gets the variable name with an empty value.
An absent key makes a live run return `503` `PROVIDER_CREDENTIAL_MISSING` before
any network call. Whether the key belongs in the existing MANTIS personal vault
instead is an owner decision; env is the M3 default to keep the adapter outside
the user-private vault.

## Entity mapping

The catalog gives tool-level output schemas but not every per-record JSON path.
The table maps **documented concepts** to our canonical model. The exact path for
each concept is pinned by a fixture and a contract test; if a required path is
absent or of the wrong type, the item is rejected with `SCHEMA_MISMATCH` and no
evidence is written. The adapter never guesses a field.

| Provider tool | Documented object | Canonical type | Identity | Evidence content | Claims (all `PROPOSED`) |
| --- | --- | --- | --- | --- | --- |
| `get_threat` sections `overview`,`description` | threat dossier | `THREAT` | `TL-YYYY-NNNN` | title, summary, severity, category, source link | none |
| `get_threat` section `techniques` | ATT&CK techniques of the threat | `THREAT` + claims | same | technique ids and names | `threat uses technique Txxxx` |
| `get_threat` section `iocs` | indicators carried by the threat | `THREAT` + claims | same | indicator rows | `threat associated with indicator <type:value>` |
| `get_threat` section `attribution` | actor label and basis | `THREAT` + claims | same | `actor.basis`, `actor.assessment.state` | `threat associated with actor label <name>` with `provider_basis="source_label"`; never `attributed_to` |
| `get_ioc` | indicator dossier | `IOC` | `type:normalized_value` | first seen, consensus verdict, confidence/rarity/trend as provider values | `indicator associated with threat <id>` |
| `get_detection` | detection rule | `DETECTION` | rule id | rule text, language, ATT&CK mapping, false positives, tuning notes | `detection detects technique Txxxx` |
| `get_actor` | actor profile | `ACTOR` | canonical actor name/id | attribution basis, assessment state, targets, aliases | none in M3; alias rows are evidence fields, not claims |
| `get_entity` | malware/tool/campaign | `ENTITY` | canonical name/id | type, aliases, description | `associated with actor <name>` only when explicitly typed |
| `get_cve` | CVE dossier | `CVE` | `CVE-YYYY-NNNN` | CVSS, EPSS, KEV status, patch state as provider values | `affects product <name>` only when explicitly typed |

Rules:

- The provider's confidence, severity, rarity and trend are stored as provider
  values in evidence fields. They are not converted into Admiralty ratings.
- `actor.basis="source_label"` is preserved verbatim. The adapter must not
  emit an `attributed_to` claim from a feed label, and a test asserts that.
- Detection rules are quoted with attribution and a source link; M3 does not
  deploy, convert or execute them.
- ATT&CK technique ids are validated against the `T` + digits shape before being
  used as a claim object. Unknown ids are rejected, not stored as claims.
- A provider `locked: true` response produces a `LOCKED` record; M3 never buys an
  unlock automatically and never calls `confirm=true`.

## Provenance

Every evidence record carries:

- provider id, tool name, external id, our version and `content_hash`;
- `source_url` is the documented provider field when present; otherwise `NULL`.
  The adapter never builds a URL from feed text or an assumed page pattern. The
  external id and provider name remain available for citation;
- `attribution` is `Threadlinqs Intelligence`, the source URL when present and
  the external id otherwise, plus `license_class=QUOTE_CITE_ATTRIBUTION`;
- `retrieved_at`, provider `as_of`, `freshness_json`, protocol and server
  version in the import run;
- `import_run_id`, `supersedes_id` and the actor who requested the run;
- `trust_level=UNTRUSTED_EXTERNAL`.

The import run stores the selection, limits, per-item outcomes, call count,
bytes, spend and error code. It does not store request headers or raw payloads.
Reproducing a run uses the fixture or the recorded selection, not a saved raw
response.

## Authorized import

| Method and path | Permission | Notes |
| --- | --- | --- |
| `POST /api/mssp/intel/imports` | Admin workforce session | `mode=FIXTURE` or `mode=LIVE` |
| `GET /api/mssp/intel/imports?limit=&offset=` | Admin | Run summaries |
| `GET /api/mssp/intel/imports/{id}` | Admin | Counts, outcomes, error code |
| `GET /api/mssp/intel/evidence?type=&q=&limit=&offset=` | Active workforce session | Shared read; no customer scope |
| `GET /api/mssp/intel/evidence/{id}` | Active workforce session | Full record with provenance |
| `GET /api/mssp/intel/evidence/{id}/versions` | Active workforce session | Version history metadata only; accepts any version id, newest first |
| `DELETE /api/mssp/intel/evidence/{id}` | Admin | Tombstone the object identity and purge all version text |
| `GET /api/mssp/admin/intel-audit?limit=&offset=` | Admin | Identifier-only audit |

The versions read accepts any version id, including a non-current or tombstoned
one, resolves its `(provider_id, object_type, external_id)` identity and returns
every version of that identity, newest first. It returns only `id`, `version`,
`is_current`, `state`, `content_hash`, `retrieved_at`, `as_of`, `truncated`,
`supersedes_id`, `import_run_id` and `created_at`, never `title`, `summary`,
`body` or claims, so a tombstone cannot be bypassed through history. An invalid,
unknown or other-provider id returns the same 404 body as evidence detail.

Request:

```json
{"mode": "FIXTURE", "selection": {"fixture": "threat-minimal"},
 "max_calls": 20, "max_records": 200}
```

`selection` accepts exactly one of:

- `fixture` — a named fixture set (fixture mode only);
- `threat_ids` — 1–16 stable `TL-YYYY-NNNN` ids (leaves room for the status and
  account calls inside the 20-call limit);
- `query` — documented `search_threats` filters plus an explicit maximum of 10
  rows, so the dossiers fit the call budget.

It never accepts a raw URL, a header, a tool name or a provider key. `max_calls`
is 1–20 and `max_records` is 1–200; larger values are `422`, not clamped
silently.

Run status semantics: `REFUSED` means no record was accepted (auth, tier, plan,
budget or disabled live mode). `PARTIAL` means the run stopped on a limit,
overload, refusal, truncation or metadata flag after storing at least one
record, or completed with `accepted=0` and `rejected>0` without a contract
error. `FAILED` means no usable result: an unexpected contract or transport
error, including a schema mismatch, or a limit, overload or deadline hit before
any record was stored. `SUCCEEDED` requires a complete, non-truncated result
set within the limits and at least one accepted record, or an empty selection
result.

There is no API that flips `live_enabled`; it is a deliberate server-side
configuration change, separate from any request. There is also no clear/restore
path for a tombstone in M3: a reversal requires a separately reviewed
administrative procedure, not a normal endpoint.

Live mode adds `"confirm_live": true` and is refused with `409`
`LIVE_IMPORT_DISABLED` unless `providers.live_enabled=1` and
`THREADLINQS_API_KEY` is present. The request never accepts a key, endpoint or
header.

Error mapping to HTTP: `401` session, `403` non-admin, `404` run/evidence,
`409` live disabled or run already running, `422` invalid selection or limits,
`503` credential missing or store unavailable. `Cache-Control: no-store` and
`X-Request-ID` apply to all M3 routes.

A live run calls `account` first and refuses to start when the account is not
Purple/Gold, when the remaining daily cap is below the estimated cost, or when
the selection requires an export. The owner approves live spend per run; M3 has
no scheduled import and no automatic top-up.

## Fixture-only test mode

- `mode=FIXTURE` reads JSON files from `backend/test_data/threadlinqs/`.
  Fixtures are hand-authored to the documented shapes, not captured corpus
  copies, to respect the licence.
- Tests inject `FixtureTransport`; using the default network transport in a test
  is a test failure.
- The test harness installs a socket guard that raises on any outbound
  connection or DNS lookup, for both unit and ASGI HTTP tests.
- No test reads `THREADLINQS_API_KEY`; CI needs no provider credential.
- A fixture import is still admin-authorized and still writes audit and
  provenance, so the same code path is exercised.
- Fixtures include: a minimal threat, a threat with techniques and IOCs, a
  locked threat, an empty result, a truncated result, a schema mismatch, a
  credits error, an api-cap error, a retryable error and a prompt-injection
  string.

## Untrusted content isolation

Feed text is data, never instruction or authorization:

1. Storage marks every record `UNTRUSTED_EXTERNAL`; the API returns `trust` and
   `attribution` alongside content.
2. M3 has no model call, no tool call driven by content and no URL fetch from
   content. Control flow uses only typed, validated fields.
3. Logs contain ids, counts and error codes only. Titles, summaries and rule
   text are never logged.
4. The API returns text as JSON strings; the frontend renders with `textContent`,
   never `innerHTML`. Links are shown as plain text plus a provider URL, never
   auto-opened. No markdown or HTML from the provider is rendered.
5. `source_url` is never built from feed text; it is the documented provider
   field or `NULL`, and the external id is used for citation.
6. Future M5 prompt assembly must wrap evidence in a delimited block labelled
   untrusted, state that instructions inside it are data, forbid tool use in that
   workflow, validate the model's schema and evidence references, and require
   human review. M3 implements none of that; it only guarantees the stored
   contract and the absence of automatic prompt insertion.
7. Detection rule text is stored for human reading. It is never executed,
   converted or deployed by M3.

## Customer relevance for evidence

The shared intel store and the customer context store stay separate; there is no
foreign key across them. The evidence routes below resolve an imported record
through the customer context service before an assessment is written, and the
relevance row lives in `relevance_assessments` exactly as in M2 (append-only,
inventory revision recorded, M2 arithmetic reused). The M2 PIR route is
unchanged: it still accepts `claim_id` or `evidence_record_id` as an opaque
pointer and does not resolve it against the shared store; validating that
pointer there is a separate M2 follow-up.

1. `GET /api/mssp/customers/{customer_id}/evidence/{evidence_id}/relevance`
   requires a workforce session and the customer grant. It returns
   `{"evidence": {...}, "items": [...], "total": n}` where `evidence` carries
   only `id`, `provider_id`, `tool_name`, `object_type`, `external_id`,
   `version`, `title`, `state`, `content_hash`, `as_of`, `retrieved_at`,
   `freshness`, `source_url`, `license_class`, `attribution`, `truncated` and
   `supersedes_id` — never summary, body, fields or claims; `title` and
   `attribution` are provider text and are returned as data only — and
   `items` use the M2 relevance view. A missing or `TOMBSTONED` record returns
   `404 Evidence record not found`; a foreign customer returns the uniform
   customer `404`.
2. `POST /api/mssp/customers/{customer_id}/evidence/{evidence_id}/relevance`
   additionally requires `PIR_MANAGE` and returns `201` with the M2 relevance
   view. The body carries `pir_id` (required, same customer), optional
   `pir_revision_id` (must belong to that PIR), the three relevance dimensions,
   rationale, optional `supersedes_id` and optional `telemetry_scope`.
   `evidence_record_id` and `claim_id` are forbidden body keys (`422`); the
   evidence id comes from the path. Missing or `TOMBSTONED` evidence is `404`,
   another customer's PIR is `404`, and a revision from another PIR is `409`.
   Without a verified inventory both applicability and telemetry feasibility are
   forced to `UNKNOWN` with `INVENTORY_MISSING`.
3. Both reads and writes are audited as `relevance.list` and
   `relevance.create` with the customer id, identifiers only.

## Test scenarios

1. `initialize` parses an SSE response, records the negotiated version and
   accepts `2025-11-25` while rejecting an unsupported version.
2. A gated `tools/list` without a key maps 401 to `REFUSED_AUTH`; the
   `WWW-Authenticate` challenge is recorded without headers or secrets.
3. A minimal threat fixture creates one `THREAT` evidence record and the
   expected claims, with id, version 1, hash, attribution, source URL,
   `retrieved_at`, `as_of`, run id and `UNTRUSTED_EXTERNAL`.
4. Re-importing the same fixture creates zero evidence rows and zero claims; all
   items are `UNCHANGED`.
5. A changed summary creates version 2, flips `is_current`, sets
   `supersedes_id` and does not duplicate claims.
6. A locked threat creates a `LOCKED` record with no claims and is not reported
   as missing or empty.
7. `credits_required` and `api_cap_reached` produce `REFUSED_BUDGET`, no retry,
   and the reset time is recorded.
8. A retryable error is retried exactly once after the delay; a non-retryable
   error is not retried.
9. HTTP 429 honors `Retry-After` once and then stops.
10. `truncated`/`partial` metadata yields `PARTIAL` and records the flags.
11. A missing required typed field yields `SCHEMA_MISMATCH`, no evidence, and a
    rejected item.
12. A body over the byte cap fails without parsing or partial writes.
13. A prompt-injection string is stored only in text fields, never in logs,
    claims, metadata or a follow-up request; a test asserts no extra call.
14. A feed label produces an `associated_with_actor_label` claim and never an
    `attributed_to` claim.
15. IOC normalization is deterministic: case, trailing dot, IP form and hash
    case produce the same identity; two spellings do not duplicate.
16. Two concurrent imports of the same object cannot create duplicate current
    rows.
17. A non-admin import receives 403 with no outbound call; a live import with
    the flag off receives 409 with no outbound call.
18. A missing key returns 503 before any network call; no key appears in the
    response, logs or database.
19. Tombstoning clears title, summary and body, keeps id/hash/audit, and blocks
    re-reading the text.
20. The socket guard proves that every test, including HTTP tests, makes no
    outbound connection.
21. The database has no credential column, and the configured key value never
    appears in any stored row, log line or error response.
22. An import run that reaches its record or call limit stops with a
    machine-readable `reason_code`: `PARTIAL` if it already stored a record,
    otherwise `FAILED`.
23. A tombstoned identity is not recreated by a later import; the text stays
    empty and the audit keeps the identifier.
24. A selection with a URL, a tool name, a key, 17 threat ids or an oversized
    limit is rejected with `422` before any network call.
25. A record with an unknown licence class, a foreign source URL or an
    unsupported object type is rejected with no evidence row.

## Owner decisions and gaps

1. **Licence and retention.** The public terms allow quoting and citation with
   attribution and forbid bulk redistribution. The owner must confirm in writing
   that retaining bounded quoted excerpts in an internal evidence store, and the
   proposed tombstone behavior, are permitted. Until then, live import remains
   disabled in M3.
2. **Plan and credential.** Full MCP access requires Purple or Gold; the free
   allowance of two calls per day is not sufficient for ingestion. The owner
   must provide a key and confirm the daily spend ceiling. The key is not in the
   repository and this spec does not request it.
3. **Exact JSON paths.** The catalog documents tool outputs at the object level,
   not every nested field. The adapter's mapping is pinned by fixtures; a
   provider change is detected as `SCHEMA_MISMATCH`, not guessed. A one-time
   owner-approved capture is needed to pin the first real fixture.
4. **No authenticated live probe.** This task verified the public contract, the
   unauth `initialize`/401 behavior and the tool catalog. It did not spend a
   call, unlock a threat or confirm a Purple response shape. That remains
   unverified until a credentialed run is authorized.
5. **Shared read access.** M3 lets any active workforce user read shared
   evidence, matching the glossary's "cleared for use across internal customer
   assignments". If the owner wants a narrower shared-intel permission, that is
   a new capability and a security review.
6. **No export.** `export`, STIX, Navigator, detection packs and blocklists are
   out of scope. They have separate pricing and redistribution constraints.
7. **No scheduling.** There is no background or scheduled import. Every run is
   an explicit admin action.
8. **One-provider adapter.** The schema is provider-neutral, but only
   Threadlinqs is mapped. A second provider needs its own contract review and
   mapping, not a generic scraper.

## Non-goals

No Admiralty rating, no hypothesis generation, no detection deployment, no
QRadar write, no provider export download, no OAuth browser flow, no scheduled
import, no corpus mirror and no model call.

## Acceptance

A1. `docs/cyberjab/spec-m3-threadlinqs-ingestion.md` is on `spec/m2-m3`, and the
branch contains no change under `backend/` or `frontend/`.

A2. The spec's contract table matches `catalog.json` (server 9.0.0, 25 tools,
documented protocol versions, documented access facts) and cites the public
sources used.

A3. A fixture import creates provenance-complete evidence; a second identical
import creates no duplicate evidence or claims.

A4. Changed provider content creates a new immutable version and leaves exactly
one current row.

A5. A locked object is stored as `LOCKED`, and the run does not treat it as
missing or as evidence of absence.

A6. Budget errors produce a refusal, no retry and a recorded reset; transient
errors produce at most one retry.

A7. Tests run with no `THREADLINQS_API_KEY` and fail if any socket or DNS call is
attempted.

A8. A prompt-injection fixture cannot change the adapter's next action, create a
claim, appear in logs or reach a model prompt in M3.

A9. Every evidence response carries provider id, external id, version, hash,
source URL or `NULL`, attribution, retrieval time, `as_of` and trust level.

A10. Live import is disabled by default and requires admin authorization,
explicit confirmation and a configured key; the key is never stored or returned,
and the live enablement flag is server-side, not client input.

A11. A tombstoned identity cannot be recreated by an import and its text remains
empty after later runs.

A12. A record with an unknown licence class, a foreign source URL or an
unsupported object type is rejected and produces no evidence row.
