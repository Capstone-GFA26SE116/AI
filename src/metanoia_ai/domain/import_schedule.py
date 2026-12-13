"""Read-only conflict detection and bounded scheduling for imported work."""

from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from decimal import Decimal
from hashlib import sha256
from uuid import NAMESPACE_URL, UUID, uuid5

from metanoia_ai.domain.free_time import DailyBreak, break_ranges, free_ranges, round_up
from metanoia_ai.domain.import_batch import (
    Change,
    Conflict,
    Interval,
    Issue,
    ProjectInput,
    TaskInput,
    problem,
)
from metanoia_ai.domain.models import ScheduleUnit, TimeRange, WorkingHours
from metanoia_ai.domain.planner import plan_schedule, top_productive_hours
from metanoia_ai.domain.schedule_duration import scaled_minutes


@dataclass(frozen=True)
class ImportContext:
    hours: WorkingHours
    busy: list[Interval]
    k_by_domain: dict[UUID, Decimal]
    productive_scores: dict[int, Decimal]
    calendar_synced: bool
    is_free: bool
    active_session_refs: tuple[str, ...] = ()


@dataclass(frozen=True)
class ImportSchedulingPolicy:
    window_days: int = 7
    round_minutes: int = 5
    min_chunk_minutes: int = 30
    top_hours: int = 3
    initial_k: Decimal = Decimal("1.3")
    breaks: tuple[DailyBreak, ...] = ()
    max_block_minutes: int = 180


def overlaps(left: Interval, right: Interval) -> bool:
    return left.start < right.end and right.start < left.end


def detect_conflicts(
    imported: list[Interval], system: list[Interval]
) -> list[Conflict]:
    """Sweep original intervals. Each unordered pair appears once."""
    active: list[Interval] = []
    result = []
    for right in sorted(imported + system, key=lambda s: (s.start, s.end, s.ref)):
        active = [left for left in active if left.end > right.start]
        for left in active:
            if not left.file_id and not right.file_id:
                continue
            if len(result) >= 20000:
                raise ValueError("CONFLICT_LIMIT")
            kind = (
                "SYSTEM_CONFLICT"
                if not left.file_id or not right.file_id
                else "INTERNAL_FILE_CONFLICT"
                if left.file_id == right.file_id
                else "CROSS_FILE_CONFLICT"
            )
            pair = sorted((left.ref, right.ref))
            result.append(
                Conflict(
                    sha256("|".join(pair).encode()).hexdigest()[:24],
                    kind,
                    pair[0],
                    pair[1],
                    max(left.start, right.start),
                    min(left.end, right.end),
                    sorted(
                        set(
                            left.flags
                            + right.flags
                            + (
                                ("Fixed",)
                                if "Fixed" in {left.slot_type, right.slot_type}
                                else ()
                            )
                        )
                    ),
                )
            )
        active.append(right)
    return sorted(result, key=lambda c: c.id)


def _reserve(slot: Interval, buffer: int) -> TimeRange:
    # Imported work placed before an existing interval also needs its buffer.
    return TimeRange(
        slot.start - timedelta(minutes=buffer), slot.end + timedelta(minutes=buffer)
    )


def resolve_schedule(
    projects: list[ProjectInput],
    slots: list[Interval],
    issues: list[Issue],
    context: ImportContext,
    now: datetime,
    policy: ImportSchedulingPolicy,
    *,
    fill_missing: bool = False,
) -> tuple[list[Conflict], list[Change], list[Issue]]:
    """Keep valid originals, protect fixed intervals, move Flexible work globally.

    Alternative deterministic task orders are evaluated using the existing pure
    planner. This is a bounded heuristic, not a claim of global optimality.
    """
    tasks = {t.row.ref: t for p in projects for t in p.tasks}
    eligible = {
        ref
        for ref, task in tasks.items()
        if not task.overdue and not task.row.unscheduled
    }
    originals = [s for s in slots if s.task_ref in eligible and s.start >= now]
    conflicts = detect_conflicts(originals, context.busy)
    extra = []
    horizon = now + timedelta(days=policy.window_days)
    hours = context.hours
    breaks = break_ranges(hours, now, policy.window_days, policy.breaks)
    # Check original slots beyond the search window too, without extending search.
    max_end = max([horizon] + [s.end for s in originals])
    validation_days = (max_end - now).days + 1
    if validation_days > 3660:
        return (
            conflicts,
            [],
            [
                problem(
                    t.row,
                    "SEARCH_HORIZON_LIMIT",
                    "Original slots exceed the 10-year validation bound.",
                    scope="schedule",
                )
                for t in tasks.values()
            ],
        )
    original_breaks = break_ranges(hours, now, validation_days, policy.breaks)
    work = free_ranges(hours, now, validation_days, [], 1)
    invalid_refs = {i.entity_ref for i in issues if i.blocking_scope == "schedule"}
    for slot in originals:
        if (
            slot.slot_type == "Flexible"
            and round_up(slot.start, policy.round_minutes, hours.time_zone)
            != slot.start
        ):
            invalid_refs.add(slot.ref)
            extra.append(
                Issue(
                    "ROUNDING_VIOLATION",
                    "error",
                    "schedule",
                    slot.ref,
                    slot.source,
                    "Flexible start must follow the configured rounding step.",
                    ["edit", "unscheduled"],
                )
            )
        in_hours = any(w.start <= slot.start and slot.end <= w.end for w in work)
        on_break = any(
            slot.start < b.end and b.start < slot.end for b in original_breaks
        )
        if not in_hours or on_break:
            invalid_refs.add(slot.ref)
            extra.append(
                Issue(
                    "BREAK_TIME_CONFLICT" if on_break else "OUTSIDE_WORK_HOURS",
                    "error",
                    "schedule",
                    slot.ref,
                    slot.source,
                    "Original slot must respect working hours and breaks.",
                    ["edit", "remove", "unscheduled"],
                )
            )
    system_conflicts = {
        ref
        for c in conflicts
        if c.type == "SYSTEM_CONFLICT"
        for ref in (c.left_ref, c.right_ref)
    }
    retained: dict[str, list[Interval]] = {ref: [] for ref in tasks}
    fixed = [s for s in originals if s.slot_type == "Fixed"]
    blocked_tasks = {ref for ref in tasks if ref in invalid_refs}
    # Every imported Fixed interval is protected, even if a manual decision is pending.
    busy = [_reserve(s, hours.buffer_minutes) for s in context.busy + fixed] + breaks
    for slot in fixed:
        if (
            slot.ref in invalid_refs
            or slot.ref in system_conflicts
            or any(other.ref != slot.ref and overlaps(slot, other) for other in fixed)
        ):
            blocked_tasks.add(slot.task_ref)
            extra.append(
                Issue(
                    "FIXED_SLOT_CONFLICT",
                    "error",
                    "schedule",
                    slot.ref,
                    slot.source,
                    "Fixed interval requires explicit manual resolution.",
                    ["edit", "remove", "convert_to_flexible", "unscheduled"],
                )
            )
        else:
            retained[slot.task_ref].append(slot)
    for ref, task in tasks.items():
        task_slots = [s for s in slots if s.task_ref == ref]
        if any(s.slot_type == "Fixed" and s.start < now for s in task_slots):
            blocked_tasks.add(ref)
    # Upload order never decides the winner among overlapping Flexible originals.
    for slot in sorted(originals, key=lambda s: (tasks[s.task_ref].deadline, s.ref)):
        if (
            slot.slot_type == "Fixed"
            or slot.ref in invalid_refs
            or slot.task_ref in blocked_tasks
        ):
            continue
        if any(
            slot.start < b.end
            and b.start < slot.end + timedelta(minutes=hours.buffer_minutes)
            for b in busy
        ):
            continue
        retained[slot.task_ref].append(slot)
        busy.append(_reserve(slot, hours.buffer_minutes))
    pending: list[tuple[TaskInput, int]] = []
    requirements = {}
    reasons: dict[str, list[str]] = {}
    for ref, task in tasks.items():
        original = [s for s in slots if s.task_ref == ref]
        k = (
            None
            if context.is_free
            else context.k_by_domain.get(task.domain_id, policy.initial_k)
        )
        canonical = scaled_minutes(task.estimated_minutes, k)
        original_minutes = sum(s.minutes for s in original)
        # Imported planned duration is reviewed independently of estimate correction.
        required = max(canonical, original_minutes)
        if original and all(s.slot_type == "Fixed" for s in original):
            # Fixed appointments are blocked time, never K-scaled work.
            canonical = original_minutes
            required = original_minutes
        requirements[ref] = required
        reasons[ref] = []
        if original and original_minutes != canonical:
            extra.append(
                problem(
                    task.row,
                    "DURATION_MISMATCH",
                    f"Estimate policy requires {canonical} minutes; imported slots contain {original_minutes}.",
                    scope="none",
                    warning=True,
                )
            )
            reasons[ref].append("DURATION_MISMATCH")
        if (
            ref not in eligible
            or ref in blocked_tasks
            or any(s.slot_type == "Fixed" for s in original)
        ):
            continue
        stale = [s for s in original if s.start < now and s.slot_type == "Flexible"]
        lost = [
            s for s in original if s not in retained[ref] and s.slot_type == "Flexible"
        ]
        minutes = sum(s.minutes for s in lost)
        if fill_missing:
            minutes = max(minutes, required - sum(s.minutes for s in retained[ref]))
        if minutes:
            pending.append((task, minutes))
            reasons[ref].append(
                "PAST_FLEXIBLE_SLOT" if stale else "RESCHEDULE_FLEXIBLE"
            )
    # Conflicting/stale slots preserve their full planned duration. Auto-fill is opt-in.
    candidates = []
    attempted = {task.row.ref for task, _ in pending}
    budget_limited = len(pending) > 200
    if len(pending) > 200:
        for task, _ in pending:
            extra.append(
                problem(
                    task.row,
                    "SEARCH_BUDGET_LIMIT",
                    "Too many competing tasks for bounded search; reduce selection or import unscheduled.",
                    scope="none",
                    warning=True,
                )
            )
        pending = []
    orders = [
        sorted(pending, key=lambda pair: (pair[0].deadline, -pair[1], pair[0].row.ref)),
        sorted(pending, key=lambda pair: (pair[0].deadline, pair[1], pair[0].row.ref)),
    ]
    if len(pending) <= 6:
        from itertools import permutations

        orders += list(permutations(orders[0]))[:24]
    for order in orders:
        allocation = {ref: list(value) for ref, value in retained.items()}
        occupied = list(busy)
        for task, minutes in order:
            if task.release >= horizon:
                continue
            gaps = free_ranges(
                hours, now, policy.window_days, occupied, policy.round_minutes
            )
            gaps = [
                TimeRange(max(g.start, task.release), min(g.end, task.deadline))
                for g in gaps
                if max(g.start, task.release) < min(g.end, task.deadline)
            ]
            unit_id = uuid5(NAMESPACE_URL, task.row.ref)
            result = plan_schedule(
                [
                    ScheduleUnit(
                        unit_id,
                        None,
                        task.row.values["name"],
                        task.deadline,
                        minutes,
                        None,
                    )
                ],
                gaps,
                hours,
                top_productive_hours(context.productive_scores, policy.top_hours),
                now=max(now, task.release),
                window_end=horizon,
                round_minutes=policy.round_minutes,
                min_chunk_minutes=policy.min_chunk_minutes,
                max_block_minutes=policy.max_block_minutes,
            )
            # No implicit partial scheduling, including the planner's beyond-window case.
            if sum(s.proposed_minutes for s in result.slots) != minutes:
                continue
            for index, placed in enumerate(result.slots):
                slot = Interval(
                    f"proposal:{task.row.ref}:{index}",
                    task.row.ref,
                    task.row.source.file_id,
                    placed.start,
                    placed.end,
                    "Flexible",
                    task.row.source,
                )
                allocation[task.row.ref].append(slot)
                occupied.append(_reserve(slot, hours.buffer_minutes))
        candidates.append(allocation)

    def score(allocation: dict[str, list[Interval]]) -> tuple:
        return (
            sum(
                sum(s.minutes for s in value) >= requirements[ref]
                for ref, value in allocation.items()
                if ref in eligible
            ),
            sum(s.minutes for value in allocation.values() for s in value),
            sum(
                context.productive_scores.get(
                    s.start.astimezone(hours.time_zone).hour, Decimal(0)
                )
                * s.minutes
                for value in allocation.values()
                for s in value
            ),
        )

    best = max(candidates, key=score) if candidates else retained
    changes = []
    for ref, task in sorted(tasks.items()):
        original = [s for s in slots if s.task_ref == ref]
        proposed = best[ref] if ref in eligible else []
        allocated = sum(s.minutes for s in proposed)
        missing = max(0, requirements[ref] - allocated)
        if ref in blocked_tasks and ref in eligible:
            action = "MANUAL_REQUIRED"
        elif not proposed:
            action = "UNSCHEDULED"
        elif proposed == original:
            action = "KEEP"
        else:
            action = "MOVE" if original else "ADD"
        codes = list(reasons[ref])
        if missing and ref in eligible and ref in attempted and not budget_limited:
            code = (
                "SEARCH_HORIZON_LIMIT"
                if task.deadline > horizon
                else "INSUFFICIENT_TIME"
            )
            codes.append(code)
            extra.append(
                problem(
                    task.row,
                    code,
                    f"{missing} minutes remain unallocated; review or choose unscheduled.",
                    scope="none",
                    warning=True,
                )
            )
        if task.overdue:
            codes.append("OVERDUE_TASK")
        if missing and ref not in attempted and not original:
            codes.append("UNSCHEDULED_BY_CHOICE")
        changes.append(
            Change(
                f"change:{ref}",
                ref,
                action,
                original,
                proposed,
                codes,
                task.estimated_minutes,
                requirements[ref],
                allocated,
                missing,
            )
        )
    # A final invariant check catches errors in adapters without writing anything.
    accepted = [s for change in changes for s in change.proposed_slots]
    bad = detect_conflicts(accepted, context.busy)
    if bad:
        bad_refs = {
            ref for conflict in bad for ref in (conflict.left_ref, conflict.right_ref)
        }
        changes = [
            replace(
                c,
                action="MANUAL_REQUIRED",
                proposed_slots=[],
                allocated_minutes=0,
                missing_minutes=c.required_minutes,
            )
            if any(s.ref in bad_refs for s in c.proposed_slots)
            else c
            for c in changes
        ]
    return conflicts, changes, extra


def validate_approval(
    projects: list[ProjectInput],
    changes: list[Change],
    context: ImportContext,
    now: datetime,
    policy: ImportSchedulingPolicy,
    *,
    allow_unscheduled: bool,
) -> list[Issue]:
    """Recheck exactly the reviewed intervals; never substitute a new proposal."""
    tasks = {t.row.ref: t for p in projects for t in p.tasks}
    if {c.task_ref for c in changes} != set(tasks) or len(changes) != len(tasks):
        raise ValueError("INVALID_REVIEW_TASKS")
    issues = []
    accepted = []
    for change in changes:
        task = tasks[change.task_ref]
        slots = change.proposed_slots
        if change.action == "MANUAL_REQUIRED":
            issues.append(
                problem(
                    task.row,
                    "UNRESOLVED_SCHEDULE",
                    "Resolve manual decisions or explicitly mark this task unscheduled.",
                    scope="schedule",
                )
            )
        if not slots:
            if not allow_unscheduled:
                issues.append(
                    problem(
                        task.row,
                        "EXPLICIT_UNSCHEDULED_REQUIRED",
                        "This task has no accepted schedule.",
                        scope="schedule",
                    )
                )
            continue
        if task.overdue or task.row.unscheduled:
            issues.append(
                problem(
                    task.row,
                    "INVALID_ACCEPTED_SCHEDULE",
                    "Overdue/unscheduled tasks cannot have accepted slots.",
                    scope="schedule",
                )
            )
        if sum(s.minutes for s in slots) != change.required_minutes:
            issues.append(
                problem(
                    task.row,
                    "PARTIAL_SCHEDULE_NOT_SUPPORTED",
                    "Review missing/excess minutes before approving; no implicit partial schedule.",
                    scope="schedule",
                )
            )
        if any(s.slot_type == "Fixed" for s in slots) and (
            len(slots) != 1 or slots[0].slot_type != "Fixed"
        ):
            issues.append(
                problem(
                    task.row,
                    "UNSUPPORTED_SLOT_INTENT",
                    "A Fixed task requires one Fixed interval.",
                    scope="schedule",
                )
            )
        for slot in slots:
            if slot.task_ref != task.row.ref or slot.file_id != task.row.source.file_id:
                issues.append(
                    problem(
                        task.row,
                        "INVALID_SLOT_REF",
                        "Slot belongs to another task/file.",
                        scope="schedule",
                    )
                )
            if (
                slot.start < now
                or slot.start < task.release
                or slot.end > task.deadline
            ):
                issues.append(
                    problem(
                        task.row,
                        "STALE_SLOT_TIME",
                        "Accepted interval is past or outside release/deadline; resolve again.",
                        scope="schedule",
                    )
                )
            if (
                slot.end <= slot.start
                or (slot.end - slot.start).total_seconds() != slot.minutes * 60
            ):
                issues.append(
                    problem(
                        task.row,
                        "INVALID_INTERVAL",
                        "Positive whole-minute interval required.",
                        scope="schedule",
                    )
                )
                continue
            days = (slot.end - now).days + 1
            if not 1 <= days <= 3660:
                issues.append(
                    problem(
                        task.row,
                        "CALENDAR_RANGE_LIMIT",
                        "Accepted interval exceeds the validation bound.",
                        scope="schedule",
                    )
                )
                continue
            work = free_ranges(context.hours, now, days, [], 1)
            breaks = break_ranges(context.hours, now, days, policy.breaks)
            if not any(
                w.start <= slot.start and slot.end <= w.end for w in work
            ) or any(slot.start < b.end and b.start < slot.end for b in breaks):
                issues.append(
                    problem(
                        task.row,
                        "OUTSIDE_WORK_HOURS",
                        "Accepted interval must respect work hours and breaks.",
                        scope="schedule",
                    )
                )
            if (
                slot.slot_type == "Flexible"
                and round_up(slot.start, policy.round_minutes, context.hours.time_zone)
                != slot.start
            ):
                issues.append(
                    problem(
                        task.row,
                        "ROUNDING_VIOLATION",
                        "Accepted Flexible start is not aligned.",
                        scope="schedule",
                    )
                )
            accepted.append(slot)
    if len({s.ref for s in accepted}) != len(accepted):
        raise ValueError("DUPLICATE_ACCEPTED_SLOT")
    buffer = timedelta(minutes=context.hours.buffer_minutes)
    ordered = sorted(accepted, key=lambda s: (s.start, s.ref))
    for index, left in enumerate(ordered):
        for right in context.busy + ordered[index + 1 :]:
            if left.start < right.end + buffer and right.start < left.end + buffer:
                issues.append(
                    problem(
                        tasks[left.task_ref].row,
                        "ACCEPTED_SLOT_CONFLICT",
                        "Accepted time conflicts with protected/accepted time or required buffer.",
                        scope="schedule",
                    )
                )
                break
    return issues
