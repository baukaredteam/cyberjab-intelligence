"""M15-05b: raw-log retention and tenant-scoped shared-memory reads.

Revision ID: 0051
Revises: 0050
Create Date: 2027-01-02

Two demo/pilot hardenings land in one linear migration after 0050; 0001-0050 are
not edited.

Raw-log retention (`onboarding.uploaded_files`). The upload row is append-only
(`app.forbid_mutation()`), so a retention purge must not delete it: it clears the
`payload` bytes in place and keeps the row, the `digest`, the `storage_ref` and
every audit record that cites them. A new `retention_until` column (180 days from
`created_at`) and a `payload_cleared_at` marker carry the state. The append-only
trigger is replaced by `onboarding.guard_upload_mutation()`, which still refuses
every DELETE and refuses any UPDATE except a payload redaction performed by the
migrator under the transaction-local `app.onboarding_payload_cleanup` waiver. The
owner-only `onboarding.cleanup_expired_payloads()` clears expired payloads and
writes one `onboarding.payload_cleanup_events` row per redaction; the new table is
ENABLE+FORCE RLS with a tenant-scoped read projection so the audit stays visible
to its tenant and to no one else.

Shared memory (`memory.authorized_history`). The 0033 projection trusted the
caller-supplied `p_customer_ids` array. The replacement also intersects the
session scope (`app.current_customer_ids()`), the same double check every newer
definer uses, and hides records past `retention_until`. Shared (customer_id NULL)
records stay readable to any authenticated tenant; private records never cross
the session. `memory/service.py` sets the session scope from the authenticated
identity before the read, so the database, not only the service, enforces it.

The downgrade guard runs before any DDL and requires
`app.allow_m15_05b_drop=true` while a redaction exists. A waived downgrade removes
the already-redacted rows (their payload is gone by definition), restores the
NOT NULL payload and the 0033 projection, and drops every new object.
"""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0051"
down_revision = "0050"
branch_labels = None
depends_on = None

UPLOADS = "onboarding.uploaded_files"
CLEANUP_EVENTS = "onboarding.payload_cleanup_events"
IMMUTABLE_TRIGGER = "trg_onboarding_uploaded_files_immutable"
MUTATION_TRIGGER = "trg_onboarding_uploaded_files_mutation"
EVENTS_TRIGGER = "trg_onboarding_payload_cleanup_events_immutable"

GUARD_FUNCTION = "onboarding.guard_upload_mutation()"
CLEANUP_FUNCTION = "onboarding.cleanup_expired_payloads(timestamptz, integer)"
CLEANUPS_PROJECTION = "onboarding.authorized_upload_cleanups(uuid[])"
HISTORY = "memory.authorized_history(text, uuid[])"

RETENTION_DAYS = 180
RETENTION_INTERVAL = f"interval '{RETENTION_DAYS} days'"
MAX_UPLOAD_BYTES = 1024 * 1024

PAYLOAD_CHECK = "ck_onboarding_uploads_payload"
CLEARED_CHECK = "ck_onboarding_uploads_cleared"

# The 0033 projection, kept verbatim for a waived downgrade.
ORIGINAL_HISTORY_BODY = """
  SELECT r.id, r.customer_id, r.scope_key, r.entity_type::text,
         r.entity_id, r.revision_id, r.content_digest::text,
         r.epistemic_class::text, r.status::text, r.statement,
         r.uncertainty, r.rationale, r.source_refs,
         coalesce(l.links, '[]'::jsonb), r.occurred_at,
         r.retention_until
  FROM memory.records r
  LEFT JOIN LATERAL (
    SELECT jsonb_agg(
             jsonb_build_object(
               'type', rel.link_type,
               'toId', rel.to_record_id,
               'toRevisionId', target.revision_id,
               'toDigest', target.content_digest
             )
             ORDER BY rel.link_type, rel.to_record_id
           ) AS links
    FROM memory.relationships rel
    JOIN memory.records target ON target.id = rel.to_record_id
    WHERE rel.from_record_id = r.id
  ) l ON true
  WHERE r.scope_key = p_scope_key
    AND (r.customer_id IS NULL OR r.customer_id = ANY (p_customer_ids))
  ORDER BY r.occurred_at, r.id
"""

HISTORY_RETURNS = """
RETURNS TABLE (
  id uuid,
  customer_id uuid,
  scope_key text,
  entity_type text,
  entity_id uuid,
  revision_id uuid,
  content_digest text,
  epistemic_class text,
  status text,
  statement text,
  uncertainty text,
  rationale text,
  source_refs jsonb,
  links jsonb,
  occurred_at timestamptz,
  retention_until timestamptz
)
"""


def _retention_columns() -> None:
    # Backfill from created_at (not now()) so an old row keeps its true window;
    # the default then applies to every later insert.
    op.execute(f"ALTER TABLE {UPLOADS} ADD COLUMN retention_until timestamptz")
    op.execute(
        f"UPDATE {UPLOADS} SET retention_until = created_at + {RETENTION_INTERVAL}"
    )
    op.execute(f"ALTER TABLE {UPLOADS} ALTER COLUMN retention_until SET NOT NULL")
    op.execute(
        f"ALTER TABLE {UPLOADS} ALTER COLUMN retention_until "
        f"SET DEFAULT (now() + {RETENTION_INTERVAL})"
    )
    op.execute(f"ALTER TABLE {UPLOADS} ADD COLUMN payload_cleared_at timestamptz")
    op.execute(f"ALTER TABLE {UPLOADS} ALTER COLUMN payload DROP NOT NULL")

    # A cleared payload is NULL and carries a marker; an intact payload has none.
    op.execute(f"ALTER TABLE {UPLOADS} DROP CONSTRAINT {PAYLOAD_CHECK}")
    op.execute(
        f"ALTER TABLE {UPLOADS} ADD CONSTRAINT {PAYLOAD_CHECK} CHECK ("
        "payload IS NULL OR octet_length(payload) = size_bytes)"
    )
    op.execute(
        f"ALTER TABLE {UPLOADS} ADD CONSTRAINT {CLEARED_CHECK} CHECK ("
        "(payload IS NULL) = (payload_cleared_at IS NOT NULL))"
    )


def _guard() -> None:
    op.execute(f"DROP TRIGGER IF EXISTS {IMMUTABLE_TRIGGER} ON {UPLOADS}")
    op.execute(
        f"""
        CREATE FUNCTION {GUARD_FUNCTION}
        RETURNS trigger
        LANGUAGE plpgsql SECURITY INVOKER
        SET search_path = pg_catalog
        AS $$
        BEGIN
          IF TG_OP = 'DELETE' THEN
            RAISE EXCEPTION 'onboarding:upload_delete_forbidden:'
              USING ERRCODE = 'insufficient_privilege';
          END IF;
          IF coalesce(current_setting('app.onboarding_payload_cleanup', true), '')
             <> 'true'
             OR current_user <> 'cyberjab_migrator' THEN
            RAISE EXCEPTION 'onboarding:upload_append_only:'
              USING ERRCODE = 'insufficient_privilege';
          END IF;
          IF NEW.id IS DISTINCT FROM OLD.id
             OR NEW.customer_id IS DISTINCT FROM OLD.customer_id
             OR NEW.thread_id IS DISTINCT FROM OLD.thread_id
             OR NEW.message_id IS DISTINCT FROM OLD.message_id
             OR NEW.filename IS DISTINCT FROM OLD.filename
             OR NEW.content_type IS DISTINCT FROM OLD.content_type
             OR NEW.size_bytes IS DISTINCT FROM OLD.size_bytes
             OR NEW.digest IS DISTINCT FROM OLD.digest
             OR NEW.storage_ref IS DISTINCT FROM OLD.storage_ref
             OR NEW.created_by IS DISTINCT FROM OLD.created_by
             OR NEW.created_at IS DISTINCT FROM OLD.created_at
             OR NEW.retention_until IS DISTINCT FROM OLD.retention_until
             OR NEW.payload IS NOT NULL
             OR NEW.payload_cleared_at IS NULL THEN
            RAISE EXCEPTION 'onboarding:upload_redaction_only:'
              USING ERRCODE = 'insufficient_privilege';
          END IF;
          RETURN NEW;
        END
        $$
        """
    )
    op.execute(
        f"CREATE TRIGGER {MUTATION_TRIGGER} BEFORE UPDATE OR DELETE ON {UPLOADS} "
        f"FOR EACH ROW EXECUTE FUNCTION {GUARD_FUNCTION}"
    )


def _cleanup_events_table() -> None:
    op.create_table(
        "payload_cleanup_events",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column("customer_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("upload_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("digest", sa.String(64), nullable=False),
        sa.Column("size_bytes", sa.Integer, nullable=False),
        sa.Column(
            "cleared_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint(
            "char_length(digest) = 64",
            name="ck_onboarding_cleanup_digest",
        ),
        sa.CheckConstraint(
            f"size_bytes BETWEEN 1 AND {MAX_UPLOAD_BYTES}",
            name="ck_onboarding_cleanup_size",
        ),
        sa.ForeignKeyConstraint(
            ["customer_id", "upload_id"],
            [f"{UPLOADS}.customer_id", f"{UPLOADS}.id"],
            name="fk_onboarding_cleanup_upload",
        ),
        sa.UniqueConstraint("customer_id", "id", name="uq_onboarding_cleanup_customer"),
        schema="onboarding",
    )
    op.execute(
        "CREATE INDEX ix_onboarding_cleanup_customer "
        f"ON {CLEANUP_EVENTS} (customer_id, cleared_at, id)"
    )

    op.execute(f"ALTER TABLE {CLEANUP_EVENTS} ENABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE {CLEANUP_EVENTS} FORCE ROW LEVEL SECURITY")
    op.execute(
        f"CREATE POLICY payload_cleanup_events_migrator ON {CLEANUP_EVENTS} "
        "FOR ALL TO cyberjab_migrator USING (true) WITH CHECK (true)"
    )
    op.execute(
        f"CREATE POLICY payload_cleanup_events_scope ON {CLEANUP_EVENTS} "
        "FOR SELECT TO cyberjab_app USING ("
        "customer_id = ANY (app.current_customer_ids()))"
    )
    op.execute(
        f"CREATE TRIGGER {EVENTS_TRIGGER} BEFORE UPDATE OR DELETE ON {CLEANUP_EVENTS} "
        "FOR EACH ROW EXECUTE FUNCTION app.forbid_mutation()"
    )
    # The runtime role reads the audit but never writes it: the definer inserts.
    op.execute(f"REVOKE ALL ON {CLEANUP_EVENTS} FROM cyberjab_app")
    op.execute(f"GRANT SELECT ON {CLEANUP_EVENTS} TO cyberjab_app")


def _functions() -> None:
    op.execute(
        """
        CREATE FUNCTION onboarding.cleanup_expired_payloads(
          p_before timestamptz, p_limit integer
        )
        RETURNS TABLE (rows_cleared integer)
        LANGUAGE plpgsql VOLATILE SECURITY DEFINER
        SET search_path = pg_catalog
        AS $$
        DECLARE
          v_ids uuid[];
          v_cleared integer := 0;
        BEGIN
          IF p_before IS NULL THEN
            RAISE EXCEPTION 'onboarding:cleanup_before_required:'
              USING ERRCODE = 'check_violation';
          END IF;
          IF p_limit IS NULL THEN
            p_limit := 100;
          END IF;
          IF p_limit < 1 OR p_limit > 1000 THEN
            RAISE EXCEPTION 'onboarding:cleanup_limit_invalid:'
              USING ERRCODE = 'check_violation';
          END IF;
          PERFORM set_config('app.onboarding_payload_cleanup', 'true', true);
          WITH picked AS (
            SELECT f.id
            FROM onboarding.uploaded_files f
            WHERE f.retention_until < p_before
              AND f.payload IS NOT NULL
            ORDER BY f.retention_until, f.id
            LIMIT p_limit
            FOR UPDATE SKIP LOCKED
          )
          SELECT coalesce(array_agg(picked.id), ARRAY[]::uuid[]) INTO v_ids
          FROM picked;
          IF cardinality(v_ids) > 0 THEN
            WITH redacted AS (
              UPDATE onboarding.uploaded_files f
              SET payload = NULL, payload_cleared_at = now()
              WHERE f.id = ANY (v_ids)
              RETURNING f.customer_id, f.id, f.digest, f.size_bytes
            )
            INSERT INTO onboarding.payload_cleanup_events (
              customer_id, upload_id, digest, size_bytes
            )
            SELECT r.customer_id, r.id, r.digest, r.size_bytes FROM redacted r;
            GET DIAGNOSTICS v_cleared = ROW_COUNT;
          END IF;
          RETURN QUERY SELECT v_cleared;
        END
        $$
        """
    )
    op.execute(
        """
        CREATE FUNCTION onboarding.authorized_upload_cleanups(
          p_customer_ids uuid[]
        )
        RETURNS TABLE (
          id uuid,
          customer_id uuid,
          upload_id uuid,
          digest text,
          size_bytes integer,
          cleared_at timestamptz
        )
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = onboarding, pg_catalog
        AS $$
          SELECT e.id, e.customer_id, e.upload_id, e.digest::text,
                 e.size_bytes, e.cleared_at
          FROM onboarding.payload_cleanup_events e
          WHERE e.customer_id = ANY (p_customer_ids)
            AND e.customer_id = ANY (app.current_customer_ids())
        $$
        """
    )
    op.execute(
        f"""
        CREATE OR REPLACE FUNCTION memory.authorized_history(
          p_scope_key text, p_customer_ids uuid[]
        )
        {HISTORY_RETURNS}
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = memory, pg_catalog
        AS $$
          SELECT r.id, r.customer_id, r.scope_key, r.entity_type::text,
                 r.entity_id, r.revision_id, r.content_digest::text,
                 r.epistemic_class::text, r.status::text, r.statement,
                 r.uncertainty, r.rationale, r.source_refs,
                 coalesce(l.links, '[]'::jsonb), r.occurred_at,
                 r.retention_until
          FROM memory.records r
          LEFT JOIN LATERAL (
            SELECT jsonb_agg(
                     jsonb_build_object(
                       'type', rel.link_type,
                       'toId', rel.to_record_id,
                       'toRevisionId', target.revision_id,
                       'toDigest', target.content_digest
                     )
                     ORDER BY rel.link_type, rel.to_record_id
                   ) AS links
            FROM memory.relationships rel
            JOIN memory.records target ON target.id = rel.to_record_id
            WHERE rel.from_record_id = r.id
          ) l ON true
          WHERE r.scope_key = p_scope_key
            AND (r.customer_id IS NULL
                 OR (r.customer_id = ANY (p_customer_ids)
                     AND r.customer_id = ANY (app.current_customer_ids())))
            AND r.retention_until > now()
          ORDER BY r.occurred_at, r.id
        $$
        """
    )
    # Owner-only purge; the runtime role never clears payloads.
    op.execute(f"REVOKE ALL ON FUNCTION {CLEANUP_FUNCTION} FROM PUBLIC")
    op.execute(f"REVOKE ALL ON FUNCTION {CLEANUP_FUNCTION} FROM cyberjab_app")
    op.execute(f"REVOKE ALL ON FUNCTION {CLEANUPS_PROJECTION} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {CLEANUPS_PROJECTION} TO cyberjab_app")
    op.execute(f"REVOKE ALL ON FUNCTION {HISTORY} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {HISTORY} TO cyberjab_app")


def upgrade() -> None:
    # The plain append-only trigger blocks the retention backfill, so it is
    # dropped before the columns are added and replaced by the guard afterwards.
    op.execute(f"DROP TRIGGER IF EXISTS {IMMUTABLE_TRIGGER} ON {UPLOADS}")
    _retention_columns()
    _guard()
    _cleanup_events_table()
    _functions()


def downgrade() -> None:
    # The guard is the first statement of downgrade and runs before any DDL.
    op.execute(
        """
        DO $$
        BEGIN
          IF coalesce(current_setting('app.allow_m15_05b_drop', true), '')
             <> 'true'
             AND EXISTS (
               SELECT 1 FROM onboarding.uploaded_files
               WHERE payload_cleared_at IS NOT NULL
             ) THEN
            RAISE EXCEPTION
              '0051 downgrade drops redacted raw-log payloads and restores the '
              'NOT NULL payload column; set app.allow_m15_05b_drop=true with an '
              'owner waiver';
          END IF;
        END
        $$
        """
    )

    op.execute(f"DROP FUNCTION IF EXISTS {CLEANUPS_PROJECTION}")
    op.execute(f"DROP FUNCTION IF EXISTS {CLEANUP_FUNCTION}")
    op.execute(f"DROP TRIGGER IF EXISTS {EVENTS_TRIGGER} ON {CLEANUP_EVENTS}")
    op.execute(f"DROP TABLE IF EXISTS {CLEANUP_EVENTS}")

    # A redacted row cannot satisfy the original NOT NULL payload, and its bytes
    # are already gone; a waived downgrade removes exactly those rows. The guard
    # is dropped first so the deletion itself is not refused.
    op.execute(f"DROP TRIGGER IF EXISTS {MUTATION_TRIGGER} ON {UPLOADS}")
    op.execute(f"DROP FUNCTION IF EXISTS {GUARD_FUNCTION}")
    op.execute(f"DELETE FROM {UPLOADS} WHERE payload_cleared_at IS NOT NULL")
    op.execute(
        f"CREATE TRIGGER {IMMUTABLE_TRIGGER} BEFORE UPDATE OR DELETE ON {UPLOADS} "
        "FOR EACH ROW EXECUTE FUNCTION app.forbid_mutation()"
    )

    op.execute(f"ALTER TABLE {UPLOADS} DROP CONSTRAINT {CLEARED_CHECK}")
    op.execute(f"ALTER TABLE {UPLOADS} DROP CONSTRAINT {PAYLOAD_CHECK}")
    op.execute(
        f"ALTER TABLE {UPLOADS} ADD CONSTRAINT {PAYLOAD_CHECK} "
        "CHECK (octet_length(payload) = size_bytes)"
    )
    op.execute(f"ALTER TABLE {UPLOADS} ALTER COLUMN payload SET NOT NULL")
    op.execute(f"ALTER TABLE {UPLOADS} DROP COLUMN payload_cleared_at")
    op.execute(f"ALTER TABLE {UPLOADS} DROP COLUMN retention_until")

    op.execute(
        f"""
        CREATE OR REPLACE FUNCTION memory.authorized_history(
          p_scope_key text, p_customer_ids uuid[]
        )
        {HISTORY_RETURNS}
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = memory, pg_catalog
        AS $${ORIGINAL_HISTORY_BODY}$$
        """
    )
    op.execute(f"REVOKE ALL ON FUNCTION {HISTORY} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {HISTORY} TO cyberjab_app")
