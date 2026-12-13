"""Workbook v2 records and validation. No persistence or scheduling side effects."""

import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time
from decimal import Decimal, InvalidOperation
from typing import Literal
from uuid import UUID
from zoneinfo import ZoneInfo

from metanoia_ai.domain.project_breakdown import task_deadline


@dataclass(frozen=True)
class SourceRef:
    file_id: str
    filename: str
    sheet: str
    row_number: int
    column: str | None = None


@dataclass(frozen=True)
class ImportRow:
    ref: str
    kind: Literal["project", "task", "slot"]
    source: SourceRef
    values: dict[str, str]
    original: dict[str, str]
    selected: bool = True
    unscheduled: bool = False
    convert_to_flexible: bool = False
    cells: dict[str, SourceRef] = field(default_factory=dict)


@dataclass(frozen=True)
class ImportFile:
    file_id: str
    filename: str
    content_hash: str
    rows: list[ImportRow]
    error: str | None = None
    selected: bool = True
    create_new: bool = False


@dataclass(frozen=True)
class Issue:
    code: str
    severity: Literal["warning", "error"]
    blocking_scope: Literal["data", "schedule", "none"]
    entity_ref: str
    source: SourceRef
    message: str
    allowed_actions: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class Interval:
    ref: str
    task_ref: str
    file_id: str
    start: datetime
    end: datetime
    slot_type: str
    source: SourceRef
    flags: tuple[str, ...] = ()

    @property
    def minutes(self) -> int:
        return int((self.end - self.start).total_seconds() // 60)


@dataclass(frozen=True)
class Conflict:
    id: str
    type: str
    left_ref: str
    right_ref: str
    overlap_start: datetime
    overlap_end: datetime
    flags: list[str]


@dataclass(frozen=True)
class Change:
    id: str
    task_ref: str
    action: str
    original_slots: list[Interval]
    proposed_slots: list[Interval]
    reason_codes: list[str]
    estimated_minutes: int
    required_minutes: int
    allocated_minutes: int
    missing_minutes: int


@dataclass(frozen=True)
class BatchDraft:
    batch_id: UUID
    revision: int
    expires_at: datetime
    timezone: str
    server_now: datetime
    files: list[ImportFile]
    domains: list[str]
    projects_left: int | None
    issues: list[Issue]
    conflicts: list[Conflict] = field(default_factory=list)
    changes: list[Change] = field(default_factory=list)
    context_version: str | None = None
    resolved: bool = False
    existing_intervals: list[Interval] = field(default_factory=list)
    calendar_context: dict[str, str] = field(default_factory=dict)
    summary: dict[str, int] = field(default_factory=dict)
    normalized_projects: list[dict[str, str]] = field(default_factory=list)
    normalized_tasks: list[dict[str, str]] = field(default_factory=list)
    capabilities: dict[str, bool] = field(
        default_factory=lambda: {
            "tasks_only_confirm": True,
            "scheduled_confirm": True,
            "safe_confirm_replay": False,
            "durable_resume": False,
        }
    )


@dataclass(frozen=True)
class TaskInput:
    row: ImportRow
    project_ref: str
    milestone: str
    milestone_deadline: date
    domain_id: UUID
    estimated_minutes: int
    deadline: datetime
    release: datetime
    overdue: bool


@dataclass(frozen=True)
class ProjectInput:
    row: ImportRow
    start: date
    deadline: date
    tasks: list[TaskInput]


def key(value: str) -> str:
    return value.strip().casefold()


def parse_day(value: str) -> date:
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        raise ValueError("Use YYYY-MM-DD or an Excel date cell.")
    return date.fromisoformat(value)


def parse_minutes(value: str) -> int:
    try:
        amount = Decimal(value) * 60
        if (
            amount.is_finite()
            and 0 < amount <= 2_147_483_647
            and amount == amount.to_integral_value()
        ):
            return int(amount)
    except InvalidOperation:
        pass
    raise ValueError("Duration must be positive hours with whole-minute precision.")


def local_instant(day: date, clock: str, zone: ZoneInfo) -> datetime:
    if not re.fullmatch(r"\d{2}:\d{2}", clock):
        raise ValueError("Use HH:MM or an Excel time cell.")
    naive = datetime.combine(day, time.fromisoformat(clock))
    candidates = {
        aware.astimezone(UTC)
        for fold in (0, 1)
        if (aware := naive.replace(tzinfo=zone, fold=fold))
        .astimezone(UTC)
        .astimezone(zone)
        .replace(tzinfo=None)
        == naive
    }
    if len(candidates) != 1:
        raise ValueError("Ambiguous or nonexistent local time; revise the interval.")
    return candidates.pop()


def problem(
    row: ImportRow,
    code: str,
    message: str,
    *,
    scope: str = "data",
    warning: bool = False,
    column: str | None = None,
) -> Issue:
    return Issue(
        code,
        "warning" if warning else "error",
        scope,
        row.ref,
        row.cells.get(column, row.source),
        message,
        ["edit", "exclude"],
    )


def validate_files(
    files: list[ImportFile],
    domains: dict[UUID, str],
    zone: ZoneInfo,
    now: datetime,
) -> tuple[list[ProjectInput], list[Interval], list[Issue]]:
    """Validate selected data; excluded parents exclude their descendants."""
    projects, slots, issues = [], [], []
    domain_ids = {key(name): id_ for id_, name in domains.items()}
    hashes: set[str] = set()
    names: set[str] = set()
    for file in files:
        if not file.selected:
            continue
        fallback = SourceRef(file.file_id, file.filename, "", 0)
        if file.error:
            issues.append(
                Issue(
                    file.error,
                    "error",
                    "data",
                    file.file_id,
                    fallback,
                    "Exclude this invalid workbook.",
                    ["exclude"],
                )
            )
            continue
        project_rows = [r for r in file.rows if r.kind == "project"]
        if len(project_rows) != 1:
            issues.append(
                Issue(
                    "ONE_PROJECT_REQUIRED",
                    "error",
                    "data",
                    file.file_id,
                    fallback,
                    "Exactly one Project is required.",
                    ["exclude"],
                )
            )
            continue
        project = project_rows[0]
        if not project.selected:
            continue
        if file.content_hash in hashes and not file.create_new:
            issues.append(
                Issue(
                    "DUPLICATE_FILE",
                    "error",
                    "data",
                    file.file_id,
                    fallback,
                    "Identical file: exclude or confirm create-new.",
                    ["exclude", "create_new"],
                )
            )
        hashes.add(file.content_hash)
        values = project.values
        if key(values.get("name", "")) in names:
            issues.append(
                problem(
                    project,
                    "DUPLICATE_TITLE",
                    "Same project title; no merge will occur.",
                    scope="none",
                    warning=True,
                )
            )
        names.add(key(values.get("name", "")))
        try:
            field_name = "name"
            if not 1 <= len(values.get("name", "").strip()) <= 150:
                raise ValueError("Project Name must contain 1–150 characters.")
            field_name = "description"
            if len(values.get("description", "")) > 1000:
                raise ValueError("Description exceeds 1000 characters.")
            field_name = "deadline"
            deadline = parse_day(values.get("deadline", ""))
            field_name = "start_date"
            start_value = values.get("start_date", "")
            start = (
                parse_day(start_value) if start_value else now.astimezone(zone).date()
            )
            if start > deadline:
                raise ValueError(
                    "Provide Start Date on or before Deadline, including overdue projects."
                )
        except ValueError as error:
            issues.append(
                problem(project, "INVALID_PROJECT", str(error), column=field_name)
            )
            continue
        project_overdue = task_deadline(deadline, zone) < now
        if project_overdue:
            issues.append(
                problem(
                    project,
                    "OVERDUE_PROJECT",
                    "Import unscheduled, edit deadlines or exclude.",
                    scope="none",
                    warning=True,
                )
            )
        rows = [r for r in file.rows if r.kind == "task" and r.selected]
        counts = Counter(key(r.values.get("task_id", "")) for r in rows)
        tasks: dict[str, TaskInput] = {}
        milestones: dict[str, date] = {}
        for row in rows:
            v = row.values
            try:
                code = key(v.get("task_id", ""))
                if not code or len(code) > 100 or counts[code] != 1:
                    issues.append(
                        problem(
                            row,
                            "DUPLICATE_TASK_REF"
                            if counts[code] > 1
                            else "INVALID_TASK_REF",
                            "Task ID must be nonempty and unique within this file.",
                        )
                    )
                    continue
                if not 1 <= len(v.get("name", "").strip()) <= 200:
                    raise ValueError("Task Name must contain 1–200 characters.")
                milestone = v.get("milestone", "").strip()
                if not 1 <= len(milestone) <= 150:
                    raise ValueError("Milestone must contain 1–150 characters.")
                milestone_date = (
                    parse_day(v["milestone_deadline"])
                    if v.get("milestone_deadline")
                    else deadline
                )
                task_date = (
                    parse_day(v["deadline"]) if v.get("deadline") else milestone_date
                )
                if not task_date <= milestone_date <= deadline:
                    raise ValueError(
                        "Task Deadline <= Milestone Deadline <= Project Deadline is required."
                    )
                if (
                    key(milestone) in milestones
                    and milestones[key(milestone)] != milestone_date
                ):
                    raise ValueError(
                        "Inconsistent Milestone Deadline within this project."
                    )
                milestones[key(milestone)] = milestone_date
                domain_id = domain_ids.get(key(v.get("domain", "")))
                if domain_id is None:
                    issues.append(
                        problem(
                            row,
                            "INVALID_DOMAIN",
                            "Choose an active domain from the response.",
                        )
                    )
                    continue
                minutes = parse_minutes(v.get("duration_hours", ""))
                instant = task_deadline(task_date, zone)
                overdue = project_overdue or instant < now
                task = TaskInput(
                    row,
                    project.ref,
                    milestone,
                    milestone_date,
                    domain_id,
                    minutes,
                    instant,
                    max(now, datetime.combine(start, time(), zone).astimezone(UTC)),
                    overdue,
                )
                tasks[code] = task
                if overdue:
                    issues.append(
                        problem(
                            row,
                            "OVERDUE_TASK",
                            "No scheduling proposal for overdue work.",
                            scope="none",
                            warning=True,
                        )
                    )
            except ValueError as error:
                issues.append(problem(row, "INVALID_TASK", str(error)))
        projects.append(ProjectInput(project, start, deadline, list(tasks.values())))
        known = {
            key(r.values.get("task_id", "")) for r in file.rows if r.kind == "task"
        }
        for row in [r for r in file.rows if r.kind == "slot" and r.selected]:
            v = row.values
            task_code = key(v.get("task_id", ""))
            task = tasks.get(task_code)
            if task is None:
                if task_code not in known:
                    issues.append(
                        problem(
                            row,
                            "UNKNOWN_TASK_REF",
                            "Schedule Task ID is not in Tasks.",
                            scope="schedule",
                        )
                    )
                continue
            try:
                slot_type = v.get("slot_type", "")
                if slot_type not in {"Fixed", "Flexible"}:
                    raise ValueError(
                        "Slot Type must be Fixed or Flexible; no default is applied."
                    )
                if task.row.convert_to_flexible:
                    slot_type = "Flexible"
                day = parse_day(v.get("date", ""))
                start_time = local_instant(day, v.get("start_time", ""), zone)
                end_time = local_instant(day, v.get("end_time", ""), zone)
                if end_time <= start_time:
                    raise ValueError(
                        "End Time must be after Start Time on the same day."
                    )
                slot = Interval(
                    row.ref,
                    task.row.ref,
                    file.file_id,
                    start_time,
                    end_time,
                    slot_type,
                    row.source,
                )
                slots.append(slot)
                if task.row.unscheduled:
                    continue
                if task.overdue:
                    continue  # BR19 precedes past-slot handling.
                if start_time < now:
                    issues.append(
                        problem(
                            row,
                            "PAST_FIXED_SLOT"
                            if slot_type == "Fixed"
                            else "PAST_FLEXIBLE_SLOT",
                            "Past interval requires review; elapsed minutes are not worked time.",
                            scope="schedule" if slot_type == "Fixed" else "none",
                            warning=slot_type == "Flexible",
                        )
                    )
                if end_time > task.deadline or start_time < datetime.combine(
                    start, time(), zone
                ):
                    issues.append(
                        problem(
                            row,
                            "DEADLINE_VIOLATION",
                            "Slot lies outside project release/deadline.",
                            scope="schedule",
                        )
                    )
            except ValueError as error:
                issues.append(
                    problem(row, "INVALID_INTERVAL", str(error), scope="schedule")
                )
        for task in tasks.values():
            task_slots = [s for s in slots if s.task_ref == task.row.ref]
            fixed = [s for s in task_slots if s.slot_type == "Fixed"]
            if fixed and (len(fixed) > 1 or len(task_slots) != len(fixed)):
                issues.append(
                    problem(
                        task.row,
                        "UNSUPPORTED_SLOT_INTENT",
                        "Multiple Fixed or mixed slot types require explicit revision/splitting.",
                        scope="schedule",
                    )
                )
    return projects, slots, issues
