"""M9-04: the in-process agent pool bounds concurrency and admission.

No database and no socket: the pool only schedules plain callables. These tests
prove that N submissions over the semaphore still finish, that the peak never
exceeds the configured wall, and that a failing run is surfaced to its caller
without poisoning the pool.
"""

from __future__ import annotations

import asyncio
import threading
import time

import pytest

from app.modules.agents.agent_pool import (
    MAX_CONCURRENCY,
    AgentPool,
    AgentPoolClosed,
    load_pool_limits,
)


class _Gauge:
    """Cross-thread counter for the true number of simultaneous runs."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.active = 0
        self.peak = 0
        self.completed = 0

    def enter(self) -> None:
        with self._lock:
            self.active += 1
            self.peak = max(self.peak, self.active)

    def leave(self) -> None:
        with self._lock:
            self.active -= 1
            self.completed += 1


def _busy(gauge: _Gauge, seconds: float) -> int:
    gauge.enter()
    try:
        time.sleep(seconds)
        return 1
    finally:
        gauge.leave()


def test_more_runs_than_the_semaphore_still_finish() -> None:
    gauge = _Gauge()

    async def scenario() -> object:
        pool = AgentPool(max_concurrency=3, max_queue=32)
        await pool.start()
        try:
            results = await pool.run_many(
                [lambda: _busy(gauge, 0.05) for _ in range(12)]
            )
            return results, pool.stats()
        finally:
            await pool.stop()

    results, stats = asyncio.run(scenario())
    assert results == [1] * 12
    assert gauge.completed == 12
    assert gauge.peak <= 3, f"semaphore breached: peak {gauge.peak}"
    assert stats.peak <= 3
    assert stats.completed == 12
    assert stats.failed == 0


def test_a_failing_run_reaches_its_caller_and_the_pool_survives() -> None:
    gauge = _Gauge()

    async def scenario() -> int:
        pool = AgentPool(max_concurrency=2, max_queue=8)
        await pool.start()
        try:

            def _explode() -> int:
                raise ValueError("synthetic executor failure")

            with pytest.raises(ValueError):
                await pool.submit(_explode)
            assert await pool.submit(lambda: _busy(gauge, 0.01)) == 1
            return pool.stats().failed

        finally:
            await pool.stop()

    assert asyncio.run(scenario()) == 1


def test_a_stopped_pool_refuses_new_work() -> None:
    async def scenario() -> None:
        pool = AgentPool(max_concurrency=1, max_queue=2)
        await pool.start()
        await pool.stop()
        with pytest.raises(AgentPoolClosed):
            await pool.submit(lambda: 1)

    asyncio.run(scenario())


def test_limits_are_closed_and_environment_parsing_is_safe() -> None:
    with pytest.raises(ValueError):
        AgentPool(max_concurrency=0)
    with pytest.raises(ValueError):
        AgentPool(max_concurrency=MAX_CONCURRENCY + 1)
    with pytest.raises(ValueError):
        AgentPool(max_queue=0)
    assert load_pool_limits({}) == (4, 64)
    assert load_pool_limits({"AGENT_POOL_CONCURRENCY": "2"}) == (2, 64)
    assert load_pool_limits({"AGENT_POOL_CONCURRENCY": "999"}) == (4, 64)
    assert load_pool_limits({"AGENT_POOL_QUEUE": "not-a-number"}) == (4, 64)
