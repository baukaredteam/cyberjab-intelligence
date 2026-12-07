"""Numeric evidence for the four T4-review P2 fixes.

Run from backend/:
    uv run python ..\\M3-01-P2-evidence\\probe_p2.py
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import uuid
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1] / "backend"
sys.path.insert(0, str(BACKEND))

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import create_engine, text  # noqa: E402

from app.core.config import AppEnv  # noqa: E402
from app.operator_main import create_operator_app  # noqa: E402
from tests.conftest import build_settings  # noqa: E402
from tests.test_operator_budget import (  # noqa: E402
    BASE,
    MIGRATOR_URL,
    OPERATOR,
    RUNTIME_URL,
    SCOPE,
    _app_with_port,
    _CountingPort,
    _FailingPort,
    _ledger,
    _one,
    _reset,
    _scalar,
    _used,
)
from tests.test_operator_drain import _call, _job, _report, _seed_crash  # noqa: E402

BACKEND_DIR = BACKEND


def _scalar_str(engine, sql: str, **params: object) -> str:
    return str(_scalar(engine, sql, **params))


def _alembic(
    *args: str, waiver: bool = False, security_waiver: bool = False
) -> subprocess.CompletedProcess[str]:
    environment = os.environ.copy()
    environment["DATABASE_URL_MIGRATOR"] = str(MIGRATOR_URL)
    environment.pop("PGOPTIONS", None)
    flags = []
    if waiver:
        flags.append("-c app.allow_budget_history_drop=true")
    if security_waiver:
        flags.append("-c app.allow_security_regression=true")
    if flags:
        environment["PGOPTIONS"] = " ".join(flags)
    return subprocess.run(
        ["uv", "run", "alembic", *args],
        cwd=BACKEND_DIR,
        env=environment,
        capture_output=True,
        text=True,
        timeout=180,
    )


def _version(engine) -> str:
    return _scalar_str(
        engine, "SELECT version_num FROM public.alembic_version"
    )


def main() -> None:
    assert MIGRATOR_URL and RUNTIME_URL
    migrator = create_engine(MIGRATOR_URL)
    evidence: dict[str, object] = {}

    # P2-1: retry after BUDGET_EXHAUSTED with the limit raised.
    _reset(migrator)
    with migrator.begin() as connection:
        connection.execute(
            text(
                "UPDATE operations.budget_accounts SET limit_units = 1 "
                "WHERE scope_key = :scope"
            ),
            {"scope": SCOPE},
        )
    port = _CountingPort()
    with _app_with_port(port) as client:
        first = client.post(
            f"{BASE}/ingestions", json={"document_key": "R1"}, headers=OPERATOR
        )
        second = client.post(
            f"{BASE}/ingestions", json={"document_key": "R2"}, headers=OPERATOR
        )
        job_id = second.json()["job_id"]
        with migrator.begin() as connection:
            connection.execute(
                text(
                    "UPDATE operations.budget_accounts SET limit_units = 2 "
                    "WHERE scope_key = :scope"
                ),
                {"scope": SCOPE},
            )
        retried = client.post(
            f"{BASE}/ingestions/{job_id}/retry", headers=OPERATOR
        )
    calls = _one(
        migrator,
        "SELECT count(*) AS total, "
        "count(*) FILTER (WHERE status = 'FAILED') AS failed, "
        "count(*) FILTER (WHERE status = 'SUCCEEDED') AS succeeded, "
        "coalesce(sum(invoke_count), 0) AS invoked "
        "FROM operations.adapter_calls WHERE job_id = :id",
        id=job_id,
    )
    evidence["p2_1_retry"] = {
        "first": first.json()["status"],
        "before_retry": second.json(),
        "after_retry": retried.json(),
        "used_units": _used(migrator),
        "ledger": _ledger(migrator),
        "calls": dict(calls),
        "retry_audit_rows": _scalar(
            migrator,
            "SELECT count(*) FROM governance.audit_events "
            "WHERE object_id = :id AND action = 'OPERATOR_INGESTION_RETRY'",
            id=job_id,
        ),
    }

    # P1: two failed retries must reverse every attempt (per adapter_call).
    _reset(migrator)
    with _app_with_port(_FailingPort()) as failing:
        initial_failure = failing.post(
            f"{BASE}/ingestions", json={"document_key": "R1"}, headers=OPERATOR
        )
        job_id = _scalar(
            migrator,
            "SELECT id FROM operations.ingestion_jobs "
            "WHERE idempotency_key = 'mock-intake:R1'",
        )
        first_retry = failing.post(
            f"{BASE}/ingestions/{job_id}/retry", headers=OPERATOR
        )
        second_retry = failing.post(
            f"{BASE}/ingestions/{job_id}/retry", headers=OPERATOR
        )
    calls = _one(
        migrator,
        "SELECT count(*) AS total, "
        "count(*) FILTER (WHERE status = 'FAILED') AS failed, "
        "coalesce(sum(invoke_count), 0) AS invoked "
        "FROM operations.adapter_calls WHERE job_id = :id",
        id=job_id,
    )
    evidence["p1_two_failed_retries"] = {
        "statuses": [
            initial_failure.status_code,
            first_retry.status_code,
            second_retry.status_code,
        ],
        "used_units": _used(migrator),
        "ledger": _ledger(migrator),
        "calls": dict(calls),
        "revisions": _scalar(
            migrator,
            "SELECT count(*) FROM intelligence.report_revisions rr "
            "JOIN intelligence.reports r ON r.id = rr.report_id "
            "WHERE r.source_key = 'mock-intake:R1'",
        ),
        "retry_audit_rows": _scalar(
            migrator,
            "SELECT count(*) FROM governance.audit_events "
            "WHERE object_id = :id AND action = 'OPERATOR_INGESTION_RETRY'",
            id=job_id,
        ),
    }

    # P2-2: reconciliation must write the same audited commit row.
    _reset(migrator)
    job_id, call_id = _seed_crash(migrator, key="R2")
    with TestClient(
        create_operator_app(
            build_settings(
                app_env=AppEnv.DEVELOPMENT,
                enable_dev_identity=True,
                enable_operator_api=True,
                database_url=RUNTIME_URL,
            )
        )
    ) as client:
        first_drain = client.post(
            f"{BASE}/ingestions/drain", headers=OPERATOR, params={"limit": 20}
        )
        second_drain = client.post(
            f"{BASE}/ingestions/drain",
            headers={**OPERATOR, "X-Request-ID": "p2-audit-correlation"},
            params={"limit": 20},
        )
    audit = _one(
        migrator,
        "SELECT actor_id, revision_id, correlation_id, payload "
        "FROM governance.audit_events "
        "WHERE object_id = :id AND action = 'MOCK_INGESTION_COMMIT' "
        "ORDER BY occurred_at DESC LIMIT 1",
        id=job_id,
    )
    evidence["p2_2_reconcile_audit"] = {
        "first_drain": first_drain.json(),
        "second_drain": second_drain.json(),
        "job": dict(_job(migrator, job_id)),
        "revisions": _scalar(
            migrator,
            "SELECT count(*) FROM intelligence.report_revisions rr "
            "JOIN intelligence.reports r ON r.id = rr.report_id "
            "WHERE r.source_key = 'mock-intake:R2'",
        ),
        "audit_rows": _scalar(
            migrator,
            "SELECT count(*) FROM governance.audit_events "
            "WHERE object_id = :id AND action = 'MOCK_INGESTION_COMMIT'",
            id=job_id,
        ),
        "audit_actor": str(audit["actor_id"]),
        "audit_revision": str(audit["revision_id"]),
        "audit_correlation": audit["correlation_id"],
        "audit_payload": dict(audit["payload"]),
        "invoke_count": _call(migrator, call_id)["invoke_count"],
    }

    # P2-3: downgrade refuses spent history, waiver allows it, upgrade restores.
    _reset(migrator)
    with migrator.begin() as connection:
        account_id = connection.execute(
            text(
                "SELECT id FROM operations.budget_accounts WHERE scope_key = :scope"
            ),
            {"scope": SCOPE},
        ).scalar_one()
        connection.execute(
            text(
                "UPDATE operations.budget_accounts SET used_units = 3 "
                "WHERE id = :id"
            ),
            {"id": account_id},
        )
        connection.execute(
            text(
                "INSERT INTO operations.budget_ledger_entries "
                "(id, account_id, delta_units, reason) "
                "VALUES (:id, :account_id, 3, 'RESERVATION')"
            ),
            {"id": uuid.uuid4(), "account_id": account_id},
        )
    # Head is 0025; move to 0024 with the 0025 security waiver first, so the
    # next `downgrade -1` exercises the 0024 budget-history guard.
    down_to_guard = _alembic(
        "downgrade", "0024", security_waiver=True
    )
    refused = _alembic("downgrade", "-1")
    refused_version = _version(migrator)
    refused_used = _scalar(
        migrator,
        "SELECT used_units FROM operations.budget_accounts WHERE scope_key = :scope",
        scope=SCOPE,
    )
    waived = _alembic("downgrade", "-1", waiver=True)
    waived_version = _version(migrator)
    upgraded = _alembic("upgrade", "head")
    restored_version = _version(migrator)
    restored_used = _scalar(
        migrator,
        "SELECT used_units FROM operations.budget_accounts WHERE scope_key = :scope",
        scope=SCOPE,
    )
    evidence["p2_3_downgrade_guard"] = {
        "down_to_guard_exit": down_to_guard.returncode,
        "refused_exit": refused.returncode,
        "refused_message": "budget history" in (refused.stdout + refused.stderr),
        "refused_version": refused_version,
        "refused_used_units": refused_used,
        "waived_exit": waived.returncode,
        "waived_version": waived_version,
        "upgrade_exit": upgraded.returncode,
        "restored_version": restored_version,
        "restored_used_units": restored_used,
    }

    # P2-4: stale sweep after a committed TX2 must be idempotently finalized.
    _reset(migrator)
    with TestClient(
        create_operator_app(
            build_settings(
                app_env=AppEnv.DEVELOPMENT,
                enable_dev_identity=True,
                enable_operator_api=True,
                database_url=RUNTIME_URL,
            )
        )
    ) as client:
        created = client.post(
            f"{BASE}/ingestions", json={"document_key": "R1"}, headers=OPERATOR
        )
        job_id = uuid.UUID(created.json()["job_id"])
        revision_id = uuid.UUID(created.json()["result_revision_id"])
        _, expected_digest = _report("R1")
        with migrator.begin() as connection:
            connection.execute(
                text(
                    "UPDATE operations.ingestion_jobs "
                    "SET status = 'NEEDS_RECONCILIATION', "
                    "error_category = 'AMBIGUOUS_RESULT', "
                    "result_revision_id = NULL, finished_at = now(), "
                    "dedupe_key = :provisional "
                    "WHERE id = :id"
                ),
                {"id": job_id, "provisional": "f" * 64},
            )
        revisions_before = _scalar(
            migrator,
            "SELECT count(*) FROM intelligence.report_revisions rr "
            "JOIN intelligence.reports r ON r.id = rr.report_id "
            "WHERE r.source_key = 'mock-intake:R1'",
        )
        audits_before = _scalar(
            migrator,
            "SELECT count(*) FROM governance.audit_events "
            "WHERE object_id = :id AND action = 'MOCK_INGESTION_COMMIT'",
            id=job_id,
        )
        drained = client.post(
            f"{BASE}/ingestions/drain", headers=OPERATOR, params={"limit": 20}
        )
    call_id = _scalar(
        migrator,
        "SELECT id FROM operations.adapter_calls WHERE job_id = :id",
        id=job_id,
    )
    evidence["p2_4_post_race"] = {
        "drain": drained.json(),
        "job": dict(_job(migrator, job_id)),
        "job_dedupe_after": _scalar(
            migrator,
            "SELECT dedupe_key FROM operations.ingestion_jobs WHERE id = :id",
            id=job_id,
        ),
        "expected_digest": expected_digest,
        "expected_revision": str(revision_id),
        "revisions_before": revisions_before,
        "revisions_after": _scalar(
            migrator,
            "SELECT count(*) FROM intelligence.report_revisions rr "
            "JOIN intelligence.reports r ON r.id = rr.report_id "
            "WHERE r.source_key = 'mock-intake:R1'",
        ),
        "audits_before": audits_before,
        "audits_after": _scalar(
            migrator,
            "SELECT count(*) FROM governance.audit_events "
            "WHERE object_id = :id AND action = 'MOCK_INGESTION_COMMIT'",
            id=job_id,
        ),
        "invoke_count": _call(migrator, call_id)["invoke_count"],
    }

    _reset(migrator)
    migrator.dispose()
    rendered = json.dumps(evidence, indent=2, default=str)
    Path(__file__).with_name("p2-evidence.json").write_text(
        rendered + "\n", encoding="utf-8"
    )
    print(rendered)


if __name__ == "__main__":
    main()
