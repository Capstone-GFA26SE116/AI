"""FR-22 replies read aloud by the 3D character, from fixed templates (vi / en). No LLM.

Every reply is at most 60 words (AC5): long lists are cut ("and N more"), long names
are shortened. Times read like speech ("9 giờ 30", "9:30 am"), never ISO; no "task(s)".
Templates are checked for internal names before the user's own names are filled in.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from enum import StrEnum
from zoneinfo import ZoneInfo

from metanoia_ai.domain.agenda import AgendaContext, DeadlineEntry
from metanoia_ai.domain.assistant_tools import SmalltalkKind, ToolName
from metanoia_ai.domain.briefing_text import duration
from metanoia_ai.domain.forbidden_terms import InternalNameError, has_internal_name
from metanoia_ai.domain.models import Language, TimeRange
from metanoia_ai.domain.reshuffle import Choice, Why
from metanoia_ai.domain.spoken_period import HOURS, SpokenPeriod

MAX_WORDS = 60
MAX_NAME_WORDS = 6  # a spoken name longer than this is cut with "…"
SCHEDULE_ITEMS = 4  # read at most this many lines (3–5 in the plan)
AT_RISK_ITEMS = 2
TOP_ITEMS = 3
PROJECT_ITEMS = 5
OPTION_ITEMS = 3
PENDING_ITEMS = 2
NOTICE_ITEMS = 2
MILESTONE_ITEMS = 2
MOVED_ITEMS = 2
SIMILAR_SLOWER_RATIO = 1.1  # below this, "took X times the plan" is not worth saying
# Field and tool names that must never be read aloud, on top of the shared ones.
FORBIDDEN_WORDS = (
    "score",
    "elapsed",
    "overrun",
    "progress_percent",
    "ai_call",
    *(t.value for t in ToolName),
)
MONTHS = (
    "Jan",
    "Feb",
    "Mar",
    "Apr",
    "May",
    "Jun",
    "Jul",
    "Aug",
    "Sep",
    "Oct",
    "Nov",
    "Dec",
)


class Emotion(StrEnum):
    """How the 3D character looks while reading the reply. Sent in the API."""

    NEUTRAL = "neutral"
    HAPPY = "happy"
    THINKING = "thinking"
    SAD = "sad"


@dataclass(frozen=True)
class TimedLine:
    """A schedule item or a deadline: what and when."""

    title: str
    at: datetime
    all_day: bool = False
    due: datetime | None = None


def word_count(text: str) -> int:
    return len(text.split())


def _say(template: str, **values: object) -> str:
    """Check the template, then fill in numbers and the user's own names."""
    if has_internal_name(template, FORBIDDEN_WORDS):
        raise InternalNameError("assistant text shows an internal name")
    text = template.format(**values)
    if word_count(text) > MAX_WORDS:
        raise ValueError(f"reply is longer than {MAX_WORDS} words")
    return text


def short_name(name: str) -> str:
    """At most MAX_NAME_WORDS words, so a list of names stays speakable."""
    words = name.split()
    if len(words) <= MAX_NAME_WORDS:
        return " ".join(words)
    return " ".join(words[:MAX_NAME_WORDS]) + "…"


def _count(n: int, noun_vi: str, noun_en: str, lang: Language) -> str:
    """ "3 việc" / "1 task", "3 tasks"."""
    if lang is Language.VI:
        return f"{n} {noun_vi}"
    return f"{n} {noun_en}" if n == 1 else f"{n} {noun_en}s"


def _join(parts: Sequence[str], lang: Language) -> str:
    """ "a, b và c" / "a, b and c". Parts are used as given (shorten names first)."""
    if len(parts) <= 1:
        return "".join(parts)
    last = " và " if lang is Language.VI else " and "
    return ", ".join(parts[:-1]) + last + parts[-1]


def _more(left: int, noun_vi: str, noun_en: str, lang: Language) -> str:
    """ ", và còn 2 việc khác" / ", and 2 more tasks"; empty when nothing is left."""
    if left <= 0:
        return ""
    if lang is Language.VI:
        return f", và còn {left} {noun_vi} khác"
    return f", and {left} more {noun_en if left == 1 else noun_en + 's'}"


def spoken_time(moment: datetime, lang: Language) -> str:
    """ "9 giờ 30" / "14 giờ"; "9:30 am" / "2 pm". `moment` already in the user's zone."""
    hour, minute = moment.hour, moment.minute
    if lang is Language.VI:
        return f"{hour} giờ" + (f" {minute}" if minute else "")
    suffix = "am" if hour < 12 else "pm"
    hour12 = hour % 12 or 12
    return f"{hour12}:{minute:02d} {suffix}" if minute else f"{hour12} {suffix}"


def spoken_day(moment: datetime, now: datetime, lang: Language) -> str:
    """ "hôm nay" / "ngày mai" / "ngày 3/11"; "today" / "tomorrow" / "on Nov 3".

    Both datetimes already in the user's zone.
    """
    days = (moment.date() - now.date()).days
    vi = lang is Language.VI
    if days == 0:
        return "hôm nay" if vi else "today"
    if days == 1:
        return "ngày mai" if vi else "tomorrow"
    if vi:
        return f"ngày {moment.day}/{moment.month}"
    return f"on {MONTHS[moment.month - 1]} {moment.day}"


# --- the read tools ---


def today_briefing_text(
    scheduled: int, top_titles: Sequence[str], at_risk: int, lang: Language
) -> str:
    """FR-12 in one breath: how many items today, what to do first, how many at risk."""
    vi = lang is Language.VI
    if scheduled:
        template = (
            "Hôm nay bạn có {items} trên lịch."
            if vi
            else "You have {items} on your calendar today."
        )
    else:
        template = (
            "Hôm nay lịch của bạn còn trống." if vi else "Your calendar is free today."
        )
    if top_titles:
        template += " Nên làm trước: {top}." if vi else " Start with {top}."
    elif not scheduled:
        template += (
            " Bạn chưa có việc nào cần làm." if vi else " You have no open tasks."
        )
    if at_risk:
        template += (
            " Có {risk} có nguy cơ trễ hạn." if vi else " {risk} may miss the deadline."
        )
    return _say(
        template,
        items=_count(scheduled, "việc", "item", lang),
        top=_join([short_name(t) for t in top_titles[:TOP_ITEMS]], lang),
        risk=_count(at_risk, "việc", "task", lang),
    )


def at_risk_text(
    items: Sequence[TimedLine], now: datetime, zone: ZoneInfo, lang: Language
) -> str:
    """At most 2 names with their deadlines, then "and N more"."""
    vi = lang is Language.VI
    if not items:
        return _say(
            "Hiện không có việc nào có nguy cơ trễ hạn."
            if vi
            else "No task is at risk of missing its deadline right now."
        )
    now = now.astimezone(zone)
    parts = []
    for item in items[:AT_RISK_ITEMS]:
        at = item.at.astimezone(zone)
        when = f"{spoken_time(at, lang)} {spoken_day(at, now, lang)}"
        parts.append(f"{short_name(item.title)} ({'hạn' if vi else 'due'} {when})")
    template = (
        "Có {n} có nguy cơ trễ hạn: {items}{more}."
        if vi
        else "{n} may miss the deadline: {items}{more}."
    )
    return _say(
        template,
        n=_count(len(items), "việc", "task", lang),
        items=_join(parts, lang),
        more=_more(len(items) - AT_RISK_ITEMS, "việc", "task", lang),
    )


PERIOD_NAMES = {
    SpokenPeriod.MORNING: ("Sáng nay", "This morning"),
    SpokenPeriod.AFTERNOON: ("Chiều nay", "This afternoon"),
    SpokenPeriod.EVENING: ("Tối nay", "This evening"),
    SpokenPeriod.TODAY: ("Hôm nay", "Today"),
    SpokenPeriod.TOMORROW: ("Ngày mai", "Tomorrow"),
}


def _period_label(
    period: SpokenPeriod,
    zone: ZoneInfo,
    lang: Language,
    date_window: TimeRange | None,
    week: bool,
) -> str:
    vi = lang is Language.VI
    when = PERIOD_NAMES[period][0 if vi else 1]
    if date_window is not None:
        start = date_window.start.astimezone(zone)
        first = start.date()
        for part, (hour, _) in HOURS.items():
            if not week and part is not SpokenPeriod.TODAY and start.hour == hour:
                return (
                    f"{PERIOD_NAMES[part][0].removesuffix(' nay')} ngày {first:%d/%m/%Y}"
                    if vi
                    else f"On {first:%b %d, %Y} in the {part.value}"
                )
        last = (date_window.end.astimezone(zone) - timedelta(days=1)).date()
        when = (
            (
                f"Tuần {first:%d/%m}–{last:%d/%m/%Y}"
                if vi
                else f"The week {first:%b %d}–{last:%b %d, %Y}"
            )
            if week
            else (f"Ngày {first:%d/%m/%Y}" if vi else f"On {first:%b %d, %Y}")
        )
    return when


def schedule_text(
    period: SpokenPeriod,
    items: Sequence[TimedLine],
    zone: ZoneInfo,
    lang: Language,
    *,
    date_window: TimeRange | None = None,
    week: bool = False,
) -> str:
    """The first items of the period with their start time, then "and N more"."""
    vi = lang is Language.VI
    when = _period_label(period, zone, lang, date_window, week)
    if not items:
        template = (
            "{when} bạn chưa có lịch nào."
            if vi
            else "{when} you have nothing scheduled."
        )
        return _say(template, when=when)
    lines = [
        " ".join(
            filter(
                None,
                (
                    f"{i.at.astimezone(zone):%d/%m}" if week else "",
                    ("cả ngày" if vi else "all day")
                    if i.all_day
                    else spoken_time(i.at.astimezone(zone), lang),
                    short_name(i.title),
                ),
            )
        )
        for i in items[:SCHEDULE_ITEMS]
    ]
    template = (
        "{when} bạn có {n}: {lines}{more}."
        if vi
        else "{when} you have {n}: {lines}{more}."
    )
    return _say(
        template,
        when=when,
        n=_count(len(items), "việc", "item", lang),
        lines=_join(lines, lang),
        more=_more(len(items) - SCHEDULE_ITEMS, "việc", "item", lang),
    )


def _calendar_line(item: TimedLine, week: bool, lang: Language) -> str:
    vi = lang is Language.VI
    day = f"{item.at:%d/%m} " if week else ""
    at = ("cả ngày" if vi else "all day") if item.all_day else f"{item.at:%H:%M}"
    line = f"{day}{at} {short_name(item.title)}"
    if item.due:
        due = item.due.strftime("%d/%m %H:%M" if week else "%H:%M")
        line += f" ({'hạn' if vi else 'due'} {due})"
    return line


def _deadline_line(task: DeadlineEntry, week: bool, lang: Language) -> str:
    vi = lang is Language.VI
    group = ("nhóm " if vi else "team ") if task.is_group else ""
    project = short_name(task.project_name)
    time = task.deadline.strftime("%d/%m %H:%M" if week else "%H:%M")
    return (
        f"{'Hạn' if vi else 'Due'} {time} {short_name(task.title)} ({group}{project})"
    )


def _shared_deadline(
    tasks: Sequence[DeadlineEntry],
    when: str,
    lang: Language,
    week: bool,
    deadlines_only: bool,
) -> str:
    """Read one common deadline and project once, leaving space for task names."""
    vi = lang is Language.VI
    first = tasks[0]
    if vi:
        source = "nhóm" if first.is_group else "dự án"
        template = (
            "{when} bạn có {n} đến hạn lúc {at} trong {project}."
            if deadlines_only
            else "{when} bạn chưa có lịch theo giờ, nhưng có {n} đến hạn lúc {at} trong {project}."
        )
    else:
        source = "team" if first.is_group else "project"
        template = (
            "{when} you have {n} due at {at} for {project}."
            if deadlines_only
            else "{when} you have nothing scheduled, but {n} due at {at} for {project}."
        )
    at = first.deadline.strftime("%H:%M %d/%m" if week else "%H:%M")
    names = [short_name(t.title) for t in tasks[:SCHEDULE_ITEMS]]
    return _say(
        template + " {names}{more}.",
        when=when,
        n=_count(len(tasks), "việc", "task", lang),
        at=at,
        project=f"{source} {short_name(first.project_name)}",
        names=_join(names, lang),
        more=_more(len(tasks) - len(names), "việc", "task", lang),
    )


def agenda_text(
    context: AgendaContext,
    period: SpokenPeriod,
    lang: Language,
    *,
    explicit: bool,
    week: bool,
    deadlines_only: bool,
) -> str:
    """Summarize calendar time and due work, mentioning each deadline once."""
    zone, calendar = context.zone, context.calendar
    date_window = context.window if explicit else None
    when = _period_label(period, zone, lang, date_window, week)
    vi = lang is Language.VI
    lines = []
    separate = context.deadlines
    if not deadlines_only:
        linked, separate = context.split_deadlines()
        for index, item in enumerate(calendar.items):
            task = linked.get(index)
            lines.append(
                TimedLine(item.title, item.start, due=task.deadline if task else None)
            )
        for event in calendar.all_day_events:
            first = max(event.start, context.window.start).astimezone(zone)
            lines.append(TimedLine(event.title, first, all_day=True))
        lines.sort(key=lambda line: line.at)

    if not context.deadlines:
        if deadlines_only:
            return _say(
                "{when} bạn không có việc nào đến hạn."
                if vi
                else "{when} you have no tasks due.",
                when=when,
            )
        if not lines and calendar.has_pending_proposal:
            return _say(
                "{when} bạn chỉ có lịch đề xuất đang chờ duyệt."
                if vi
                else "{when} you only have a proposed schedule awaiting approval.",
                when=when,
            )
        return schedule_text(
            period, lines, zone, lang, date_window=date_window, week=week
        )

    if (
        not lines
        and len({(d.is_group, d.project_id, d.deadline) for d in separate}) == 1
    ):
        return _shared_deadline(separate, when, lang, week, deadlines_only)

    if deadlines_only:
        template = (
            "{when} bạn có {due} đến hạn." if vi else "{when} you have {due} due."
        )
    elif lines:
        template = (
            "{when} bạn có {count} trên lịch và {due} đến hạn."
            if vi
            else "{when} you have {count} scheduled and {due} due."
        )
    else:
        template = (
            "{when} bạn chưa có lịch theo giờ, nhưng có {due} đến hạn."
            if vi
            else "{when} you have nothing scheduled, but {due} due."
        )
    summary = _say(
        template,
        when=when,
        count=_count(len(lines), "mục", "item", lang),
        due=_count(len(context.deadlines), "việc", "task", lang),
    )
    # Give both lists space on a short voice turn, preserving the full counts.
    examples = []
    for i in range(SCHEDULE_ITEMS):
        if i < len(separate):
            examples.append(_deadline_line(separate[i], week, lang))
        if i < len(lines):
            examples.append(_calendar_line(lines[i], week, lang))
    examples = examples[:SCHEDULE_ITEMS]
    while examples:
        more = len(separate) + len(lines) - len(examples)
        tail = _more(more, "mục", "item", lang)
        details = ". ".join(examples) + tail + "."
        if word_count(summary) + word_count(details) <= MAX_WORDS:
            return _say("{summary} {details}", summary=summary, details=details)
        examples.pop()
    return summary


def running_timer_text(
    title: str | None, elapsed_minutes: int, overrun: bool, lang: Language
) -> str:
    """`title` None: no timer is running."""
    vi = lang is Language.VI
    if title is None:
        return _say(
            "Hiện bạn không bấm giờ việc nào."
            if vi
            else "You are not timing any task right now."
        )
    template = (
        "Bạn đang bấm giờ cho {title}, được {spent} rồi."
        if vi
        else "You are timing {title}, {spent} so far."
    )
    if overrun:
        template += (
            " Việc này đã vượt thời gian dự kiến."
            if vi
            else " It has gone past the planned time."
        )
    return _say(
        template, title=short_name(title), spent=duration(max(elapsed_minutes, 1), lang)
    )


def estimation_habits_text(insights: Sequence[str], lang: Language) -> str:
    """FR-20 insight sentences (already checked there), at most 2."""
    if not insights:
        return not_enough_data_text(lang)
    return _say("{text}", text=" ".join(insights[:2]))


def _hour(hour: int, lang: Language) -> str:
    hour %= 24
    if lang is Language.VI:
        return f"{hour} giờ"
    return f"{hour % 12 or 12} {'am' if hour < 12 else 'pm'}"


def productive_hours_text(ranges: Sequence[tuple[int, int]], lang: Language) -> str:
    """Up to 2 [start hour, end hour) ranges from FR-18."""
    vi = lang is Language.VI
    if not ranges:
        return not_enough_data_text(lang)
    parts = [
        f"{_hour(start, lang)} {'đến' if vi else 'to'} {_hour(end, lang)}"
        for start, end in ranges[:2]
    ]
    template = (
        "Bạn thường làm việc tốt nhất khoảng {parts}."
        if vi
        else "You usually work best around {parts}."
    )
    return _say(template, parts=_join(parts, lang))


def similar_task_text(
    title: str,
    count: int,
    typical_minutes: int | None,
    average_ratio: float | None,
    lang: Language,
) -> str:
    """FR-09 summary for one task: how long similar past tasks took."""
    vi = lang is Language.VI
    if count == 0 or typical_minutes is None:
        template = (
            "Mình chưa thấy việc nào giống {title} trước đây."
            if vi
            else "I have not seen any task like {title} before."
        )
        return _say(template, title=short_name(title))
    template = (
        "Có {n} giống {title} trước đây, thường mất {spent}."
        if vi
        else "{n} in the past were like {title}; they usually took {spent}."
    )
    times = ""
    if average_ratio is not None and average_ratio >= SIMILAR_SLOWER_RATIO:
        value = Decimal(str(average_ratio)).quantize(Decimal("0.1"), ROUND_HALF_UP)
        times = f"{value}".replace(".", ",") if vi else f"{value}"
        template += (
            " Thường lâu gấp {times} lần dự kiến."
            if vi
            else " That is about {times} times the plan."
        )
    return _say(
        template,
        n=_count(count, "việc", "task", lang),
        title=short_name(title),
        spent=duration(typical_minutes, lang),
        times=times,
    )


def project_progress_text(
    name: str,
    done: int,
    total: int,
    percent: float,
    deadline: datetime | None,
    now: datetime,
    zone: ZoneInfo,
    lang: Language,
) -> str:
    """Tasks done / total and the project deadline (a local date), if any."""
    vi = lang is Language.VI
    if total == 0:
        template = (
            "Dự án {name} chưa có việc nào."
            if vi
            else "Project {name} has no tasks yet."
        )
        return _say(template, name=short_name(name))
    template = (
        "Dự án {name} đã xong {done}/{total} việc, khoảng {p}%."
        if vi
        else "Project {name}: {done} of {total} tasks done, about {p}%."
    )
    day = ""
    if deadline is not None:
        day = spoken_day(deadline.astimezone(zone), now.astimezone(zone), lang)
        template += " Hạn là {day}." if vi else " It is due {day}."
    p = int(Decimal(str(percent)).quantize(Decimal(1), ROUND_HALF_UP))
    return _say(template, name=short_name(name), done=done, total=total, p=p, day=day)


def list_projects_text(names: Sequence[str], lang: Language) -> str:
    """At most 5 active project names, then "and N more"."""
    vi = lang is Language.VI
    if not names:
        return _say(
            "Bạn chưa có dự án nào đang làm." if vi else "You have no active projects."
        )
    template = (
        "Bạn đang làm {n}: {names}{more}." if vi else "You have {n}: {names}{more}."
    )
    return _say(
        template,
        n=_count(len(names), "dự án", "active project", lang),
        names=_join([short_name(n) for n in names[:PROJECT_ITEMS]], lang),
        more=_more(len(names) - PROJECT_ITEMS, "dự án", "project", lang),
    )


def ai_quota_text(left: int | None, lang: Language) -> str:
    """`left` None: the plan has no limit."""
    vi = lang is Language.VI
    if left is None:
        return _say(
            "Gói của bạn dùng AI không giới hạn."
            if vi
            else "Your plan has unlimited AI use."
        )
    template = (
        "Bạn còn {left} lượt dùng AI trong kỳ này."
        if vi
        else "You have {left} AI uses left this period."
    )
    return _say(template, left=max(left, 0))


def pending_confirmations_text(
    sessions: Sequence[tuple[str, int]], lang: Language
) -> str:
    """Timer sessions the system stopped: (task title, recorded minutes), at most 2.

    Phase 1 only reads: the user confirms on the screen (W4-06).
    """
    vi = lang is Language.VI
    if not sessions:
        return _say(
            "Không có phiên bấm giờ nào cần bạn xác nhận."
            if vi
            else "No timer session is waiting for you to confirm."
        )
    parts = [
        f"{short_name(title)} ({duration(max(minutes, 1), lang)})"
        for title, minutes in sessions[:PENDING_ITEMS]
    ]
    template = (
        "Có {n} cần bạn xác nhận: {items}{more}. Bạn xác nhận trên màn hình nhé."
        if vi
        else "{n} need your confirmation: {items}{more}. Please confirm on the screen."
    )
    return _say(
        template,
        n=_count(len(sessions), "phiên bấm giờ", "timer session", lang),
        items=_join(parts, lang),
        more=_more(len(sessions) - PENDING_ITEMS, "phiên", "session", lang),
    )


def unread_notifications_text(titles: Sequence[str], lang: Language) -> str:
    """How many unread notifications, and the newest 2 titles."""
    vi = lang is Language.VI
    if not titles:
        return _say(
            "Bạn không có thông báo mới." if vi else "You have no new notifications."
        )
    template = "Bạn có {n}: {items}{more}." if vi else "You have {n}: {items}{more}."
    return _say(
        template,
        n=_count(len(titles), "thông báo mới", "new notification", lang),
        items=_join([short_name(t) for t in titles[:NOTICE_ITEMS]], lang),
        more=_more(len(titles) - NOTICE_ITEMS, "thông báo", "notification", lang),
    )


def pending_proposal_text(
    slot_starts: Sequence[datetime] | None,
    is_feasible: bool,
    missing_minutes: int | None,
    now: datetime,
    zone: ZoneInfo,
    lang: Language,
) -> str:
    """`slot_starts` None: no proposal is waiting. Approving stays on the screen."""
    vi = lang is Language.VI
    if slot_starts is None:
        return _say(
            "Bạn không có lịch đề xuất nào đang chờ duyệt."
            if vi
            else "You have no schedule proposal waiting for approval."
        )
    first = ""
    if slot_starts:
        start = min(slot_starts).astimezone(zone)
        first = f"{spoken_time(start, lang)} {spoken_day(start, now.astimezone(zone), lang)}"
        template = (
            "Có lịch đề xuất {n} đang chờ duyệt, bắt đầu lúc {first}."
            if vi
            else "A proposed schedule with {n} is waiting, starting at {first}."
        )
    else:
        template = (
            "Có lịch đề xuất đang chờ duyệt."
            if vi
            else "A proposed schedule is waiting."
        )
    missing = ""
    if not is_feasible:
        if missing_minutes:
            missing = duration(missing_minutes, lang)
            template += (
                " Lịch này còn thiếu {missing} để kịp mọi hạn chót."
                if vi
                else " It is still {missing} short of meeting every deadline."
            )
        else:
            template += (
                " Lịch này chưa kịp mọi hạn chót."
                if vi
                else " It does not meet every deadline yet."
            )
    template += (
        " Bạn duyệt trên màn hình nhé." if vi else " You can approve it on the screen."
    )
    return _say(
        template,
        n=_count(len(slot_starts), "khung giờ", "time slot", lang),
        first=first,
        missing=missing,
    )


@dataclass(frozen=True)
class DueMilestone:
    """An open milestone with its due date, as a local midnight in the user's zone."""

    name: str
    due: datetime


def upcoming_milestones_text(
    items: Sequence[DueMilestone],
    project: str | None,
    now: datetime,
    zone: ZoneInfo,
    lang: Language,
) -> str:
    """Open milestones by due date, at most 2, overdue ones said as such.

    `project` set: the user asked about one project.
    """
    vi = lang is Language.VI
    today = now.astimezone(zone)
    if not items:
        if project is not None:
            template = (
                "Dự án {project} không có milestone nào sắp tới hạn."
                if vi
                else "Project {project} has no milestone coming up."
            )
            return _say(template, project=short_name(project))
        return _say(
            "Bạn không có milestone nào sắp tới hạn."
            if vi
            else "You have no milestone coming up."
        )
    parts = []
    for item in items[:MILESTONE_ITEMS]:
        due = item.due.astimezone(zone)
        if due.date() < today.date():
            when = "đã quá hạn" if vi else "overdue"
        else:
            when = f"{'hạn' if vi else 'due'} {spoken_day(due, today, lang)}"
        parts.append(f"{short_name(item.name)} ({when})")
    if project is not None:
        template = (
            "Dự án {project} có {n} chưa xong: {items}{more}."
            if vi
            else "Project {project} has {n} to finish: {items}{more}."
        )
    else:
        template = (
            "Có {n} chưa xong: {items}{more}."
            if vi
            else "{n} still to finish: {items}{more}."
        )
    return _say(
        template,
        project=short_name(project or ""),
        n=_count(len(items), "milestone", "milestone", lang),
        items=_join(parts, lang),
        more=_more(len(items) - MILESTONE_ITEMS, "milestone", "milestone", lang),
    )


@dataclass(frozen=True)
class MovedLine:
    """A slot the overrun plan (FR-16b) moves: its title and new start."""

    title: str
    start: datetime


def overrun_text(
    title: str,
    new_end: datetime,
    moved: Sequence[MovedLine],
    not_placed: int,
    past_day_end: bool,
    now: datetime,
    zone: ZoneInfo,
    lang: Language,
) -> str:
    """FR-16b proposal in one breath: the new end, then what moves (at most 2)."""
    vi = lang is Language.VI
    now = now.astimezone(zone)

    def when(moment: datetime) -> str:
        moment = moment.astimezone(zone)
        if moment.date() == now.date():
            return spoken_time(moment, lang)
        return f"{spoken_time(moment, lang)} {spoken_day(moment, now, lang)}"

    if moved:
        template = (
            "Để làm tiếp {title} đến {end}, nên dời {n}: {items}{more}."
            if vi
            else "To keep working on {title} until {end}, move {n}: {items}{more}."
        )
    else:
        template = (
            "Mình đề xuất làm tiếp {title} đến {end}."
            if vi
            else "Keep working on {title} until {end}."
        )
    if not_placed:
        template += (
            " {late} sẽ không kịp hạn chót."
            if vi
            else " {late} would miss the deadline."
        )
    if past_day_end:
        template += (
            " Như vậy là quá giờ làm." if vi else " This goes past your working hours."
        )
    joiner = " sang " if vi else " to "
    items = [
        f"{short_name(m.title)}{joiner}{when(m.start)}" for m in moved[:MOVED_ITEMS]
    ]
    return _say(
        template,
        title=short_name(title),
        end=when(new_end),
        n=_count(len(moved), "việc", "task", lang),
        items=_join(items, lang),
        more=_more(len(moved) - MOVED_ITEMS, "việc", "task", lang),
        late=_count(not_placed, "việc", "task", lang),
    )


# --- FR-22c: commands, asked back before the app runs them ---


def _minutes(minutes: int, lang: Language) -> str:
    """Exact minutes the user asked for: "15 phút" / "15 minutes", "1 giờ" / "1 hour"."""
    vi = lang is Language.VI
    if minutes % 60 == 0:
        hours = minutes // 60
        return f"{hours} giờ" if vi else f"{hours} hour" + ("" if hours == 1 else "s")
    return f"{minutes} phút" if vi else f"{minutes} minutes"


def confirm_start_text(title: str, lang: Language) -> str:
    template = (
        "Bắt đầu bấm giờ cho {title} nhé?"
        if lang is Language.VI
        else "Start the timer for {title}?"
    )
    return _say(template, title=short_name(title))


def confirm_stop_text(title: str, elapsed_minutes: int, lang: Language) -> str:
    template = (
        "Tạm dừng bấm giờ {title} sau {spent} nhé?"
        if lang is Language.VI
        else "Pause the timer for {title} after {spent}?"
    )
    spent = duration(max(elapsed_minutes, 1), lang)
    return _say(template, title=short_name(title), spent=spent)


def confirm_finish_text(title: str, elapsed_minutes: int, lang: Language) -> str:
    template = (
        "Kết thúc phiên {title} là đã xong, sau {spent} nhé?"
        if lang is Language.VI
        else "Finish {title} as done after {spent}?"
    )
    spent = duration(max(elapsed_minutes, 1), lang)
    return _say(template, title=short_name(title), spent=spent)


def confirm_extend_text(title: str, minutes: int, lang: Language) -> str:
    template = (
        "Thêm {extra} cho {title} nhé? Mình sẽ xem có cần dời việc phía sau không."
        if lang is Language.VI
        else "Add {extra} to {title}? I will check whether later tasks need to move."
    )
    return _say(template, title=short_name(title), extra=_minutes(minutes, lang))


def confirm_approve_text(
    slot_starts: Sequence[datetime], now: datetime, zone: ZoneInfo, lang: Language
) -> str:
    vi = lang is Language.VI
    if not slot_starts:
        return _say(
            "Duyệt lịch đề xuất đang chờ nhé?"
            if vi
            else "Approve the proposed schedule?"
        )
    start = min(slot_starts).astimezone(zone)
    first = (
        f"{spoken_time(start, lang)} {spoken_day(start, now.astimezone(zone), lang)}"
    )
    template = (
        "Duyệt lịch đề xuất {n}, bắt đầu lúc {first} nhé?"
        if vi
        else "Approve the proposed schedule with {n}, starting at {first}?"
    )
    return _say(
        template,
        n=_count(len(slot_starts), "khung giờ", "time slot", lang),
        first=first,
    )


def timer_already_running_text(title: str, lang: Language) -> str:
    template = (
        "Bạn đang bấm giờ {title}. Dừng việc đó trước rồi bắt đầu việc mới nhé."
        if lang is Language.VI
        else "You are already timing {title}. Stop it first, then start the new one."
    )
    return _say(template, title=short_name(title))


def no_timer_text(lang: Language) -> str:
    return _say(
        "Hiện không có phiên bấm giờ nào đang chạy."
        if lang is Language.VI
        else "No timer is running right now."
    )


def timer_without_slot_text(lang: Language) -> str:
    return _say(
        "Phiên này không gắn với lịch nên mình chưa thêm giờ được. Bạn cứ làm tiếp nhé."
        if lang is Language.VI
        else "This session is not on your calendar, so there is no slot to extend. "
        "Just keep going."
    )


# --- other kinds of turn ---


def unsupported_text(lang: Language) -> str:
    return _say(
        "Mình chưa hiểu hoặc chưa hỗ trợ yêu cầu này. Bạn có thể hỏi mình làm được gì."
        if lang is Language.VI
        else "I couldn't understand that request or can't do it yet. You can ask what I can do."
    )


def smalltalk_text(kind: SmalltalkKind, lang: Language) -> str:
    vi = lang is Language.VI
    match kind:
        case SmalltalkKind.GREET:
            text = (
                "Chào bạn! Mình có thể giúp bạn xem lịch, deadline và tiến độ dự án."
                if vi
                else "Hi! I can help you check your schedule, deadlines and project progress."
            )
        case SmalltalkKind.THANKS:
            text = (
                "Không có gì, cần gì cứ hỏi mình nhé."
                if vi
                else "You're welcome, just ask anytime."
            )
        case SmalltalkKind.HELP:
            text = (
                "Mình có thể xem lịch, thêm, đổi giờ hoặc xóa cuộc hẹn cá nhân "
                "và đề xuất dời việc khi chèn việc gấp. "
                "Bạn xác nhận trước khi mình lưu thay đổi."
                if vi
                else "I can show your calendar, add, move or delete personal appointments, "
                "and suggest moving work to fit an urgent item. You confirm before changes are saved."
            )
    return _say(text)


def clarify_text(
    kind_vi: str, kind_en: str, names: Sequence[str], lang: Language
) -> str:
    """Several names fit (#6): ask which one. `kind`: "dự án" / "project", "việc" / "task"."""
    vi = lang is Language.VI
    options = [short_name(n) for n in names[:OPTION_ITEMS]]
    joiner = " hay " if vi else " or "
    listed = (
        ", ".join(options[:-1]) + joiner + options[-1]
        if len(options) > 1
        else options[0]
    )
    template = (
        "Bạn muốn hỏi {kind} nào: {listed}?"
        if vi
        else "Which {kind} do you mean: {listed}?"
    )
    return _say(template, kind=kind_vi if vi else kind_en, listed=listed)


def not_found_text(kind_vi: str, kind_en: str, name: str | None, lang: Language) -> str:
    """No name was said, or nothing close to it was found (#6)."""
    vi = lang is Language.VI
    kind = kind_vi if vi else kind_en
    if name is None:
        template = (
            "Bạn nói rõ tên {kind} giúp mình nhé."
            if vi
            else "Please tell me the {kind} name."
        )
        return _say(template, kind=kind)
    template = (
        "Mình không tìm thấy {kind} nào tên {name}."
        if vi
        else "I couldn't find a {kind} called {name}."
    )
    return _say(template, kind=kind, name=short_name(name))


def source_error_text(lang: Language) -> str:
    """A data source failed or was too slow (#13)."""
    return _say(
        "Mình chưa lấy được thông tin này, bạn thử lại sau nhé."
        if lang is Language.VI
        else "I couldn't get that information right now, please try again later."
    )


def not_enough_data_text(lang: Language) -> str:
    return _say(
        "Mình chưa đủ dữ liệu, bạn làm thêm vài việc rồi hỏi lại nhé."
        if lang is Language.VI
        else "I don't have enough data yet. Finish a few more tasks and ask again."
    )


SUGGESTIONS = {
    Language.VI: (
        "Hôm nay tôi nên làm gì?",
        "Deadline nào đang gấp?",
        "Chiều nay tôi có lịch gì?",
    ),
    Language.EN: (
        "What should I do today?",
        "Which deadlines are urgent?",
        "What's on my schedule this afternoon?",
    ),
}


def suggestions(lang: Language) -> tuple[str, ...]:
    """2–3 example questions for `unsupported` and `smalltalk` help."""
    return SUGGESTIONS[lang]


# --- FR-22d: urgent block, postpone, catch up (asked back before the app applies) ---

CONFLICT_WHY = {
    Why.CLIENT: (" (việc với khách)", " (a client task)"),
    Why.PERSONAL: (" (việc cá nhân)", " (a personal task)"),
    Why.OTHER_PEOPLE: (
        " (lịch Google, có thể có người khác)",
        " (a Google event, maybe with others)",
    ),
    Why.GROUP: (" (việc nhóm)", " (group work)"),
    Why.RUNNING: (" (bạn đang làm)", " (you are working on it)"),
}
NOTIFY = {
    Why.CLIENT: (", nhớ báo khách", ", and tell the client"),
    Why.OTHER_PEOPLE: (
        ", rồi tự hủy lịch đó trên Google",
        ", then cancel that event on Google",
    ),
    Why.GROUP: (", nhớ báo nhóm", ", and tell your group"),
}


@dataclass(frozen=True)
class ConflictLine:
    """Something in the way of an urgent block (FR-22d): its title and why it matters."""

    title: str
    why: Why


def _when(moment: datetime, now: datetime, zone: ZoneInfo, lang: Language) -> str:
    """ "14 giờ" today, "9 giờ ngày mai" on another day."""
    moment, now = moment.astimezone(zone), now.astimezone(zone)
    if moment.date() == now.date():
        return spoken_time(moment, lang)
    return f"{spoken_time(moment, lang)} {spoken_day(moment, now, lang)}"


def _moved_items(
    moved: Sequence[MovedLine], now: datetime, zone: ZoneInfo, lang: Language
) -> str:
    joiner = " sang " if lang is Language.VI else " to "
    return _join(
        [
            f"{short_name(m.title)}{joiner}{_when(m.start, now, zone, lang)}"
            for m in moved[:MOVED_ITEMS]
        ],
        lang,
    )


def insert_text(
    title: str,
    block_start: datetime,
    block_end: datetime,
    moved: Sequence[MovedLine],
    not_placed: int,
    conflicts: Sequence[ConflictLine],
    recommendation: Choice | None,
    other_time: tuple[datetime, datetime] | None,
    past_day_end: bool,
    now: datetime,
    zone: ZoneInfo,
    lang: Language,
) -> str:
    """M3 / M4 in one breath: what moves, or what is in the way and the suggestion."""
    vi = lang is Language.VI
    idx = 0 if vi else 1
    values: dict[str, object] = {
        "title": short_name(title),
        "start": _when(block_start, now, zone, lang),
        "end": spoken_time(block_end.astimezone(zone), lang),
        "n": _count(len(moved), "việc", "task", lang),
        "items": _moved_items(moved, now, zone, lang),
        "more": _more(len(moved) - MOVED_ITEMS, "việc", "task", lang),
        "late": _count(not_placed, "việc", "task", lang),
    }
    if not conflicts:
        if moved:
            template = (
                "Thêm {title} từ {start} đến {end} và dời {n}: {items}{more}."
                if vi
                else "Add {title} from {start} to {end} and move {n}: {items}{more}."
            )
        else:
            template = (
                "Thêm {title} từ {start} đến {end}, không cần dời việc nào."
                if vi
                else "Add {title} from {start} to {end}; nothing needs to move."
            )
        if not_placed:
            template += (
                " {late} sẽ không kịp hạn chót."
                if vi
                else " {late} would miss the deadline."
            )
        if past_day_end:
            template += (
                " Như vậy là quá giờ làm."
                if vi
                else " This goes past your working hours."
            )
        return _say(template + (" Đồng ý không?" if vi else " OK?"), **values)

    first = conflicts[0]
    values["other"] = short_name(first.title)
    values["why"] = CONFLICT_WHY[first.why][idx]
    values["others"] = _more(len(conflicts) - 1, "việc", "item", lang)
    template = (
        "{title} từ {start} đến {end} trùng với {other}{why}{others}."
        if vi
        else "{title} from {start} to {end} clashes with {other}{why}{others}."
    )
    if recommendation is Choice.OTHER_TIME and other_time is not None:
        values["alt_start"] = _when(other_time[0], now, zone, lang)
        values["alt_end"] = spoken_time(other_time[1].astimezone(zone), lang)
        template += (
            " Mình gợi ý làm từ {alt_start} đến {alt_end}, hoặc bạn ghi đè hay hủy."
            if vi
            else " I suggest {alt_start} to {alt_end}, or you can overwrite or cancel."
        )
    elif recommendation is Choice.OVERWRITE:
        notify = NOTIFY.get(first.why)
        values["notify"] = notify[idx] if notify else ""
        template += (
            " Hôm nay không còn giờ trống khác, mình gợi ý ghi đè{notify}, hoặc bạn hủy."
            if vi
            else " No other free time today, so I suggest overwriting{notify}, or cancel."
        )
    else:
        template += (
            " Bạn đang làm dở việc đó, nên chỉ có thể hủy hoặc đợi xong."
            if vi
            else " You are in the middle of it, so you can only cancel or wait."
        )
    if moved:
        template += " Sẽ cần dời {n}." if vi else " {n} would need to move."
    return _say(template, **values)


def postpone_text(
    title: str,
    new_start: datetime | None,
    now: datetime,
    zone: ZoneInfo,
    lang: Language,
) -> str:
    """M7: where the slot goes, or why it cannot move."""
    vi = lang is Language.VI
    if new_start is None:
        template = (
            "Không còn chỗ trống trước hạn chót của {title} trong tuần tới, nên mình chưa dời được."
            if vi
            else "There is no free time before the deadline of {title} in the coming week, so I cannot move it."
        )
        return _say(template, title=short_name(title))
    template = "Dời {title} sang {when} nhé?" if vi else "Move {title} to {when}?"
    return _say(
        template, title=short_name(title), when=_when(new_start, now, zone, lang)
    )


def catch_up_text(
    moved: Sequence[MovedLine],
    not_placed: int,
    now: datetime,
    zone: ZoneInfo,
    lang: Language,
) -> str:
    """M10: the missed slots placed again from now."""
    vi = lang is Language.VI
    missed = len(moved) + not_placed
    if missed == 0:
        return _say(
            "Không có việc nào bị lỡ, lịch của bạn vẫn ổn."
            if vi
            else "Nothing was missed; your schedule is fine."
        )
    values = {
        "n": _count(missed, "việc", "task", lang),
        "items": _moved_items(moved, now, zone, lang),
        "more": _more(len(moved) - MOVED_ITEMS, "việc", "task", lang),
        "late": _count(not_placed, "việc", "task", lang),
    }
    template = "Có {n} bị lỡ." if vi else "{n} missed."
    if moved:
        template += (
            " Mình xếp lại: {items}{more}." if vi else " New times: {items}{more}."
        )
    if not_placed:
        template += (
            " {late} không còn kịp hạn chót."
            if vi
            else " {late} can no longer meet the deadline."
        )
    if moved:
        template += " Đồng ý không?" if vi else " OK?"
    return _say(template, **values)


def ask_block_time_text(lang: Language) -> str:
    """FR-22d #12: an urgent block without a start time."""
    return _say(
        "Việc gấp bắt đầu lúc mấy giờ và làm đến mấy giờ?"
        if lang is Language.VI
        else "What time does the urgent work start and end?"
    )


def block_invalid_text(lang: Language) -> str:
    """The block is in the past, too long or after the next 7 days."""
    return _say(
        "Khung giờ đó không xếp được: đã qua, dài quá 12 tiếng hoặc xa hơn 7 ngày tới."
        if lang is Language.VI
        else "I cannot plan that time: it has passed, is over 12 hours, or is more than 7 days away."
    )


def no_slot_to_postpone_text(lang: Language) -> str:
    return _say(
        "Mình không thấy việc nào trên lịch hôm nay mà dời được."
        if lang is Language.VI
        else "I don't see a task on today's calendar that can be moved."
    )
