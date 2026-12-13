"""Interpret a whole-day availability request in the user's calendar."""

import re
import unicodedata
from datetime import date, timedelta

_REQUEST = re.compile(
    r"^(?:(?:tôi|tui|mình|em)\s+)?(?:bận (?:cả )?ngày\s+(?P<after>\S+)|"
    r"ngày\s+(?P<before>\S+)\s+(?:(?:tôi|tui|mình|em)\s+)?bận\b)",
    re.IGNORECASE,
)


def busy_day_value(text: str) -> str | None:
    match = _REQUEST.match(" ".join(unicodedata.normalize("NFC", text).split()))
    return (match["after"] or match["before"]) if match else None


def parse_day(value: str, current_year: int) -> date | None:
    value = value.strip(" .,!?")
    short = re.fullmatch(r"(\d{1,2})/(\d{1,2})(?:/(\d{4}))?", value)
    try:
        if short:
            day, month, year = short.groups()
            return date(int(year or current_year), int(month), int(day))
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
            return date.fromisoformat(value)
    except ValueError:
        pass
    return None


def parse_busy_day(value: str, today: date, window_days: int) -> date | None:
    clean = value.strip(" .,!?")
    if re.fullmatch(r"\d{1,2}", clean):
        day = int(clean)
        for offset in range(window_days):
            candidate = today + timedelta(days=offset)
            if candidate.day == day:
                return candidate
        return None
    return parse_day(clean, today.year)
