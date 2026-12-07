"""Read explicit Vietnamese calendar commands without a model round trip."""

import re
from dataclasses import replace
from datetime import datetime, time, timedelta

from metanoia_ai.domain.assistant_tools import ToolChoice, ToolName
from metanoia_ai.domain.spoken_period import explicit_calendar_query

# Match the original text so that accents and capitalization in the title survive.
_APPOINTMENT_VERB = r"(?:thêm|tạo)\s+(?:cuộc hẹn|lịch(?:\s+hẹn)?)"
_RELATIVE_DAY = r"ngày mai|hôm nay|(?:sáng|chiều|tối)\s+nay|mai"
_EXPLICIT_DAY = (
    r"ngày\s+\d{1,2}\s+tháng\s+\d{1,2}(?:\s+năm\s+\d{4})?"
    r"|(?:ngày\s+)?\d{1,2}/\d{1,2}(?:/\d{4})?"
)
_DAY = rf"{_RELATIVE_DAY}|{_EXPLICIT_DAY}"
_ADD = re.compile(
    rf"{_APPOINTMENT_VERB}\s+(?P<title>.+?)\s+(?P<day>{_DAY})"
    r"\s*,?\s*(?:từ\s+)?(?P<hours>.+?)[.?!]?",
    re.IGNORECASE,
)
_ADD_DAY_FIRST = re.compile(
    rf"(?P<day>{_DAY})\s*,?\s+{_APPOINTMENT_VERB}\s+"
    r"(?P<title>.+?)\s*,?\s+từ\s+(?P<hours>.+?)[.?!]?",
    re.IGNORECASE,
)
_ADD_DAY_LAST = re.compile(
    rf"{_APPOINTMENT_VERB}\s+(?P<title>.+?)\s*,?\s+từ\s+"
    rf"(?P<hours>.+?)\s*,?\s+(?P<day>{_DAY})[.?!]?",
    re.IGNORECASE,
)
_INSERT = re.compile(
    rf"chèn việc gấp\s+(?P<title>.+?)\s+(?P<day>{_EXPLICIT_DAY})"
    r"\s*,?\s*(?:từ\s+)?(?P<hours>.+?)[.?!]?",
    re.IGNORECASE,
)
# Speech recognition may insert a period between a whole hour and its day part.
_CLOCK = (
    r"(\d{1,2})(?:(?::|\.|h)\s*(\d{2})|\s*(?:giờ|h))?"
    r"(?:\s*\.?\s*(sáng|chiều|tối))?"
)
_RANGE = re.compile(_CLOCK + r"\s*(?:đến|tới|[-–])\s*" + _CLOCK, re.IGNORECASE)


def _clock(hour: str, minute: str | None, part: str | None) -> time | None:
    h, m = int(hour), int(minute or 0)
    if h > 23 or m > 59 or (part and not 1 <= h <= 12):
        return None
    if part:
        h = h % 12 + (12 if part.lower() in {"chiều", "tối"} else 0)
    return time(h, m)


def spoken_appointment(text: str, now: datetime) -> ToolChoice | None:
    text = text.strip()
    command = (
        _ADD_DAY_LAST.fullmatch(text)
        or _ADD.fullmatch(text)
        or _ADD_DAY_FIRST.fullmatch(text)
    )
    if command is None:
        return None
    title = command["title"].strip(' ,:"“”')
    if not title or len(title) > 200:
        return None
    day_words = command["day"].lower().split()
    if re.fullmatch(_RELATIVE_DAY, command["day"], re.IGNORECASE):
        day = now.date() + timedelta(days=day_words[-1] == "mai")
    else:
        explicit = explicit_calendar_query(command["day"], now)
        day = explicit.window.start.date() if explicit and explicit.window else None
    default_part = day_words[0] if day_words[0] in {"sáng", "chiều", "tối"} else None
    choice = ToolChoice(ToolName.ADD_APPOINTMENT, 1.0, name=title, appointment_date=day)
    return _with_hours(choice, command["hours"], default_part=default_part)


def spoken_urgent_block(text: str, now: datetime) -> ToolChoice | None:
    command = _INSERT.fullmatch(text.strip())
    if command is None:
        return None
    title = command["title"].strip(' ,:"“”')
    if not title or len(title) > 200:
        return None
    date_query = explicit_calendar_query(command["day"], now)
    day = date_query.window.start.date() if date_query and date_query.window else None
    choice = ToolChoice(ToolName.INSERT_BLOCK, 1.0, name=title, appointment_date=day)
    return _with_hours(choice, command["hours"]) or choice


def _with_hours(
    choice: ToolChoice, text: str, *, default_part: str | None = None
) -> ToolChoice | None:
    hours = _RANGE.fullmatch(text.strip())
    if hours is None:
        return None  # Let the normal router interpret other phrasing.
    h1, m1, part1, h2, m2, part2 = hours.groups()
    # A trailing "sáng" qualifies the whole range, as in "7h tới 09.00 sáng".
    start = _clock(
        h1, m1, part1 or ((part2 or default_part) if int(h1) <= 12 else None)
    )
    end = _clock(h2, m2, part2 or ((part1 or default_part) if int(h2) <= 12 else None))
    if not (
        part1
        or part2
        or default_part
        or (m1 is not None and m2 is not None)
        or int(h1) > 12
        or int(h2) > 12
    ):
        return choice
    return replace(choice, start_time=start, end_time=end)
