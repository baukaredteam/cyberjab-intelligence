"""SLA arithmetic: two business hours, weekends (and closed weekdays) excluded."""

from __future__ import annotations

from datetime import UTC, date, datetime

import pytest

from app.modules.products.feedback import (
    SLA_BUSINESS_HOURS,
    add_business_hours,
    business_hours_between,
    sla_verdict,
)


def _utc(year: int, month: int, day: int, hour: int, minute: int = 0) -> datetime:
    return datetime(year, month, day, hour, minute, tzinfo=UTC)


def test_two_business_hours_stay_inside_the_same_workday() -> None:
    start = _utc(2026, 12, 7, 10, 0)  # Monday
    assert add_business_hours(start, SLA_BUSINESS_HOURS) == _utc(2026, 12, 7, 12, 0)


def test_friday_afternoon_rolls_over_the_weekend_to_monday() -> None:
    friday = _utc(2026, 12, 4, 16, 0)
    assert add_business_hours(friday, SLA_BUSINESS_HOURS) == _utc(2026, 12, 7, 10, 0)
    assert business_hours_between(friday, _utc(2026, 12, 7, 10, 0)) == 2.0


def test_the_due_clock_starts_at_the_next_opening_when_detected_off_hours() -> None:
    saturday = _utc(2026, 12, 5, 12, 0)
    assert add_business_hours(saturday, SLA_BUSINESS_HOURS) == _utc(2026, 12, 7, 11, 0)
    assert business_hours_between(saturday, _utc(2026, 12, 7, 11, 0)) == 2.0


def test_business_hours_between_skips_nights_and_weekends() -> None:
    assert (
        business_hours_between(_utc(2026, 12, 4, 16, 0), _utc(2026, 12, 7, 12, 0))
        == 4.0
    )
    assert (
        business_hours_between(_utc(2026, 12, 7, 9, 0), _utc(2026, 12, 8, 9, 0))
        == 8.0
    )


def test_a_closed_weekday_is_skipped_like_a_weekend() -> None:
    wednesday = _utc(2026, 12, 9, 16, 0)
    thursday_holiday = frozenset({date(2026, 12, 10)})
    assert add_business_hours(
        wednesday, SLA_BUSINESS_HOURS, holidays=thursday_holiday
    ) == _utc(2026, 12, 11, 10, 0)


def test_two_business_hours_are_within_sla_and_anything_more_is_p1() -> None:
    detected = _utc(2026, 12, 7, 9, 0)
    inside = sla_verdict(detected, _utc(2026, 12, 7, 11, 0))
    assert inside.business_hours == 2.0
    assert inside.breached is False
    assert inside.severity is None

    late = sla_verdict(detected, _utc(2026, 12, 7, 11, 1))
    assert late.business_hours > 2.0
    assert late.breached is True
    assert late.severity == "P1"


def test_a_weekend_gap_does_not_count_toward_the_two_hours() -> None:
    friday = _utc(2026, 12, 4, 16, 30)
    monday = _utc(2026, 12, 7, 10, 30)
    verdict = sla_verdict(friday, monday)
    assert verdict.business_hours == 2.0
    assert verdict.breached is False


def test_naive_timestamps_are_rejected() -> None:
    with pytest.raises(ValueError):
        add_business_hours(datetime(2026, 12, 7, 9, 0), 2)
    with pytest.raises(ValueError):
        business_hours_between(datetime(2026, 12, 7, 9, 0), _utc(2026, 12, 7, 11, 0))
