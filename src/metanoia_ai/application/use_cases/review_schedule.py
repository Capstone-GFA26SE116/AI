"""Read the caller's agenda again on every preview, including before confirmation."""

import re
from collections.abc import Callable
from datetime import datetime, timedelta
from uuid import UUID

from metanoia_ai.application.ports.reshuffle_repository import ReshuffleRepository
from metanoia_ai.application.use_cases.recompute_productive_hours import (
    UserNotFoundError,
)
from metanoia_ai.application.use_cases.reshuffle import ReshuffleSettings, to_calendar
from metanoia_ai.domain.free_time import break_ranges
from metanoia_ai.domain.models import Language, TimeRange
from metanoia_ai.domain.name_matching import fold
from metanoia_ai.domain.overrun_plan import MOVABLE_STATES, SlotState
from metanoia_ai.domain.reshuffle import Rules, overlaps
from metanoia_ai.domain.schedule_review import (
    PeriodFeedback,
    Reason,
    ReviewItem,
    ScheduleReview,
    place_changes,
)


def asks_for_review(text: str) -> bool:
    """An explicit whole-calendar check, separate from moving one named task."""
    return bool(
        re.fullmatch(
            r"(?:(?:hay |giup toi |giup minh )?(?:ra soat lich|kiem tra lich trung|xep lai lich|sap xep lai lich|kiem tra xung dot lich|xep bu viec bo lo)(?: cho (?:toi|minh))?(?: va de xuat doi gio)?|review my schedule|check my schedule for conflicts|reschedule missed work)",
            fold(text),
        )
    )


class ReviewSchedule:
    def __init__(
        self,
        repo: ReshuffleRepository,
        settings: ReshuffleSettings,
        now: Callable[[], datetime],
    ) -> None:
        self.repo, self.settings, self.now = repo, settings, now

    async def execute(
        self,
        user_id: UUID,
        absence: TimeRange | None = None,
        feedback: tuple[PeriodFeedback, ...] = (),
    ) -> ScheduleReview:
        now = self.now()
        days = self.settings.window_days
        if absence:
            # Time off can be in the following week, beyond a short default horizon.
            days += max(
                0,
                (
                    absence.start.date() - now.astimezone(absence.start.tzinfo).date()
                ).days,
            )
        since = now - timedelta(days=self.settings.look_back_days)
        data = await self.repo.get_calendar(
            user_id, since, now + timedelta(days=days + 1)
        )
        if data is None:
            raise UserNotFoundError(str(user_id))
        zone = data.hours.time_zone
        now = now.astimezone(zone)
        end = now + timedelta(days=days)
        cal = to_calendar(
            data, break_ranges(data.hours, now, days, self.settings.breaks)
        )
        protected = [
            b.title for b in cal.blockers if absence and overlaps(b.time, absence)
        ]
        items: list[ReviewItem] = []
        # Prevent moving a slot into another booking, including one the user
        # might decline to move. A named time off request never sweeps other days.
        pinned = {s.slot_id for s in data.slots if s.review_locked or s.task_finished}
        blockers = [(b.time, b.title) for b in cal.blockers]
        blockers.extend((m.time, m.title) for m in cal.movable if m.slot_id in pinned)
        for s in sorted(data.slots, key=lambda s: (s.start, str(s.slot_id))):
            if s.is_group or s.is_fixed or s.started or not s.task_id or s.start >= end:
                continue
            if s.state not in MOVABLE_STATES and s.state != SlotState.MISSED:
                continue
            span = TimeRange(s.start.astimezone(zone), s.end.astimezone(zone))
            if s.slot_id in pinned:
                if absence and s.state in MOVABLE_STATES and overlaps(span, absence):
                    protected.append(s.title)
                continue
            reason: Reason
            conflict = None
            if absence:
                if s.state == SlotState.MISSED or not overlaps(span, absence):
                    continue
                reason = "absence"
            elif s.end <= now:
                if s.start < since:
                    continue
                reason = "missed"
            else:
                if s.state == SlotState.MISSED:
                    continue
                conflict = next(
                    (
                        name
                        for interval, name in blockers
                        if overlaps(span, interval) and interval.end > now
                    ),
                    None,
                )
                if conflict is None:
                    blockers.append((span, s.title))
                    continue
                reason = "conflict"
            items.append(
                ReviewItem(
                    s.slot_id,
                    s.task_id,
                    s.subtask_id,
                    s.title,
                    span,
                    s.deadline.astimezone(zone) if s.deadline else None,
                    s.state.value,
                    reason,
                    conflict,
                )
            )
        changes = place_changes(
            items, cal, Rules(now, self.settings.round_minutes, days), absence, feedback
        )
        return ScheduleReview(changes, tuple(protected), end, absence)


def review_reply(review: ScheduleReview, lang: Language) -> str:
    count = sum(change.proposed is not None for change in review.changes)
    if not review.changes:
        return (
            "Không có việc cá nhân nào cần dời trong khoảng đã kiểm tra."
            if lang == Language.VI
            else "No personal work needs moving in the period checked."
        )
    if not count:
        return (
            "Chưa tìm được giờ phù hợp cho các việc này. Lịch vẫn giữ nguyên."
            if lang == Language.VI
            else "No suitable time found. Your calendar is unchanged."
        )
    return (
        f"Mình tìm được giờ mới cho {count}/{len(review.changes)} việc. Bạn xem lại trước khi xác nhận nhé."
        if lang == Language.VI
        else f"I found new times for {count} of {len(review.changes)} items. Review them before confirming."
    )
