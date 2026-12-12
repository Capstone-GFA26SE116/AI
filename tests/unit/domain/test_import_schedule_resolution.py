from collections import Counter
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal

from metanoia_ai.domain.import_batch import validate_files
from metanoia_ai.domain.import_schedule import detect_conflicts, resolve_schedule
from tests.import_batch_fixtures import (
    DOMAIN,
    DOMAINS,
    NOW,
    POLICY,
    ZONE,
    abc,
    context,
    parsed,
    system,
)


def resolved(files, data=None, *, fill=False, policy=POLICY):
    projects, slots, issues = validate_files(files, DOMAINS, ZONE, NOW)
    return resolve_schedule(
        projects, slots, issues, data or context(), NOW, policy, fill_missing=fill
    )


def test_abc_has_six_original_conflicts_and_eight_hours_without_new_overlap():
    files = abc()
    data = context(busy=[system()])
    conflicts, changes, _ = resolved(files, data)
    assert Counter(c.type for c in conflicts) == {
        "SYSTEM_CONFLICT": 2,
        "INTERNAL_FILE_CONFLICT": 1,
        "CROSS_FILE_CONFLICT": 3,
    }
    assert len(changes) == 4
    assert sum(c.allocated_minutes for c in changes) == 480
    assert not [c for c in changes if c.missing_minutes]
    slots = [s for c in changes for s in c.proposed_slots]
    assert not detect_conflicts(slots, data.busy)
    assert all(s.start >= NOW for s in slots)
    assert all(
        not (s.start.astimezone(ZONE).hour < 13 and s.end.astimezone(ZONE).hour > 12)
        for s in slots
    )
    # Reusing the same imported records in reverse order changes no winner/placement.
    assert resolved(list(reversed(files)), data)[:2] == (conflicts, changes)


def test_adjacent_slots_have_no_overlap_and_buffers_are_separate_constraints():
    file = parsed(
        tasks=[("A", "M", "One", "Coding", 2, ""), ("B", "M", "Two", "Coding", 2, "")],
        slots=[
            ("A", "2026-12-14", "08:00", "10:00", "Flexible"),
            ("B", "2026-12-14", "10:00", "12:00", "Flexible"),
        ],
    )
    conflicts, changes, _ = resolved([file])
    assert not conflicts and all(c.action == "KEEP" for c in changes)
    data = context()
    data = replace(data, hours=replace(data.hours, buffer_minutes=10))
    conflicts, changes, _ = resolved([file], data)
    assert not conflicts and any(c.action == "MOVE" for c in changes)


def test_fixed_system_conflict_requires_manual_action_and_never_moves_fixed():
    fixed = parsed(slots=[("T01", "2026-12-14", "08:00", "10:00", "Fixed")])
    conflicts, changes, _ = resolved([fixed], context(busy=[system()]))
    assert conflicts and changes[0].action == "MANUAL_REQUIRED"
    assert not changes[0].proposed_slots


def test_multiple_fixed_or_mixed_intents_are_blocked():
    for kind in ("Fixed", "Flexible"):
        file = parsed(
            slots=[
                ("T01", "2026-12-14", "08:00", "09:00", "Fixed"),
                ("T01", "2026-12-14", "10:00", "11:00", kind),
            ]
        )
        projects, slots, issues = validate_files([file], DOMAINS, ZONE, NOW)
        assert "UNSUPPORTED_SLOT_INTENT" in {i.code for i in issues}
        assert (
            resolve_schedule(projects, slots, issues, context(), NOW, POLICY)[1][
                0
            ].action
            == "MANUAL_REQUIRED"
        )


def test_capacity_shortage_does_not_shrink_estimates_or_implicitly_partially_schedule():
    file = parsed(
        deadline="2026-12-14",
        tasks=[(f"T{i}", "M", str(i), "Coding", 4, "") for i in range(3)],
    )
    _, changes, issues = resolved([file], fill=True)
    assert sum(c.required_minutes for c in changes) == 720
    assert sum(c.allocated_minutes for c in changes) <= 480
    assert sum(c.missing_minutes for c in changes) >= 240
    assert all(c.allocated_minutes in (0, 240) for c in changes)
    assert "INSUFFICIENT_TIME" in {i.code for i in issues}


def test_horizon_is_uncertainty_and_release_dates_are_respected():
    file = parsed(start="2026-12-22", deadline="2026-12-25")
    _, changes, issues = resolved([file], fill=True)
    assert not changes[0].proposed_slots
    assert "SEARCH_HORIZON_LIMIT" in {i.code for i in issues}
    _, changes, _ = resolved([file], fill=True, policy=replace(POLICY, window_days=14))
    assert changes[0].allocated_minutes == 120
    assert all(
        s.start.astimezone(ZONE).date().isoformat() >= "2026-12-22"
        for s in changes[0].proposed_slots
    )


def test_k_policy_does_not_overwrite_estimate_or_resize_imported_slot():
    file = parsed(slots=[("T01", "2026-12-14", "08:00", "10:00", "Flexible")])
    data = replace(context(free=False), k_by_domain={DOMAIN: Decimal("1.5")})
    _, changes, issues = resolved([file], data)
    change = changes[0]
    assert (
        change.estimated_minutes,
        change.required_minutes,
        change.allocated_minutes,
    ) == (120, 180, 120)
    assert change.proposed_slots[0].minutes == 120
    assert "DURATION_MISMATCH" in {i.code for i in issues}
    assert resolved([file], context())[1][0].required_minutes == 120


def test_no_slot_requires_opt_in_and_protects_unknown_active_timer_end():
    file = parsed()
    assert not resolved([file])[1][0].proposed_slots
    assert resolved([file], fill=True)[1][0].allocated_minutes == 120
    timer = replace(
        system(),
        ref="session:1",
        start=NOW,
        end=NOW + timedelta(days=7),
        flags=("ACTIVE_SESSION_CONFLICT",),
    )
    assert not resolved([file], context(busy=[timer]), fill=True)[1][0].proposed_slots


def test_lunch_and_work_hours_reject_original_and_propose_valid_flexible_time():
    for start, end, code in [
        ("12:00", "14:00", "BREAK_TIME_CONFLICT"),
        ("06:00", "08:00", "OUTSIDE_WORK_HOURS"),
    ]:
        file = parsed(slots=[("T01", "2026-12-15", start, end, "Flexible")])
        _, changes, issues = resolved([file])
        assert code in {i.code for i in issues}
        assert changes[0].action == "MOVE" and changes[0].allocated_minutes == 120


def test_rounding_applies_to_flexible_original_and_optional_fill_does_not_claim_infeasibility():
    _, changes, issues = resolved([parsed()])
    assert changes[0].action == "UNSCHEDULED"
    assert "INSUFFICIENT_TIME" not in {i.code for i in issues}
    file = parsed(slots=[("T01", "2026-12-14", "08:02", "10:02", "Flexible")])
    _, changes, issues = resolved([file])
    assert "ROUNDING_VIOLATION" in {i.code for i in issues}
    assert changes[0].action == "MOVE" and changes[0].allocated_minutes == 120
