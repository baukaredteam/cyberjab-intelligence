"""Produce the numeric T4 evidence quoted in the report.

Run from backend/:
    uv run python ..\\M3-01-T4-evidence\\probe_ac_evidence.py
"""

from __future__ import annotations

import json
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1] / "backend"
sys.path.insert(0, str(BACKEND))

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import create_engine, text  # noqa: E402

from app.core.config import AppEnv  # noqa: E402
from app.core.db import create_session_factory  # noqa: E402
from app.operator_main import create_operator_app  # noqa: E402
from app.operations.intake import submit  # noqa: E402
from tests.conftest import build_settings  # noqa: E402
from tests.test_operator_budget import (  # noqa: E402
    BASE,
    MIGRATOR_URL,
    OPERATOR,
    RUNTIME_URL,
    _CountingPort,
    _FailingPort,
    _app_with_port,
    _ledger,
    _operator_identity,
    _reset,
    _set_limit,
    _used,
)


def _scalar(engine, sql: str) -> object:
    with engine.connect() as connection:
        return connection.execute(text(sql)).scalar_one()


def _counts(engine) -> dict[str, object]:
    return {
        "used_units": _used(engine),
        "ledger": _ledger(engine),
        "jobs": _scalar(engine, "SELECT count(*) FROM operations.ingestion_jobs"),
        "adapter_calls": _scalar(
            engine, "SELECT count(*) FROM operations.adapter_calls"
        ),
        "invoke_count_sum": _scalar(
            engine, "SELECT coalesce(sum(invoke_count), 0) FROM operations.adapter_calls"
        ),
        "revisions": _scalar(
            engine,
            "SELECT count(*) FROM intelligence.report_revisions rr "
            "JOIN intelligence.reports r ON r.id = rr.report_id "
            "WHERE r.source_key LIKE 'mock-intake:%'",
        ),
    }


def main() -> None:
    assert MIGRATOR_URL and RUNTIME_URL
    migrator = create_engine(MIGRATOR_URL)
    evidence: dict[str, object] = {}

    _reset(migrator)
    settings = build_settings(
        app_env=AppEnv.DEVELOPMENT,
        enable_dev_identity=True,
        enable_operator_api=True,
        database_url=RUNTIME_URL,
    )
    with TestClient(create_operator_app(settings)) as client:
        success = client.post(
            f"{BASE}/ingestions", json={"document_key": "R1"}, headers=OPERATOR
        )
    evidence["ac1_success"] = {
        "status_code": success.status_code,
        "body": success.json(),
        **_counts(migrator),
    }

    _reset(migrator)
    with _app_with_port(_FailingPort()) as failing:
        refused = failing.post(
            f"{BASE}/ingestions", json={"document_key": "R1"}, headers=OPERATOR
        )
    evidence["ac1_adapter_refusal"] = {
        "status_code": refused.status_code,
        **_counts(migrator),
    }

    _reset(migrator)
    _set_limit(migrator, 1)
    port = _CountingPort()
    with _app_with_port(port) as counting:
        first = counting.post(
            f"{BASE}/ingestions", json={"document_key": "R1"}, headers=OPERATOR
        )
        second = counting.post(
            f"{BASE}/ingestions", json={"document_key": "R2"}, headers=OPERATOR
        )
    evidence["ac2_budget_exhausted"] = {
        "first": {"status": first.json()["status"]},
        "second": second.json(),
        "adapter_calls_made": port.calls,
        **_counts(migrator),
    }

    _reset(migrator)
    _set_limit(migrator, 1)
    runtime = create_engine(RUNTIME_URL)
    factory = create_session_factory(runtime)
    identity = _operator_identity(migrator)
    parallel_port = _CountingPort()
    try:
        def run(index: int):
            with factory() as session:
                return submit(
                    session,
                    identity=identity,
                    document_key=f"evidence-parallel-{index}",
                    port=parallel_port,
                )

        with ThreadPoolExecutor(max_workers=20) as pool:
            views = list(pool.map(run, range(20)))
    finally:
        runtime.dispose()
    statuses = [view.status for view in views]
    evidence["ac3_parallel_20_limit_1"] = {
        "succeeded": statuses.count("SUCCEEDED"),
        "failed_budget_exhausted": sum(
            view.error_category == "BUDGET_EXHAUSTED" for view in views
        ),
        "statuses": statuses,
        "adapter_calls_made": parallel_port.calls,
        **_counts(migrator),
    }

    _reset(migrator)
    migrator.dispose()
    rendered = json.dumps(evidence, indent=2, default=str)
    Path(__file__).with_name("ac-evidence.json").write_text(
        rendered + "\n", encoding="utf-8"
    )
    print(rendered)


if __name__ == "__main__":
    main()
