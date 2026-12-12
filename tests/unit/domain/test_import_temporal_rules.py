from dataclasses import replace
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from metanoia_ai.domain.import_batch import local_instant, parse_day, validate_files
from metanoia_ai.domain.import_schedule import resolve_schedule
from tests.import_batch_fixtures import DOMAINS, NOW, POLICY, ZONE, context, parsed


@pytest.mark.parametrize(
    "slot_type,code", [("Flexible", "PAST_FLEXIBLE_SLOT"), ("Fixed", "PAST_FIXED_SLOT")]
)
def test_past_slot_rules_and_full_duration(slot_type, code):
    file = parsed(slots=[("T01", "2026-12-13", "08:00", "10:00", slot_type)])
    projects, slots, issues = validate_files([file], DOMAINS, ZONE, NOW)
    assert code in {i.code for i in issues}
    _, changes, _ = resolve_schedule(projects, slots, issues, context(), NOW, POLICY)
    change = changes[0]
    if slot_type == "Flexible":
        assert change.action == "MOVE" and change.allocated_minutes == 120
        assert all(s.start >= NOW for s in change.proposed_slots)
    else:
        assert change.action == "MANUAL_REQUIRED" and not change.proposed_slots


def test_overdue_precedes_past_slot_and_past_start_is_valid():
    old = parsed(
        deadline="2026-12-13", slots=[("T01", "2026-12-13", "08:00", "10:00", "Fixed")]
    )
    projects, slots, issues = validate_files([old], DOMAINS, ZONE, NOW)
    assert {i.code for i in issues} == {"OVERDUE_PROJECT", "OVERDUE_TASK"}
    assert not resolve_schedule(projects, slots, issues, context(), NOW, POLICY)[1][
        0
    ].proposed_slots
    projects, _, issues = validate_files([parsed()], DOMAINS, ZONE, NOW)
    assert not issues
    assert projects[0].start.isoformat() == "2026-12-01"


def test_strict_overdue_and_partially_elapsed_boundaries():
    equal = datetime(2026, 12, 15, 23, 59, tzinfo=ZONE).astimezone(UTC)
    assert not validate_files([parsed()], DOMAINS, ZONE, equal)[0][0].tasks[0].overdue
    assert (
        validate_files([parsed()], DOMAINS, ZONE, equal + timedelta(microseconds=1))[0][
            0
        ]
        .tasks[0]
        .overdue
    )
    file = parsed(slots=[("T01", "2026-12-14", "07:30", "09:30", "Flexible")])
    projects, slots, issues = validate_files([file], DOMAINS, ZONE, NOW)
    change = resolve_schedule(projects, slots, issues, context(), NOW, POLICY)[1][0]
    assert change.allocated_minutes == 120 and change.proposed_slots[0].start >= NOW


def test_fixed_conversion_is_explicit_and_preserves_original():
    file = parsed(slots=[("T01", "2026-12-13", "08:00", "10:00", "Fixed")])
    row = replace(file.rows[1], convert_to_flexible=True)
    file = replace(file, rows=[file.rows[0], row, file.rows[2]])
    _, slots, issues = validate_files([file], DOMAINS, ZONE, NOW)
    assert slots[0].slot_type == "Flexible"
    assert file.rows[2].original["slot_type"] == "Fixed"
    assert "PAST_FIXED_SLOT" not in {i.code for i in issues}


@pytest.mark.parametrize(
    "clock,day", [("02:30", "2026-03-08"), ("01:30", "2026-11-01")]
)
def test_dst_nonexistent_and_ambiguous_times_are_rejected(clock, day):
    with pytest.raises(ValueError):
        local_instant(parse_day(day), clock, ZoneInfo("America/New_York"))
