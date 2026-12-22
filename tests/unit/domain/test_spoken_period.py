from datetime import UTC, datetime
from zoneinfo import ZoneInfo

import pytest

from metanoia_ai.domain.spoken_period import (
    SpokenPeriod,
    explicit_calendar_query,
    period_range,
)

VN = ZoneInfo("Asia/Ho_Chi_Minh")


def at(day: int, hour: int, zone: ZoneInfo = VN) -> datetime:
    return datetime(2026, 10, day, hour, tzinfo=zone)


# T2
@pytest.mark.parametrize(
    ("period", "start", "end"),
    [
        (SpokenPeriod.MORNING, at(30, 6), at(30, 12)),
        (SpokenPeriod.AFTERNOON, at(30, 12), at(30, 18)),
        (SpokenPeriod.EVENING, at(30, 18), at(31, 0)),
        (SpokenPeriod.TODAY, at(30, 0), at(31, 0)),
        (SpokenPeriod.TOMORROW, at(31, 0), datetime(2026, 11, 1, tzinfo=VN)),
    ],
)
def test_periods_in_user_time(period, start, end) -> None:
    rng = period_range(period, at(30, 9), VN)

    assert (rng.start, rng.end) == (start, end)


def test_day_follows_the_user_zone_not_utc() -> None:
    # 23:30 UTC on the 29th is already 06:30 on the 30th in Vietnam.
    now = datetime(2026, 10, 29, 23, 30, tzinfo=UTC)

    rng = period_range(SpokenPeriod.TODAY, now, VN)

    assert rng.start == at(30, 0)
    assert rng.start.utcoffset().total_seconds() == 7 * 3600


def test_other_zone() -> None:
    tokyo = ZoneInfo("Asia/Tokyo")
    now = datetime(2026, 10, 30, 1, 0, tzinfo=UTC)  # 10:00 in Tokyo

    rng = period_range(SpokenPeriod.AFTERNOON, now, tokyo)

    assert (rng.start, rng.end) == (at(30, 12, tokyo), at(30, 18, tokyo))


def test_now_must_be_aware() -> None:
    with pytest.raises(ValueError):
        period_range(SpokenPeriod.TODAY, datetime(2026, 10, 30), VN)  # noqa: DTZ001 - no time zone on purpose


@pytest.mark.parametrize(
    ("text", "year", "month", "day"),
    [
        ("What is due on December 27?", 2026, 12, 27),
        ("What's due Dec 27th 2026?", 2026, 12, 27),
        ("Show my tasks for 27 December", 2026, 12, 27),
        ("What is due 27th Dec. 2027?", 2027, 12, 27),
        ("What is due on MAY 1st, 2027?", 2027, 5, 1),
        ("What's on my calendar Sept. 2nd?", 2026, 9, 2),
        ("Schedule for 3 March 2027", 2027, 3, 3),
    ],
)
def test_english_month_dates_use_local_midnight(text, year, month, day) -> None:
    query = explicit_calendar_query(text, at(30, 23))
    assert query and query.window and not query.week
    assert query.window.start == datetime(year, month, day, tzinfo=VN)
    assert query.window.end == datetime(year, month, day + 1, tzinfo=VN)


@pytest.mark.parametrize(
    "text",
    [
        "What's due on February 29, 2026?",
        "Show deadlines on 31 April",
        "What's due Dec 27, 26?",
        "What is due May 2027?",
        "What is due on December 27 or December 28?",
        "What is due on December 27 or 28?",
        "Show tasks due 27th–28th December",
        "Schedule for Dec 27 and 28/12",
        "What's due this week and 27 December?",
    ],
)
def test_invalid_or_multiple_dates_need_clarification(text) -> None:
    query = explicit_calendar_query(text, at(30, 23))
    assert query and query.window is None


@pytest.mark.parametrize(
    "text", ["May I see my tasks?", "I may be busy tomorrow", "Lịch máy 2 hôm nay"]
)
def test_may_as_a_verb_or_accented_word_is_not_a_month(text) -> None:
    assert explicit_calendar_query(text, at(30, 9)) is None
