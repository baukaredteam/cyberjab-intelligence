"""M7-D hardening: bounded feed bodies and id-scoped onboarding projections.

The 0035 feed table accepted a `raw` JSONB of any size, and the 0036 list
projections returned every upload payload/suggestion for a thread. This
migration adds a 64 KiB bound on `intel.feed_items.raw` and narrow projections
that fetch one upload, one suggestion, or upload metadata without the payload.
0035 and 0036 are not edited in place.

Revision ID: 0039
Revises: 0038
"""

from __future__ import annotations

from alembic import op

revision = "0039"
down_revision = "0038"
branch_labels = None
depends_on = None

MAX_RAW_BYTES = 64 * 1024

AUTHORIZED_UPLOAD = "onboarding.authorized_upload(uuid[], uuid)"
AUTHORIZED_UPLOAD_META = "onboarding.authorized_upload_meta(uuid[], uuid, uuid)"
AUTHORIZED_SUGGESTION = "onboarding.authorized_suggestion(uuid[], uuid)"


def upgrade() -> None:
    # NOT VALID: new rows are checked immediately, existing rows are left for a
    # deliberate operator backfill instead of failing the deploy.
    op.execute(
        "ALTER TABLE intel.feed_items "
        "ADD CONSTRAINT ck_intel_item_raw_size "
        f"CHECK (pg_column_size(raw) <= {MAX_RAW_BYTES}) NOT VALID"
    )

    op.execute(
        """
        CREATE FUNCTION onboarding.authorized_upload(
          p_customer_ids uuid[], p_upload_id uuid
        )
        RETURNS TABLE (
          id uuid,
          customer_id uuid,
          thread_id uuid,
          message_id uuid,
          filename text,
          digest text,
          payload bytea
        )
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = onboarding, pg_catalog
        AS $$
          SELECT f.id, f.customer_id, f.thread_id, f.message_id, f.filename,
                 f.digest, f.payload
          FROM onboarding.uploaded_files f
          WHERE f.customer_id = ANY (p_customer_ids)
            AND f.customer_id = ANY (app.current_customer_ids())
            AND f.id = p_upload_id
        $$
        """
    )
    op.execute(
        """
        CREATE FUNCTION onboarding.authorized_upload_meta(
          p_customer_ids uuid[], p_thread_id uuid, p_message_id uuid
        )
        RETURNS TABLE (
          id uuid,
          customer_id uuid,
          thread_id uuid,
          message_id uuid,
          filename text,
          content_type text,
          size_bytes integer,
          digest text,
          storage_ref text,
          created_at timestamptz
        )
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = onboarding, pg_catalog
        AS $$
          SELECT f.id, f.customer_id, f.thread_id, f.message_id, f.filename,
                 f.content_type, f.size_bytes, f.digest, f.storage_ref,
                 f.created_at
          FROM onboarding.uploaded_files f
          WHERE f.customer_id = ANY (p_customer_ids)
            AND f.customer_id = ANY (app.current_customer_ids())
            AND (p_thread_id IS NULL OR f.thread_id = p_thread_id)
            AND (p_message_id IS NULL OR f.message_id = p_message_id)
        $$
        """
    )
    op.execute(
        """
        CREATE FUNCTION onboarding.authorized_suggestion(
          p_customer_ids uuid[], p_suggestion_id uuid
        )
        RETURNS TABLE (
          id uuid,
          customer_id uuid,
          thread_id uuid,
          upload_id uuid,
          source_category text,
          product text,
          detected_format text,
          source_digest text,
          suggestion jsonb,
          proposed_by text,
          status text,
          rationale text,
          created_at timestamptz
        )
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = onboarding, pg_catalog
        AS $$
          SELECT s.id, s.customer_id, s.thread_id, s.upload_id,
                 s.source_category, s.product, s.detected_format,
                 s.source_digest, s.suggestion, s.proposed_by, s.status,
                 s.rationale, s.created_at
          FROM onboarding.field_suggestions s
          WHERE s.customer_id = ANY (p_customer_ids)
            AND s.customer_id = ANY (app.current_customer_ids())
            AND s.id = p_suggestion_id
        $$
        """
    )
    for function in (
        AUTHORIZED_UPLOAD,
        AUTHORIZED_UPLOAD_META,
        AUTHORIZED_SUGGESTION,
    ):
        op.execute(f"REVOKE ALL ON FUNCTION {function} FROM PUBLIC")
        op.execute(f"GRANT EXECUTE ON FUNCTION {function} TO cyberjab_app")


def downgrade() -> None:
    for function in (
        AUTHORIZED_SUGGESTION,
        AUTHORIZED_UPLOAD_META,
        AUTHORIZED_UPLOAD,
    ):
        op.execute(f"DROP FUNCTION IF EXISTS {function}")
    op.execute(
        "ALTER TABLE intel.feed_items DROP CONSTRAINT IF EXISTS ck_intel_item_raw_size"
    )
