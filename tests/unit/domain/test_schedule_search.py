from uuid import uuid4

import pytest

from metanoia_ai.domain.models import ScheduleUnit, TimeRange
from metanoia_ai.domain.schedule_search import search, validate_graph
from tests.unit.application.test_propose_schedule import HOURS, NOW, at


@pytest.mark.parametrize("hybrid", [True, False])
def test_daily_load_and_profile(hybrid):
    domain = uuid4()
    unit = ScheduleUnit(uuid4(), None, "Coding", at(22, 17), 60, None, domain_id=domain)
    free = [TimeRange(at(d, 9), at(d, 17)) for d in (19, 20)]
    result = search(
        [unit],
        free,
        HOURS,
        frozenset(),
        NOW,
        at(23, 17),
        5,
        30,
        180,
        {NOW.date(): 120},
        {domain: frozenset([14])},
        120,
        {},
        True,
        hybrid,
    )
    assert result.slots[0].start == at(20, 14)


def test_graph_cycle():
    a, b = uuid4(), uuid4()
    with pytest.raises(ValueError, match="cycle"):
        validate_graph({a: [b], b: [a]}, {a, b}, {a, b})


def test_solver_avoids_overloading_an_ordered_day():
    pytest.importorskip("ortools.sat.python.cp_model")
    from metanoia_ai.domain.schedule_solver import optimize

    a, b = uuid4(), uuid4()
    groups = {
        key: [ScheduleUnit(key, None, "Task", at(22, 17), 60, None)] for key in (a, b)
    }
    result = optimize(
        groups,
        [TimeRange(at(d, 9), at(d, 17)) for d in (19, 20)],
        HOURS,
        frozenset(),
        NOW,
        at(23, 17),
        5,
        30,
        180,
        {},
        {},
        60,
        {b: [a]},
    )
    assert result is not None
    assert [(s.task_id, s.start.day) for s in result.slots] == [(a, 19), (b, 20)]
