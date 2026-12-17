"""In-contour few-shot examples from accepted hunt-hypothesis feedback (M10-06).

A-4: few-shot stays inside the contour. Accepted feedback rows are read through
the tenant-scoped 0044 projections and converted into the generator's existing
``FewShotExample`` dataclass; the frozen cloud request keys and prompt template
are never extended with examples.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from typing import Protocol

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.modules.hunting.contracts import TECHNIQUE_ID_PATTERN
from app.modules.hunting.hunt_card_generator import (
    FewShotExample as GeneratorFewShotExample,
)

MAX_SECTOR = 100
MAX_STATEMENT = 2000
DEFAULT_LIMIT = 3


class FewShotExample(BaseModel):
    """Public feedback contract: one accepted precedent per (sector, technique)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    sector: str = Field(min_length=1, max_length=MAX_SECTOR)
    techniqueId: str = Field(pattern=TECHNIQUE_ID_PATTERN)
    statement: str = Field(min_length=1, max_length=MAX_STATEMENT)


class FewShotSource(Protocol):
    def examples_for(
        self,
        *,
        customer_id: uuid.UUID,
        sector: str,
        technique_id: str,
        limit: int = DEFAULT_LIMIT,
    ) -> tuple[FewShotExample, ...]: ...


def _normalize(value: str) -> str:
    return " ".join(value.split())


def build_few_shot_example(
    *, sector: str, technique_id: str, statement: str
) -> FewShotExample | None:
    """Bound and normalize one accepted precedent; blank text yields ``None``."""
    normalized_sector = _normalize(sector)[:MAX_SECTOR]
    normalized_statement = _normalize(statement)[:MAX_STATEMENT]
    if not normalized_sector or not normalized_statement:
        return None
    return FewShotExample(
        sector=normalized_sector,
        techniqueId=technique_id,
        statement=normalized_statement,
    )


def as_generator_examples(
    examples: Iterable[FewShotExample],
) -> tuple[GeneratorFewShotExample, ...]:
    """Convert contract examples into the existing in-contour generator shape."""
    return tuple(
        GeneratorFewShotExample(
            sector=example.sector,
            technique_id=example.techniqueId,
            statement=example.statement,
        )
        for example in examples
    )


class InMemoryFewShotFeedback:
    """Test store with the same (sector, techniqueId) filter as the reader."""

    def __init__(self) -> None:
        self.examples: list[FewShotExample] = []

    def add(self, example: FewShotExample) -> None:
        self.examples.append(example)

    def examples_for(
        self,
        *,
        customer_id: uuid.UUID,
        sector: str,
        technique_id: str,
        limit: int = DEFAULT_LIMIT,
    ) -> tuple[FewShotExample, ...]:
        del customer_id
        return _select(self.examples, sector=sector, technique_id=technique_id, limit=limit)

    def as_generator_reader(self) -> _GeneratorFewShotReader:
        return _GeneratorFewShotReader(self)


def _select(
    rows: Iterable[FewShotExample],
    *,
    sector: str,
    technique_id: str,
    limit: int,
) -> tuple[FewShotExample, ...]:
    wanted = _normalize(sector).casefold()
    if not wanted or limit < 1:
        return ()
    selected: list[FewShotExample] = []
    seen: set[str] = set()
    for row in rows:
        if row.sector.strip().casefold() != wanted:
            continue
        if row.techniqueId != technique_id:
            continue
        if row.statement in seen:
            continue
        seen.add(row.statement)
        selected.append(row)
        if len(selected) >= limit:
            break
    return tuple(selected)


class SqlFewShotFeedback:
    """Reads only ACCEPT/EDIT feedback through the tenant-scoped 0044 definers."""

    def __init__(self, session: Session) -> None:
        self.session = session

    def examples_for(
        self,
        *,
        customer_id: uuid.UUID,
        sector: str,
        technique_id: str,
        limit: int = DEFAULT_LIMIT,
    ) -> tuple[FewShotExample, ...]:
        wanted = _normalize(sector).casefold()
        if not wanted or limit < 1:
            return ()
        rows = (
            self.session.execute(
                text(
                    "SELECT f.sector, f.technique_id, f.accepted_statement "
                    "FROM hunting.authorized_hunt_hypotheses("
                    "CAST(:ids AS uuid[])) h "
                    "JOIN LATERAL hunting.authorized_hunt_hypothesis_feedback("
                    "CAST(:ids AS uuid[]), h.id) f ON true "
                    "WHERE h.technique_id = :technique "
                    "AND f.hypothesis_id = h.id "
                    "AND f.kind IN ('ACCEPT', 'EDIT') "
                    "AND f.technique_id = :technique "
                    "ORDER BY f.created_at DESC, f.id DESC"
                ),
                {"ids": [str(customer_id)], "technique": technique_id},
            )
            .mappings()
            .all()
        )
        collected: list[FewShotExample] = []
        for row in rows:
            row_sector = row["sector"]
            statement = row["accepted_statement"]
            if not isinstance(row_sector, str) or not isinstance(statement, str):
                continue
            if _normalize(row_sector).casefold() != wanted:
                continue
            normalized = _normalize(statement)
            if not normalized:
                continue
            try:
                example = FewShotExample(
                    sector=_normalize(row_sector)[:MAX_SECTOR],
                    techniqueId=technique_id,
                    statement=normalized[:MAX_STATEMENT],
                )
            except ValueError:
                continue
            if example.techniqueId != technique_id:
                continue
            collected.append(example)
        return _select(collected, sector=sector, technique_id=technique_id, limit=limit)

    def as_generator_reader(self) -> _GeneratorFewShotReader:
        return _GeneratorFewShotReader(self)


class _GeneratorFewShotReader:
    """Adapter matching ``HuntFewShotReader`` expected by the M10-04 usecase."""

    def __init__(self, source: FewShotSource) -> None:
        self._source = source

    def for_sector_and_technique(
        self,
        *,
        customer_id: uuid.UUID,
        sector: str,
        technique_id: str,
        limit: int = DEFAULT_LIMIT,
    ) -> tuple[GeneratorFewShotExample, ...]:
        return as_generator_examples(
            self._source.examples_for(
                customer_id=customer_id,
                sector=sector,
                technique_id=technique_id,
                limit=limit,
            )
        )


__all__ = [
    "DEFAULT_LIMIT",
    "FewShotExample",
    "FewShotSource",
    "InMemoryFewShotFeedback",
    "SqlFewShotFeedback",
    "as_generator_examples",
    "build_few_shot_example",
]
