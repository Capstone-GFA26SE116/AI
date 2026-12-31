"""Compare feasible calendars using the same adjusted minutes and free ranges."""

import logging
from collections import Counter
from collections.abc import Mapping, Sequence
from datetime import date, datetime
from graphlib import CycleError, TopologicalSorter
from uuid import UUID

from .models import ScheduleUnit, TimeRange, WorkingHours
from .planner import (
    PlanResult,
    minutes_between,
    minutes_in_hours,
    order_units,
    plan_schedule,
    total_minutes_by_task,
)

Graph = Mapping[UUID, Sequence[UUID]]


def validate_graph(graph: Graph, selected: set[UUID], eligible: set[UUID]) -> None:
    refs = set(graph).union(*graph.values())
    if not refs <= selected & eligible:
        raise ValueError(
            "Select only available tasks and their prerequisites. Refresh the project and try again."
        )
    try:
        TopologicalSorter(graph).prepare()
    except CycleError as exc:
        raise ValueError("Tasks cannot depend on themselves or form a cycle.") from exc


def ready_order(priority: Sequence[UUID], graph: Graph) -> list[UUID]:
    ranks = {key: i for i, key in enumerate(priority)}
    sorter = TopologicalSorter({key: graph.get(key, ()) for key in priority})
    sorter.prepare()
    result = []
    ready = []
    while sorter.is_active():
        ready.extend(sorter.get_ready())
        key = min(ready, key=ranks.__getitem__)
        ready.remove(key)
        result.append(key)
        sorter.done(key)
    return result


def search(
    units: list[ScheduleUnit],
    free: Sequence[TimeRange],
    hours: WorkingHours,
    productive: frozenset[int],
    now: datetime,
    window_end: datetime,
    round_minutes: int,
    min_chunk: int,
    max_block: int | None,
    existing: Mapping[date, int],
    preferred: Mapping[UUID, frozenset[int]],
    capacity: int | None,
    graph: Graph,
    spread: bool,
    hybrid: bool,
) -> PlanResult:
    groups: dict[UUID, list[ScheduleUnit]] = {}
    for u in order_units(units):
        groups.setdefault(u.task_id, []).append(u)
    totals = total_minutes_by_task(units)
    zone = hours.time_zone

    def score(plan: PlanResult) -> tuple[int, ...]:
        load = Counter(existing)
        placed: Counter[UUID] = Counter()
        focus = peak = switches = delay = 0
        previous = None
        for slot in plan.slots:
            u = groups[slot.task_id][0]
            day = slot.start.astimezone(zone).date()
            length = slot.end - slot.start
            minutes = minutes_between(slot.start, slot.end)
            load[day] += minutes
            placed[slot.task_id] += minutes
            focus += minutes_in_hours(
                slot.start,
                length,
                zone,
                preferred.get(u.domain_id, frozenset()) if u.domain_id else frozenset(),
            )
            peak += minutes_in_hours(slot.start, length, zone, productive)
            context = (u.project_id, u.domain_id)
            switches += int(
                previous is not None
                and previous != (day, context)
                and previous[0] == day
            )
            previous = (day, context)
            delay += minutes_between(now, slot.start)
        excess = sum(max(0, m - capacity) for m in load.values()) if capacity else 0
        return (
            sum(placed[k] == v for k, v in totals.items()),
            sum(placed.values()),
            -excess,
            focus,
            peak,
            -switches,
            -len(plan.slots),
            -delay,
        )

    def candidate(priority: list[UUID], balance: bool, personal: bool) -> PlanResult:
        return plan_schedule(
            units,
            free,
            hours,
            productive if personal else frozenset(),
            now=now,
            window_end=window_end,
            round_minutes=round_minutes,
            min_chunk_minutes=min_chunk,
            max_block_minutes=max_block,
            existing_load=existing,
            spread=balance,
            preferred_hours_by_domain=preferred if personal else {},
            priority=ready_order(priority, graph) if priority else (),
            dependencies=graph,
        )

    def scarcity(key: UUID) -> int:
        deadline = groups[key][0].deadline
        return sum(
            minutes_between(g.start, min(g.end, deadline)) >= totals[key] for g in free
        )

    plans = [candidate(list(groups) if graph else [], spread, True)]
    for priority in dict.fromkeys(
        [
            tuple(groups),
            tuple(sorted(groups, key=scarcity)),
            tuple(sorted(groups, key=lambda k: -totals[k])),
            tuple(sorted(groups, key=totals.__getitem__)),
        ]
    ):
        plans.append(candidate(list(priority), False, False))
    if spread and not graph:
        plans.append(candidate(list(groups), True, True))
    best = max(plans, key=score)
    if hybrid and free and len(units) <= 64 and len(groups) <= 40:
        from .schedule_solver import optimize

        try:
            improved = optimize(
                groups,
                free,
                hours,
                productive,
                now,
                window_end,
                round_minutes,
                min_chunk,
                max_block,
                existing,
                preferred,
                capacity,
                graph,
            )
        except (RuntimeError, ValueError, OverflowError, ImportError, OSError) as exc:
            logging.getLogger(__name__).warning(
                "Solver unavailable (%s), using fast plan", type(exc).__name__
            )
            return best
        if improved and score(improved) > score(best):
            return improved
    return best
