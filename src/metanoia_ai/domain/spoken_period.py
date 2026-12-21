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
# Match original words, not accent-folded Vietnamese ("mấy" would become "may").
_MONTHS = {
    alias: number
    for number, name in enumerate(
        [
            "january",
            "february",
            "march",
            "april",
            "may",
            "june",
            "july",
            "august",
            "september",
            "october",
            "november",
            "december",
        ],
        start=1,
    )
    for alias in (name, name[:3])
}
_MONTHS["sept"] = 9
_MONTH = "|".join(_MONTHS)
_ENGLISH_DATE = re.compile(
    rf"\b(?:({_MONTH})\.?\s+(\d+)(?:st|nd|rd|th)?"
    rf"|(\d+)(?:st|nd|rd|th)?\s+({_MONTH})\.?)"
    r"(?:(?:,\s*|\s+)(\d{2,4})(?!:\d))?\b",
    re.IGNORECASE | re.ASCII,
)
_DAY_SEPARATOR = r"\s*(?:or|and|to|[-–])\s*"
_ANOTHER_DAY = r"\d{1,2}(?:st|nd|rd|th)?"
_NEXT_DAY = re.compile(rf"{_DAY_SEPARATOR}{_ANOTHER_DAY}\b", re.IGNORECASE)
_PREVIOUS_DAY = re.compile(rf"\b{_ANOTHER_DAY}{_DAY_SEPARATOR}$", re.IGNORECASE)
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
    for match in _ENGLISH_DATE.finditer(text):
        month, day, day_first, month_last, year = match.groups()
        if (day and _NEXT_DAY.match(text, match.end())) or (
            day_first and _PREVIOUS_DAY.search(text, 0, match.start())
        ):
            return CalendarQuery(None)  # "December 27 or 28", "27–28 December"
        dates.append((day or day_first, _MONTHS[(month or month_last).lower()], year))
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


def agenda_query(text: str, now: datetime, zone: ZoneInfo) -> CalendarQuery | None:
    """Refine read-only date queries with a day part. Leave action parsing alone."""
    local = now.astimezone(zone)
    query = explicit_calendar_query(text, local)
    normalized = fold(text)
    tomorrow = re.search(r"\b(?:mai|tomorrow)\b", normalized)
    today = re.search(r"\b(?:hom nay|today)\b", normalized)
    if today and tomorrow:
        return CalendarQuery(None)
    if query is None and not tomorrow:
        return None  # today and its parts are already handled by period_range
    if query is not None and query.window is None:
        return query
    relative_day = local.date() + timedelta(days=int(bool(tomorrow)))
    if (
        query
        and query.window
        and (today or tomorrow)
        and (query.week or query.window.start.date() != relative_day)
    ):
        return CalendarQuery(None)
    # In Vietnamese "tôi" (I) and "tới" (until) both fold to "toi" (evening).
    markers = fold(re.sub(r"\b(?:tôi|tới)\b", "", text.lower()))
    parts = [
        period
        for period, pattern in (
            (SpokenPeriod.MORNING, r"\b(?:sang|morning)\b"),
            (SpokenPeriod.AFTERNOON, r"\b(?:chieu|afternoon)\b"),
            (
                SpokenPeriod.EVENING,
                r"\b(?:buoi toi|evening|toi (?:(?:ngay )?mai|ngay \d+|\d+))\b",
            ),
        )
        if re.search(pattern, markers)
    ]
    if not parts:
        return query
    if len(parts) > 1 or (query and query.week):
        return CalendarQuery(None)
    day = query.window.start if query and query.window else local + timedelta(days=1)
    return CalendarQuery(period_range(parts[0], day, zone))
