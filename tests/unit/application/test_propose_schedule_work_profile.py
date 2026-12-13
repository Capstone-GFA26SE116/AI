from dataclasses import replace
from datetime import timedelta
from decimal import Decimal
from uuid import UUID, uuid4

import pytest

from metanoia_ai.application.reason_writer import TemplateReasonWriter
from metanoia_ai.domain.free_time import FixedTaskTime
from metanoia_ai.domain.memory_text import StopReason
from metanoia_ai.domain.models import TaskType
from metanoia_ai.domain.productive_hours import FocusSample
from tests.unit.application.test_propose_schedule import (
    DOMAIN,
    NOW,
    USER,
    World,
    at,
    planning,
    task,
)

WRITING = uuid4()


class WorkHistory:
    def __init__(self, sessions):
        self.samples = sessions
        self.reads = 0

    async def sessions(self, user_id, since, until, domain_id):
        assert user_id == USER and domain_id is None
        assert (until.date() - since.date()).days == 89
        self.reads += 1
        return self.samples


def completed_sessions(domain, hour, count=5):
    return [
        (
            domain,
            FocusSample(
                start,
                start + timedelta(hours=1),
                StopReason.COMPLETED,
                True,
                TaskType.FLEXIBLE,
            ),
        )
        for day in range(1, count + 1)
        for start in [at(19 - day, hour)]
    ]


def world_with_history(samples, *, plan="Premium", spread=True):
    world = World()
    world.quota.add_subscription(USER, replace(world.subscription, plan_name=plan), NOW)
    history = WorkHistory(samples)
    world.use_case.work_profile = history
    world.use_case.productive_learning_plans = frozenset({"Premium"})
    world.use_case.min_focus_session_minutes = 25
    world.use_case.reason_writer = TemplateReasonWriter()
    world.use_case.spread = spread
    return world, history


@pytest.mark.parametrize("spread", [False, True])
def test_work_profile_prefers_different_periods_for_two_categories(spread):
    world, history = world_with_history(
        [*completed_sessions(DOMAIN, 14), *completed_sessions(WRITING, 9)],
        spread=spread,
    )
    due = at(19, 17)
    coding = task("Coding", deadline=due, task_id=UUID(int=2))
    writing = replace(
        task("Writing", deadline=due, task_id=UUID(int=1)), domain_id=WRITING
    )
    data = replace(
        planning(coding, writing, k=Decimal(1)),
        k_by_domain={DOMAIN: Decimal(1), WRITING: Decimal(1)},
        productive_scores={14: Decimal(1)},
    )

    result = world.run(data)

    assert history.reads == 1
    assert [(slot.task_id, slot.start) for slot in result.slots] == [
        (writing.task_id, at(19, 9)),
        (coding.task_id, at(19, 14)),
    ]
    assert "thường làm tốt loại việc" in result.slots[0].explanation
    assert result.is_feasible


@pytest.mark.parametrize(
    "samples, plan, expected_reads",
    [
        (completed_sessions(DOMAIN, 14, count=4), "Premium", 1),
        (
            [*completed_sessions(DOMAIN, 9), *completed_sessions(DOMAIN, 14)],
            "Premium",
            1,
        ),
        (completed_sessions(DOMAIN, 14), "Pro", 0),
    ],
)
def test_insufficient_tied_or_ineligible_history_uses_general_focus_hours(
    samples, plan, expected_reads
):
    world, history = world_with_history(samples, plan=plan)
    data = replace(planning(task(), k=Decimal(1)), productive_scores={10: Decimal(1)})
    (slot,) = world.run(data).slots
    assert slot.start == at(19, 10)
    assert history.reads == expected_reads


@pytest.mark.parametrize("constraint", ["deadline", "fixed"])
def test_work_profile_does_not_override_hard_constraints(constraint):
    world, _ = world_with_history(completed_sessions(DOMAIN, 14))
    due = at(19, 12 if constraint == "deadline" else 17)
    data = planning(task(deadline=due), k=Decimal(1))
    if constraint == "fixed":
        data = replace(
            data, fixed_tasks=(FixedTaskTime(at(19, 12), at(19, 17), False),)
        )
    (slot,) = world.run(data).slots
    assert (slot.start, slot.end) == (at(19, 9), at(19, 10))


@pytest.mark.parametrize("spread", [False, True])
def test_falls_back_to_baseline_when_profile_would_crowd_out_another_task(spread):
    world, _ = world_with_history(completed_sessions(DOMAIN, 14), spread=spread)
    first = task("Short earlier task", deadline=at(19, 14), minutes=60)
    second = replace(
        task("Two-hour task", deadline=at(19, 15), minutes=120), domain_id=WRITING
    )
    data = replace(
        planning(first, second, k=Decimal(1)),
        k_by_domain={DOMAIN: Decimal(1), WRITING: Decimal(1)},
        fixed_tasks=(
            FixedTaskTime(at(19, 10), at(19, 12), False),
            FixedTaskTime(at(19, 14), at(19, 17), False),
        ),
    )
    result = world.run(data)

    assert result.is_feasible
    assert [(slot.task_id, slot.start, slot.end) for slot in result.slots] == [
        (first.task_id, at(19, 9), at(19, 10)),
        (second.task_id, at(19, 12), at(19, 14)),
    ]
