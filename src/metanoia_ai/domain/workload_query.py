"""Interpret capacity questions on the user's clock. Never construct calendar commands."""

import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal

from metanoia_ai.domain.models import TimeRange
from metanoia_ai.domain.name_matching import fold
from metanoia_ai.domain.spoken_period import (
    HOURS,
    SpokenPeriod,
    explicit_calendar_query,
)


@dataclass(frozen=True)
class WorkloadQuery:
    window: TimeRange
    extra_minutes: int = 0
    absence: TimeRange | None = None
    domain: str | None = None
    explain: bool = False


_HOURS = re.compile(
    r"\b(\d{1,4}(?:[.,]\d{1,2})?)\s*(?:tiếng|tieng|giờ|gio|h|hours?|hrs?)\b",
    re.IGNORECASE,
)
_NEW = re.compile(
    r"\b(nhan them|nhan du an|nhan viec|take on|taking on|extra work|new project|fit in|them du an|nhan mot du an|nhan 1 du an)\b"
)
_OFF = re.compile(r"\b(nghi|xin nghi|off|unavailable)\b")
_DIRECT_OFF = re.compile(
    r"\b(?:toi|minh|tui) (?:se |phai |muon )?(?:nghi|ban) (?:buoi )?"
    r"(?:tu \d+(?:h\d*)?|sang|chieu|toi|ngay mai|mai|hom nay|thu|chu nhat|ca ngay|ngay \d+|\d+ \d+)\b"
)
_LOAD = re.compile(
    r"\b(qua tai|khoi luong|tai cong viec|con du suc|du thoi gian|viec nao (?:can |nen )?lam truoc|con (?:bao nhieu|may) gio (?:trong|ranh)|uu tien (?:du an|viec|cong viec)|du an nao (?:nen |can )?(?:lam truoc|uu tien)|workload|overloaded|capacity|prioriti[sz]e|which project first)\b"
)
_WEEKDAY = (
    "thu hai|thu 2|monday",
    "thu ba|thu 3|tuesday",
    "thu tu|thu 4|wednesday",
    "thu nam|thu 5|thursday",
    "thu sau|thu 6|friday",
    "thu bay|thu 7|saturday",
    "chu nhat|sunday",
)
_DOMAINS = {
    "coding": "coding|lap trinh|viet code",
    "design": "design|thiet ke",
    "writing": "writing|viet bai|viet noi dung",
}


_WHY = {
    "tai sao",
    "vi sao",
    "why",
    "giai thich",
    "tai sao ban lai de xuat lich nhu vay",
    "sao lai nhu vay",
}
_NEXT = {"con tuan sau", "tuan sau", "tuan sau thi sao", "what about next week"}
_OFF_FOLLOWUP = re.compile(
    r"(?:(?:buoi )?(?:sang|chieu|toi|morning|afternoon|evening) )?(?:thu (?:hai|ba|tu|nam|sau|bay|[2-7])|chu nhat|hom nay|mai|ngay mai|tomorrow|today|(?:ngay )?\d{1,2} (?:thang )?\d{1,2})(?: tuan (?:nay|sau))?"
)


def _parts(text: str) -> list[SpokenPeriod]:
    # Remove the pronoun "tôi" and preposition "tới" before folding diacritics.
    markers = fold(re.sub(r"\b(?:tôi|tới)\b", "", text.lower()))
    return [
        period
        for period, pattern in (
            (SpokenPeriod.MORNING, r"\b(sang|morning)\b"),
            (SpokenPeriod.AFTERNOON, r"\b(chieu|afternoon)\b"),
            (
                SpokenPeriod.EVENING,
                r"\b(evening|buoi toi|ban toi|nghi toi|toi nay|toi mai)\b",
            ),
        )
        if re.search(pattern, markers)
    ]


# Keep clock punctuation until we have separated times from calendar dates.
_CLOCK = r"(\d{1,2})(?:(?:[:.h]\s*)(\d{2})|\s*(?:giờ|gio|h))?"
_INTERVAL = re.compile(
    r"(?<![\d/:.\-])"
    + _CLOCK
    + r"\s*(?:đến|den|tới|toi|to|[-–])\s*"
    + _CLOCK
    + r"(?![\w/:\-]|\.\d)",
    re.IGNORECASE,
)


def _absence_bounds(text: str, day: datetime) -> tuple[datetime, datetime] | None:
    """Never turn a partial or malformed clock range into an entire day off."""
    parts = _parts(text)
    matches = list(_INTERVAL.finditer(text))
    if len(parts) > 1 or len(matches) > 1:
        return None
    rest = _INTERVAL.sub(" ", text)
    if re.search(
        r"\b(?:am|pm)\b|"
        r"\d+\s*(?:h|giờ|gio|am|pm|phút|phut|minutes?)\b|\d+[:.h]\d+|\b(?:từ|lúc|from|at)\s+\d+",
        rest,
        re.IGNORECASE,
    ):
        return None
    low, high = HOURS[parts[0] if parts else SpokenPeriod.TODAY]
    if not matches:
        return day + timedelta(hours=low), day + timedelta(hours=high)
    h1, m1, h2, m2 = matches[0].groups()
    if not parts and not (m1 and m2) and max(int(h1), int(h2)) <= 12:
        return None  # bare 1–3 could be morning or afternoon
    times = []
    for h, m in ((h1, m1), (h2, m2)):
        hour, minute = int(h), int(m or 0)
        if low >= 12 and 1 <= hour < 12:
            hour += 12
        if hour > 23 or minute > 59:
            return None
        times.append(hour * 60 + minute)
    if not low * 60 <= times[0] < times[1] <= high * 60:
        return None
    return day + timedelta(minutes=times[0]), day + timedelta(minutes=times[1])


def resolve_followup(text: str, previous: str) -> str:
    """Rebuild only explicit follow-ups. Never carry amounts into unrelated turns."""
    if not previous:
        return text
    question = fold(text)
    prior = fold(previous)
    if _HOURS.fullmatch(text.strip(" .?!")) and _NEW.search(prior):
        return _HOURS.sub("", previous) + " " + text
    if question in _NEXT:
        return (
            re.sub(
                r"\b(tuần này|tuần sau|tuan nay|tuan sau|this week|next week)\b",
                "",
                previous,
                flags=re.IGNORECASE,
            )
            + " next week"
        )
    if question in _WHY:
        return previous
    if (_OFF.search(prior) or _DIRECT_OFF.search(prior)) and _OFF_FOLLOWUP.fullmatch(
        question
    ):
        parts = _parts(previous)
        if len(parts) == 1 and not _parts("Nếu nghỉ " + text):
            return f"Nếu nghỉ {parts[0].value} {text}"
        return "Nếu nghỉ " + text
    return text


def workload_query(
    text: str, now: datetime, previous: str = ""
) -> WorkloadQuery | str | None:
    """Return a simulation, a clarification code or None for the regular assistant."""
    explain = fold(text) in _WHY
    text = resolve_followup(text, previous)
    question = fold(text)
    new = bool(_NEW.search(question))
    off = bool(
        (
            _OFF.search(question)
            and re.search(r"\b(neu|anh huong|if|affected|what happens)\b", question)
        )
        or _DIRECT_OFF.search(question)
    )
    if not (new or off or _LOAD.search(question)):
        return None
    first = now.replace(hour=0, minute=0, second=0, microsecond=0)
    monday = first - timedelta(days=now.weekday())
    next_week = bool(re.search(r"\b(tuan sau|next week)\b", question))
    start = monday + timedelta(days=7) if next_week else now
    end = monday + timedelta(days=14 if next_week else 7)
    date_query = explicit_calendar_query(text, now)
    absence = None
    if off:
        weekdays = [
            i
            for i, pattern in enumerate(_WEEKDAY)
            if re.search(rf"\b({pattern})\b", question)
        ]
        today = bool(
            re.search(r"\b(hom nay|today|sang nay|chieu nay|toi nay)\b", question)
        )
        tomorrow = bool(re.search(r"\b(mai|tomorrow)\b", question))
        if date_query and not date_query.window:
            return "date"
        if (
            len(weekdays) + today + tomorrow + bool(date_query and not date_query.week)
            > 1
        ):
            return "date"
        if len(weekdays) == 1:
            day = monday + timedelta(days=weekdays[0] + (7 if next_week else 0))
            if (
                day < first
                and "tuan nay" not in question
                and "this week" not in question
            ):
                day += timedelta(days=7)
        elif date_query and date_query.window and not date_query.week:
            day = date_query.window.start
        elif re.search(r"\b(mai|tomorrow)\b", question):
            day = first + timedelta(days=1)
        elif re.search(r"\b(hom nay|today|sang nay|chieu nay|toi nay)\b", question):
            day = first
        else:
            return "date"
        bounds = _absence_bounds(text, day)
        if bounds is None:
            return "date"
        left, right = bounds
        left = max(now, left)
        if (
            right <= left
            or day < start.replace(hour=0, minute=0, second=0, microsecond=0)
            or day >= monday + timedelta(days=14)
        ):
            return "date"
        if day >= end:
            start, end = end, end + timedelta(days=7)
        absence = TimeRange(left, right)
    elif date_query and not date_query.week:
        if (
            not date_query.window
            or not now < date_query.window.end <= first + timedelta(days=31)
        ):
            return "date"
        end = date_query.window.end
    elif re.search(r"\b(mai|tomorrow)\b", question):
        if next_week:
            return "date"
        end = first + timedelta(days=2)
    elif re.search(r"\b(hom nay|today)\b", question):
        end = first + timedelta(days=1)
    if start >= end:
        return "date"
    minutes = 0
    if new:
        hours = _HOURS.findall(text)
        if len(hours) != 1 or re.search(
            r"(?<!\d)[-−]\s*\d|\d+\s*[-−]\s*\d+\s*(?:giờ|gio|h|tiếng|tieng|hours?)\b|\d+\s*(phut|minutes?)\b",
            question + " " + text.lower(),
        ):
            return "hours"
        minutes = round(Decimal(hours[0].replace(",", ".")) * 60)
        if not 1 <= minutes <= 24 * 60 * 31:
            return "hours"
    domains = [
        name
        for name, pattern in _DOMAINS.items()
        if re.search(rf"\b({pattern})\b", question)
    ]
    return WorkloadQuery(
        TimeRange(start, end),
        minutes,
        absence,
        domains[0] if len(domains) == 1 else None,
        explain,
    )
