"""Read-only capacity preview. No planner call, persisted proposals or LLM context."""

from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from uuid import UUID

from metanoia_ai.application.ports.briefing_repository import BriefingData
from metanoia_ai.application.ports.workload_repository import (
    GroupCommitment,
    WorkloadRepository,
)
from metanoia_ai.domain.briefing import SlotStatus, free_minutes_before, needed_minutes
from metanoia_ai.domain.free_time import (
    DailyBreak,
    break_ranges,
    free_ranges,
    merge,
    subtract,
)
from metanoia_ai.domain.models import Language, TimeRange
from metanoia_ai.domain.schedule_duration import scaled_minutes
from metanoia_ai.domain.workload_query import WorkloadQuery


@dataclass(frozen=True)
class Priority:
    title: str
    project: str
    deadline: datetime
    minutes: int
    at_risk: bool
    group: bool
    k: float | None
    booked_minutes: int
    available_before_deadline: int


@dataclass(frozen=True)
class WorkloadReport:
    window: TimeRange
    free_minutes: int
    committed_minutes: int
    extra_minutes: int
    adjusted_minutes: int
    factor: float
    samples: int
    balance_minutes: int
    risk_count: int
    unknown_count: int
    priorities: tuple[Priority, ...]
    absence: TimeRange | None
    affected: tuple[str, ...]
    calendar_connected: bool


@dataclass(frozen=True)
class _Due:
    key: tuple[bool, UUID]
    title: str
    project: str
    deadline: datetime
    minutes: int
    k: Decimal | None


@dataclass(frozen=True)
class AnalyzeWorkload:
    repo: WorkloadRepository
    initial_k: Decimal
    round_minutes: int
    breaks: tuple[DailyBreak, ...]

    async def execute(
        self, user_id: UUID, query: WorkloadQuery, now: datetime
    ) -> WorkloadReport:
        snapshot = await self.repo.workload(user_id, query.window)
        if snapshot is None:
            raise LookupError("Missing workload snapshot")
        return self.calculate(query, now, *snapshot)

    def calculate(
        self,
        query: WorkloadQuery,
        now: datetime,
        data: BriefingData,
        groups: tuple[GroupCommitment, ...],
    ) -> WorkloadReport:
        start, end = query.window.start, query.window.end
        days = (end.date() - start.date()).days
        busy = break_ranges(data.hours, start, days, self.breaks)
        affected = []
        if query.absence:
            busy.append(query.absence)

        def reserve(title: str, interval: TimeRange) -> None:
            busy.append(interval)
            if (
                query.absence
                and interval.start < query.absence.end
                and interval.end > query.absence.start
            ):
                affected.append(title)

        for fixed in data.fixed_tasks:
            if not fixed.is_skipped:
                reserve(fixed.title, TimeRange(fixed.start, fixed.end))
        for event in data.events:
            if (
                not (
                    event.is_cancelled
                    or event.is_created_by_metanoia
                    or event.is_all_day
                )
                and event.start < event.end
            ):
                reserve(event.title, TimeRange(event.start, event.end))
        due: list[_Due] = []
        unknown = 0

        def included(deadline: datetime) -> bool:
            # Include overdue work today. A future week covers only its own deadlines.
            return deadline < end and (start <= now or deadline >= start)

        for group in groups:
            if group.fixed:
                reserve(group.title, group.fixed)
            elif not group.deadline:
                unknown += 1
            elif included(group.deadline):
                if not group.minutes:
                    unknown += 1
                else:
                    due.append(
                        _Due(
                            (True, group.task_id),
                            group.title,
                            group.project,
                            group.deadline,
                            group.minutes,
                            None,
                        )
                    )
        for task in data.tasks:
            if task.deadline and not included(task.deadline):
                continue
            if (
                not task.deadline
                or (not task.has_subtasks and not task.estimated_minutes)
                or any(not sub.estimated_minutes for sub in task.open_subtasks)
            ):
                unknown += 1
                continue
            profile = data.k_by_domain.get(task.domain_id)
            k = (
                None
                if data.is_free_plan
                else profile.k_bias
                if profile
                else self.initial_k
            )
            minutes = needed_minutes(
                task.estimated_minutes or 0,
                task.open_subtasks,
                task.has_subtasks,
                task.sessions,
                k,
                now,
            )
            if minutes:
                due.append(
                    _Due(
                        (False, task.task_id),
                        task.title,
                        task.project_name,
                        task.deadline,
                        minutes,
                        k,
                    )
                )

        # A booked minute can cover at most one task. Fixed commitments and
        # hypothetical time off take precedence over flexible bookings.
        deadlines = {d.key: d.deadline for d in due}
        booked: dict[tuple[bool, UUID], int] = {}
        for slot in sorted(data.slots, key=lambda s: (s.start, s.end, str(s.task_id))):
            if slot.status != SlotStatus.APPROVED:
                continue
            key = (slot.is_group, slot.task_id)
            left, right = max(start, slot.start), min(slot.end, deadlines.get(key, end))
            if key in deadlines and left < right:
                credit = sum(
                    g.minutes for g in subtract(TimeRange(left, right), merge(busy))
                )
                booked[key] = booked.get(key, 0) + credit
            reserve(slot.title, TimeRange(slot.start, slot.end))
        gaps = free_ranges(
            data.hours, start, days, [*busy, *data.group_busy], self.round_minutes
        )
        free = free_minutes_before(gaps, end)
        committed = risks = 0
        priorities = []
        for d in sorted(due, key=lambda d: (d.deadline, -d.minutes, str(d.key))):
            remaining = max(0, d.minutes - booked.get(d.key, 0))
            if not remaining:
                continue
            available = max(0, free_minutes_before(gaps, d.deadline) - committed)
            committed += remaining
            risk = remaining > available
            risks += int(risk)
            priorities.append(
                Priority(
                    d.title,
                    d.project,
                    d.deadline.astimezone(data.hours.time_zone),
                    remaining,
                    risk,
                    d.key[0],
                    float(d.k) if d.k else None,
                    d.minutes - remaining,
                    available,
                )
            )
        learned = next(
            (
                p
                for p in data.k_by_domain.values()
                if p.domain_name.casefold() == query.domain and p.sample_count > 0
            ),
            None,
        )
        factor = (
            Decimal(1)
            if data.is_free_plan
            else learned.k_bias
            if learned
            else self.initial_k
        )
        adjusted = scaled_minutes(query.extra_minutes, factor)
        return WorkloadReport(
            query.window,
            free,
            committed,
            query.extra_minutes,
            adjusted,
            float(factor),
            learned.sample_count if learned and not data.is_free_plan else 0,
            free - committed - adjusted,
            risks,
            unknown,
            tuple(priorities),
            query.absence,
            tuple(affected),
            data.calendar_connected,
        )


def workload_reply(
    report: WorkloadReport, language: Language, *, explain: bool = False
) -> str:
    vi = language == Language.VI

    def duration(minutes: int) -> str:
        h, m = divmod(abs(minutes), 60)
        return f"{h}h{m:02}" if h else f"{m} phút" if vi else f"{m} min"

    end = report.window.end - timedelta(days=1)
    span = f"{report.window.start:%d/%m}–{end:%d/%m}"
    free, needed, balance = map(
        duration,
        (report.free_minutes, report.committed_minutes, report.balance_minutes),
    )
    if explain:
        extra = duration(report.adjusted_minutes)
        result = (
            ("thiếu " if report.balance_minutes < 0 else "còn ")
            if vi
            else ("short " if report.balance_minutes < 0 else "left ")
        )
        reason = (
            f"Mình lấy {free} trống sau khi trừ lịch bận và giờ nghỉ, trừ {needed} chưa xếp và {extra} việc mới. Kết quả {result}{balance}."
            if vi
            else f"After bookings and breaks, I subtract {needed} unbooked work and {extra} extra work from {free} free. Result: {result}{balance}."
        )
        if report.priorities:
            d = report.priorities[0]
            reason += (
                f" Việc đầu có hạn gần nhất ({d.deadline:%d/%m %H:%M}), cần {duration(d.minutes)} và còn {duration(d.available_before_deadline)} trước hạn."
                if vi
                else f" First deadline: {d.deadline:%d/%m %H:%M}. It needs {duration(d.minutes)} with {duration(d.available_before_deadline)} available."
            )
        return reason
    parts = [
        f"{span}: trống {free}, cần xếp {needed}."
        if vi
        else f"{span}: {free} free, {needed} still to schedule."
    ]
    if report.extra_minutes:
        extra = duration(report.adjusted_minutes)
        parts.append(
            f"Việc mới cần khoảng {extra} (K={report.factor:g})."
            if vi
            else f"New work needs ~{extra} (K={report.factor:g})."
        )
    if report.balance_minutes < 0:
        parts.append(f"Thiếu {balance}." if vi else f"Short by {balance}.")
    else:
        parts.append(f"Dư kiến còn {balance}." if vi else f"About {balance} left.")
    if report.absence:
        n = len(report.affected)
        parts.append(f"Trùng {n} lịch đã đặt." if vi else f"{n} bookings overlap.")
    if report.risk_count:
        parts.append(
            f"{report.risk_count} việc có nguy cơ trễ."
            if vi
            else f"{report.risk_count} deadlines at risk."
        )
    if report.unknown_count:
        parts.append(
            f"Chưa tính {report.unknown_count} việc thiếu dữ liệu."
            if vi
            else f"Excluded {report.unknown_count} incomplete estimates."
        )
    if report.priorities:
        name = " ".join(report.priorities[0].project.split()[:7])
        parts.append(
            f"Ưu tiên {name} vì hạn gần nhất."
            if vi
            else f"Prioritize {name} for the earliest deadline."
        )
    return " ".join(parts)
