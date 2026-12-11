"""In-process agent worker pool: a bounded queue over a concurrency wall (M9-04).

No new service: FastAPI's lifespan starts one pool, and a sync `request_run`
runs in a worker thread via ``asyncio.to_thread``. The queue bounds admission,
the semaphore bounds how many runs may execute at once, and the stats are what
the tests and evidence assert.

The pool never touches a database session or the network itself; callers hand
it a zero-argument callable and await the result.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from typing import Final, TypeVar

T = TypeVar("T")

DEFAULT_CONCURRENCY: Final[int] = 4
DEFAULT_QUEUE_SIZE: Final[int] = 64
MAX_CONCURRENCY: Final[int] = 32
MAX_QUEUE_SIZE: Final[int] = 1024


class AgentPoolClosed(RuntimeError):
    """The pool is shutting down and refuses new work."""


class AgentPoolFull(RuntimeError):
    """The admission queue is at its bound; the caller retries or sheds."""


@dataclass(frozen=True)
class AgentPoolStats:
    concurrency: int
    queue_size: int
    active: int
    peak: int
    completed: int
    failed: int


class AgentPool:
    """Bounded queue plus a semaphore; every run is a thread, never a loop-block."""

    def __init__(
        self,
        *,
        max_concurrency: int = DEFAULT_CONCURRENCY,
        max_queue: int = DEFAULT_QUEUE_SIZE,
    ) -> None:
        if not 1 <= max_concurrency <= MAX_CONCURRENCY:
            raise ValueError("max_concurrency is outside 1-32")
        if not 1 <= max_queue <= MAX_QUEUE_SIZE:
            raise ValueError("max_queue is outside 1-1024")
        self.max_concurrency = max_concurrency
        self.max_queue = max_queue
        self._queue: asyncio.Queue[
            tuple[Callable[[], object], asyncio.Future[object]] | None
        ] | None = None
        self._semaphore = asyncio.Semaphore(max_concurrency)
        self._workers: list[asyncio.Task[None]] = []
        self._started = False
        self._closed = False
        self._active = 0
        self._peak = 0
        self._completed = 0
        self._failed = 0

    @property
    def started(self) -> bool:
        return self._started

    def stats(self) -> AgentPoolStats:
        queue = self._queue
        return AgentPoolStats(
            concurrency=self.max_concurrency,
            queue_size=queue.qsize() if queue is not None else 0,
            active=self._active,
            peak=self._peak,
            completed=self._completed,
            failed=self._failed,
        )

    async def start(self) -> None:
        if self._started:
            return
        self._closed = False
        self._queue = asyncio.Queue(maxsize=self.max_queue)
        self._workers = [
            asyncio.create_task(self._worker(), name=f"agent-worker-{index}")
            for index in range(self.max_concurrency)
        ]
        self._started = True

    async def stop(self) -> None:
        if not self._started:
            return
        self._closed = True
        queue = self._queue
        if queue is not None:
            for _ in self._workers:
                await queue.put(None)
            await asyncio.gather(*self._workers, return_exceptions=True)
        self._workers = []
        self._queue = None
        self._started = False

    async def _worker(self) -> None:
        queue = self._queue
        assert queue is not None
        while True:
            job = await queue.get()
            if job is None:
                queue.task_done()
                return
            function, future = job
            if future.cancelled():
                queue.task_done()
                continue
            async with self._semaphore:
                self._active += 1
                self._peak = max(self._peak, self._active)
                try:
                    result = await asyncio.to_thread(function)
                except BaseException as exc:  # forwarded to the awaiting caller
                    self._failed += 1
                    if not future.done():
                        future.set_exception(exc)
                else:
                    self._completed += 1
                    if not future.done():
                        future.set_result(result)
                finally:
                    self._active -= 1
                    queue.task_done()

    async def submit(self, function: Callable[[], T]) -> T:
        """Queue one callable and await its result; admission is bounded."""
        if self._closed:
            raise AgentPoolClosed("the agent pool is shutting down")
        if not self._started:
            await self.start()
        queue = self._queue
        if queue is None:
            raise AgentPoolClosed("the agent pool is shutting down")
        loop = asyncio.get_running_loop()
        future: asyncio.Future[object] = loop.create_future()
        try:
            queue.put_nowait((function, future))
        except asyncio.QueueFull as exc:
            raise AgentPoolFull("the agent pool queue is full") from exc
        return await future  # type: ignore[return-value]

    async def run_many(
        self, functions: Iterable[Callable[[], T]]
    ) -> list[T]:
        """Submit every callable at once; the semaphore still bounds the work."""
        return list(
            await asyncio.gather(*(self.submit(function) for function in functions))
        )


def load_pool_limits(env: Mapping[str, str]) -> tuple[int, int]:
    """Read worker limits from the environment with a safe default."""

    def _int(name: str, default: int, upper: int) -> int:
        raw = env.get(name, "").strip()
        if not raw:
            return default
        try:
            value = int(raw)
        except ValueError:
            return default
        return value if 1 <= value <= upper else default

    return (
        _int("AGENT_POOL_CONCURRENCY", DEFAULT_CONCURRENCY, MAX_CONCURRENCY),
        _int("AGENT_POOL_QUEUE", DEFAULT_QUEUE_SIZE, MAX_QUEUE_SIZE),
    )


__all__ = [
    "DEFAULT_CONCURRENCY",
    "DEFAULT_QUEUE_SIZE",
    "AgentPool",
    "AgentPoolClosed",
    "AgentPoolFull",
    "AgentPoolStats",
    "load_pool_limits",
]
