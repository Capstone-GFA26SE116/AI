"""FR-22: a spoken part of the day ("chiều nay", "tomorrow") → a time range in the user's zone.

Morning / afternoon / evening mean today. Borders are whole hours of the user's clock.
"""

import re
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from enum import StrEnum
from zoneinfo import ZoneInfo

from metanoia_ai.domain.models import TimeRange
from metanoia_ai.domain.name_matching import fold


class SpokenPeriod(StrEnum):
    """Values the LLM may pick for `schedule_for`."""

    MORNING = "morning"
    AFTERNOON = "afternoon"
    EVENING = "evening"
    TODAY = "today"
    TOMORROW = "tomorrow"


# [start hour, end hour) of today; 24 = midnight at the end of the day.
HOURS = {
    SpokenPeriod.MORNING: (6, 12),
    SpokenPeriod.AFTERNOON: (12, 18),
    SpokenPeriod.EVENING: (18, 24),
    SpokenPeriod.TODAY: (0, 24),
}


def _at(day: datetime, hour: int, time_zone: ZoneInfo) -> datetime:
    """`hour`:00 of that day in the user's zone (24 → 00:00 of the next day)."""
    start = datetime.combine(day.date(), time(0), tzinfo=time_zone)
    return start + timedelta(hours=hour)


def period_range(period: SpokenPeriod, now: datetime, time_zone: ZoneInfo) -> TimeRange:
    """The range of the spoken period, by the user's calendar day."""
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    today = now.astimezone(time_zone)
    if period is SpokenPeriod.TOMORROW:
        return TimeRange(_at(today, 24, time_zone), _at(today, 48, time_zone))
    first, last = HOURS[period]
    return TimeRange(_at(today, first, time_zone), _at(today, last, time_zone))


@dataclass(frozen=True)
class CalendarQuery:
    """An explicit range, or a recognized date expression that needs clarification."""

    window: TimeRange | None
    week: bool = False


# Keep slash dates and ISO dates before accent and punctuation normalization.
_NUMERIC_DATE = re.compile(
    r"(?<![\d/\-])(?:(\d{4})-(\d{1,2})-(\d{1,2})|(\d{1,2})\s*/\s*(\d{1,2})(?:\s*/\s*(\d{2,4}))?)(?![\d/\-])"
)
_SPOKEN_DATE = re.compile(r"\b(?:ngay )?(\d{1,2}) thang (\d{1,2})(?: nam (\d{2,4}))?\b")
_WEEK = re.compile(r"\b(tuan nay|tuan sau|this week|next week)\b")
_UNCLEAR_DATE = re.compile(
    r"\b(?:ngay \d+|thang \d+|tuan \d+|tuan truoc|ngay kia|ngay mot|hom qua|"
    r"thu (?:hai|ba|tu|nam|sau|bay|[2-7])|chu nhat|"
    r"monday|tuesday|wednesday|thursday|friday|saturday|sunday|yesterday|last week|"
    r"next month|this month|thang nay|thang sau)\b"
)


def explicit_calendar_query(text: str, now: datetime) -> CalendarQuery | None:
    """Read explicit dates and Monday-based weeks on the user's local clock."""
    normalized = fold(text)
    dates = []
    for match in _NUMERIC_DATE.finditer(text):
        year, month, day, slash_day, slash_month, slash_year = match.groups()
        dates.append((day or slash_day, month or slash_month, year or slash_year))
    dates.extend(match.groups() for match in _SPOKEN_DATE.finditer(normalized))
    weeks = _WEEK.findall(normalized)
    if len(dates) + len(weeks) > 1:
        return CalendarQuery(None)
    if dates:
        day, month, year = dates[0]
        try:
            if year and len(year) != 4:
                return CalendarQuery(None)
            start = date(int(year) if year else now.year, int(month), int(day))
        except ValueError:
            return CalendarQuery(None)
        length = 1
    elif weeks:
        start = now.date() - timedelta(days=now.weekday())
        if weeks[0] in {"tuan sau", "next week"}:
            start += timedelta(days=7)
        length = 7
    else:
        return CalendarQuery(None) if _UNCLEAR_DATE.search(normalized) else None
    try:
        return CalendarQuery(
            TimeRange(
                datetime.combine(start, time.min, tzinfo=now.tzinfo),
                datetime.combine(
                    start + timedelta(days=length), time.min, tzinfo=now.tzinfo
                ),
            ),
            week=length == 7,
        )
    except OverflowError:
        return CalendarQuery(None)
