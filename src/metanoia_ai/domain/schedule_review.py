"""Find independent moves. Each old slot remains reserved until the user applies it."""

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal
from uuid import UUID

from metanoia_ai.domain.free_time import free_ranges, round_up
from metanoia_ai.domain.models import TimeRange
from metanoia_ai.domain.planner import take_range
from metanoia_ai.domain.reshuffle import Calendar, Rules
from metanoia_ai.domain.work_profile import WorkPeriod, period_for_hour

Reason = Literal["absence", "conflict", "missed"]


@dataclass(frozen=True)
class PeriodFeedback:
    period: WorkPeriod
    accepted: bool


def period_scores(feedback: tuple[PeriodFeedback, ...]) -> dict[WorkPeriod, int]:
    """Two more decisions in one direction than the other before changing a time."""
    scores = dict.fromkeys(WorkPeriod, 0)
    for vote in feedback:
        scores[vote.period] += 1 if vote.accepted else -1
    return {period: score for period, score in scores.items() if abs(score) >= 2}


@dataclass(frozen=True)
class ReviewItem:
    slot_id: UUID
    task_id: UUID
    subtask_id: UUID | None
    title: str
    current: TimeRange
    deadline: datetime | None
    status: str
    reason: Reason
    conflict: str | None


@dataclass(frozen=True)
class SuggestedMove:
    item: ReviewItem
    proposed: TimeRange | None  # no fit: leave it where it is
    # Show the counterfactual only when user feedback actually changed the time.
    without_feedback: TimeRange | None = None


@dataclass(frozen=True)
class ScheduleReview:
    changes: tuple[SuggestedMove, ...]
    protected: tuple[str, ...]
    window_end: datetime
    absence: TimeRange | None


def place_changes(
    items: list[ReviewItem],
    cal: Calendar,
    rules: Rules,
    absence: TimeRange | None,
    feedback: tuple[PeriodFeedback, ...] = (),
) -> tuple[SuggestedMove, ...]:
    """Keep the duration, working hours and deadline, with buffers on both sides.

    No move depends on another move freeing its old time. This also keeps a
    partially applied set safe if the Backend rejects one of the writes.
    """
    buffer = timedelta(minutes=cal.hours.buffer_minutes)
    occupied = (
        [s.time for s in cal.movable]
        + [b.time for b in cal.blockers]
        + list(cal.other_busy)
    )
    if absence:
        occupied.append(absence)
    busy = [TimeRange(t.start - buffer, t.end + buffer) for t in occupied]
    # A missed slot needs time for the user to read and confirm the preview.
    busy.append(
        TimeRange(rules.now, rules.now + timedelta(minutes=rules.round_minutes))
    )
    gaps = free_ranges(
        cal.hours,
        rules.now,
        rules.window_days,
        [*busy, *cal.breaks],
        rules.round_minutes,
    )
    result = []
    zone = cal.hours.time_zone
    for item in sorted(
        items,
        key=lambda i: (i.deadline is None, i.deadline, i.current.start, str(i.slot_id)),
    ):
        length = item.current.end - item.current.start
        proposed = None
        earliest = max(
            rules.now, item.current.end, absence.end if absence else rules.now
        )
        for gap in gaps:
            if gap.start < earliest:
                continue
            end = gap.start + length
            if end <= gap.end and (item.deadline is None or end <= item.deadline):
                proposed = TimeRange(gap.start.astimezone(zone), end.astimezone(zone))
                gaps = take_range(gaps, proposed, cal.hours, rules.round_minutes)
                break
        result.append(SuggestedMove(item, proposed))
    scores = period_scores(feedback)
    if not scores:
        return tuple(result)

    # Only spend spare space after the normal plan is complete. Keep every
    # other proposed time reserved so personalization cannot displace a task.
    for i, change in enumerate(result):
        base = change.proposed
        if base is None:
            continue
        best = base
        score = scores.get(period_for_hour(base.start.hour), 0)
        for gap in gaps:
            start = gap.start.astimezone(zone)
            if start.date() != base.start.date() or start < base.end:
                continue
            # A single free interval can span more than one Work Profile period.
            starts = [start] + [
                round_up(
                    start.replace(hour=h, minute=0, second=0, microsecond=0),
                    rules.round_minutes,
                    zone,
                )
                for h in (6, 12, 18)
                if h > start.hour
            ]
            for candidate in starts:
                end = candidate + (base.end - base.start)
                if end > gap.end or (
                    change.item.deadline and end > change.item.deadline
                ):
                    break
                candidate_score = scores.get(period_for_hour(candidate.hour), 0)
                if candidate_score > score:
                    best, score = TimeRange(candidate, end), candidate_score
        if best != base:
            result[i] = SuggestedMove(change.item, best, without_feedback=base)
            gaps = take_range(gaps, best, cal.hours, rules.round_minutes)
    return tuple(result)
