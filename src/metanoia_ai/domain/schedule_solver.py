"""Optional bounded CP-SAT candidate. The caller always retains a greedy plan."""

import logging
from collections import defaultdict
from datetime import timedelta

from .models import Placement, ScheduleWarning, SplitReason, TimeRange, WarningType
from .planner import (
    PlanResult,
    after,
    block_sizes,
    free_minutes_before,
    minutes_between,
    take,
    to_slot,
)


def optimize(
    groups,
    free,
    hours,
    productive,
    now,
    window_end,
    step,
    min_chunk,
    max_block,
    existing,
    preferred,
    capacity,
    graph,
):
    try:
        from ortools.sat.python import cp_model
    except (ImportError, OSError):
        logging.getLogger(__name__).warning(
            "Hybrid scheduler unavailable, using fast plan"
        )
        return None
    base = now.replace(second=0, microsecond=0)
    minute = timedelta(minutes=1)
    horizon = minutes_between(base, max(g.end for g in free))
    model = cp_model.CpModel()
    present = {key: model.new_bool_var("") for key in groups}
    totals = {key: sum(u.minutes for u in units) for key, units in groups.items()}
    starts = {}
    ends = {}
    parts = []
    intervals = []
    loads = defaultdict(list)
    rewards = []
    delays = []
    choices = 0
    for key, units in groups.items():
        enabled = present[key]
        for u in units:
            sizes = block_sizes(u.minutes, max_block, min_chunk)
            if len(parts) + len(sizes) > 80:
                return None
            for i, size in enumerate(sizes, 1):
                start = model.new_int_var(0, horizon, "")
                end = start + size
                model.add(start == 0).only_enforce_if(~enabled)
                intervals.append(
                    model.new_optional_fixed_size_interval_var(
                        start, size + hours.buffer_minutes, enabled, ""
                    )
                )
                if key in ends:
                    model.add(start >= ends[key]).only_enforce_if(enabled)
                starts.setdefault(key, start)
                ends[key] = end
                options = []
                for gap in free:
                    latest = min(gap.end, u.deadline) - size * minute
                    if latest < gap.start:
                        continue
                    first = minutes_between(base, gap.start)
                    last = minutes_between(base, latest)
                    local = gap.start.astimezone(hours.time_zone)
                    focus = preferred.get(u.domain_id, ())
                    # Each option is a range of aligned starts in the same hour.
                    tick = first
                    while tick <= last:
                        wall = (base + tick * minute).astimezone(hours.time_zone)
                        limit = (
                            min(last, tick + 59 - wall.minute)
                            if focus or productive
                            else last
                        )
                        valid = model.new_bool_var("")
                        offset = model.new_int_var(
                            (tick - first) // step, (limit - first) // step, ""
                        )
                        model.add(start == first + offset * step).only_enforce_if(valid)
                        options.append(valid)
                        loads[local.date()].append(size * valid)
                        rewards.append(
                            size
                            * (
                                2 * int(wall.hour in focus)
                                + int(wall.hour in productive)
                            )
                            * valid
                        )
                        choices += 1
                        if choices > 4000:
                            return None
                        tick = first + ((limit - first) // step + 1) * step
                model.add(sum(options) == enabled)
                parts.append((u, start, size, i, len(sizes)))
                delays.append(start)
    for key, parents in graph.items():
        for p in parents:
            model.add(present[key] <= present[p])
            model.add(starts[key] >= ends[p]).only_enforce_if(present[key])
    model.add_no_overlap(intervals)
    total = sum(totals.values())
    excess = []
    if capacity:
        for day, terms in loads.items():
            over = model.new_int_var(0, total, "")
            model.add(over >= sum(terms) - max(0, capacity - existing.get(day, 0)))
            excess.append(over)
    coverage = sum((total + 1 + totals[k]) * v for k, v in present.items())
    model.maximize(
        coverage * (total + 1)
        - sum(excess)
        + (sum(rewards) - sum(delays) * (1.0 / (1.0 + len(parts) * horizon)))
        * (1.0 / (3.0 * total + 2))
    )
    solver = cp_model.CpSolver()
    solver.parameters.max_time_in_seconds = 0.25
    solver.parameters.num_search_workers = 1
    if solver.solve(model) not in (cp_model.FEASIBLE, cp_model.OPTIMAL):
        return None
    slots = []
    warnings = []
    for u, start, size, i, count in parts:
        if solver.value(present[u.task_id]):
            a = base + solver.value(start) * minute
            slots.append(
                to_slot(
                    u,
                    TimeRange(a, a + size * minute),
                    Placement.OPTIMIZED,
                    i,
                    count,
                    SplitReason.LONG_WORK,
                )
            )
    remaining = list(free)
    for slot in slots:
        remaining = take(remaining, slot, hours, step)
    for key, units in groups.items():
        if solver.value(present[key]):
            continue
        due = units[0].deadline
        if any(not solver.value(present[p]) for p in graph.get(key, ())):
            warning = ScheduleWarning(WarningType.PREVIOUS_TASK_UNSCHEDULED, key)
        elif due <= now:
            warning = ScheduleWarning(WarningType.OVERDUE, key)
        elif due > window_end:
            warning = ScheduleWarning(
                WarningType.BEYOND_WINDOW,
                key,
                needed_minutes=totals[key],
                day=due.astimezone(hours.time_zone).date(),
            )
        else:
            warning = ScheduleWarning(
                WarningType.NOT_ENOUGH_TIME,
                key,
                needed_minutes=totals[key],
                free_minutes=free_minutes_before(
                    after(
                        remaining,
                        max(
                            (s.end for s in slots if s.task_id in graph.get(key, ())),
                            default=now,
                        ),
                    ),
                    due,
                ),
            )
        warnings.append(warning)
    return PlanResult(tuple(sorted(slots, key=lambda s: s.start)), tuple(warnings))
