"""Multi-workbook review and atomic import of explicitly accepted schedules."""

from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from hashlib import sha256
from uuid import UUID, uuid4, uuid5
from zoneinfo import ZoneInfo

from metanoia_ai.application.ports.excel_plan_repository import ExcelPlanRepository
from metanoia_ai.application.ports.import_batch import DraftSigner, ImportContextReader
from metanoia_ai.application.ports.project_chat_repository import NewMilestone, NewTask
from metanoia_ai.application.ports.project_import_repository import NewProject
from metanoia_ai.application.use_cases.list_chat_history import UserNotFoundError
from metanoia_ai.domain.import_batch import (
    BatchDraft,
    ImportFile,
    Interval,
    Issue,
    ProjectInput,
    SourceRef,
    key,
    validate_files,
)
from metanoia_ai.domain.import_schedule import (
    ImportSchedulingPolicy,
    resolve_schedule,
    validate_approval,
)
from metanoia_ai.domain.project_import import MAX_IMPORT_PROJECTS, projects_left


class BatchError(ValueError):
    def __init__(
        self, code: str, status: int = 422, issues: list[Issue] | None = None
    ) -> None:
        self.code, self.status, self.issues = code, status, issues or []
        super().__init__(code)


@dataclass(frozen=True)
class BatchReview:
    draft: BatchDraft
    token: str


@dataclass(frozen=True)
class Edit:
    entity_ref: str
    field: str
    value: str | bool


@dataclass(frozen=True)
class BatchResult:
    projects: list[dict[str, str]]
    tasks: list[dict[str, str]]
    milestone_count: int
    task_count: int
    approved_slot_count: int = 0
    result_status: str = "imported_unscheduled"
    safe_confirm_replay: bool = False
    warnings: tuple[str, ...] = (
        "ORIGINAL_SLOTS_NOT_PERSISTED",
        "CONFIRM_REPLAY_UNAVAILABLE",
    )
    approved_slots: list[dict[str, str]] = field(default_factory=list)
    unscheduled_task_refs: list[str] = field(default_factory=list)


def apply_edits(files: list[ImportFile], edits: list[Edit]) -> list[ImportFile]:
    """Only editable cells/decisions can change; signed sources and originals stay intact."""
    result = list(files)
    fields = {
        "project": {"name", "description", "start_date", "deadline"},
        "task": {
            "task_id",
            "milestone",
            "name",
            "domain",
            "duration_hours",
            "deadline",
            "milestone_deadline",
        },
        "slot": {"task_id", "date", "start_time", "end_time", "slot_type"},
    }
    for edit in edits:
        found = False
        for index, file in enumerate(result):
            if file.file_id == edit.entity_ref:
                if (
                    edit.field not in {"selected", "create_new"}
                    or type(edit.value) is not bool
                ):
                    raise BatchError("INVALID_EDIT")
                result[index] = replace(file, **{edit.field: edit.value})
                found = True
                break
            for row_index, row in enumerate(file.rows):
                if row.ref != edit.entity_ref:
                    continue
                if edit.field in {"selected", "unscheduled", "convert_to_flexible"}:
                    if type(edit.value) is not bool or (
                        edit.field != "selected" and row.kind != "task"
                    ):
                        raise BatchError("INVALID_EDIT")
                    changed = replace(row, **{edit.field: edit.value})
                elif (
                    edit.field in fields[row.kind]
                    and isinstance(edit.value, str)
                    and len(edit.value) <= 4096
                ):
                    changed = replace(
                        row, values={**row.values, edit.field: edit.value.strip()}
                    )
                else:
                    raise BatchError("INVALID_EDIT")
                rows = list(file.rows)
                rows[row_index] = changed
                result[index] = replace(file, rows=rows)
                found = True
                break
            if found:
                break
        if not found:
            raise BatchError("UNKNOWN_EDIT_REF")
    return result


class ImportBatch:
    def __init__(
        self,
        repo: ExcelPlanRepository,
        context: ImportContextReader,
        signer: DraftSigner,
        *,
        now: Callable[[], datetime],
        policy: ImportSchedulingPolicy | None = None,
        ttl_minutes: int = 30,
    ) -> None:
        self.repo, self.context, self.signer = repo, context, signer
        self.now, self.policy, self.ttl_minutes = (
            now,
            policy or ImportSchedulingPolicy(),
            ttl_minutes,
        )

    def _verify(self, user: UUID, review: BatchReview, now: datetime) -> BatchDraft:
        if not self.signer.verify(user, review.draft, review.token, now):
            raise BatchError("INVALID_OR_EXPIRED_DRAFT", 404)
        return review.draft

    def _review(self, user: UUID, draft: BatchDraft) -> BatchReview:
        try:
            return BatchReview(draft, self.signer.sign(user, draft))
        except ValueError as error:
            raise BatchError("DRAFT_SIZE_LIMIT") from error

    async def _validate(
        self, user: UUID, files: list[ImportFile], now: datetime, *, lock: bool = False
    ) -> tuple[
        ZoneInfo,
        dict[UUID, str],
        int | None,
        list[ProjectInput],
        list[Interval],
        list[Issue],
    ]:
        zone = await self.repo.time_zone(user)
        if zone is None:
            raise UserNotFoundError(str(user))
        domains = await self.repo.active_domains()
        allowance = await self.repo.allowance(user, lock=lock)
        projects, slots, issues = validate_files(files, domains, zone, now)
        left = projects_left(allowance.limit, allowance.used)
        if len(projects) > MAX_IMPORT_PROJECTS or (
            left is not None and len(projects) > left
        ):
            issues.append(
                Issue(
                    "PROJECT_LIMIT",
                    "error",
                    "data",
                    "batch",
                    SourceRef("", "", "", 0),
                    "Deselect projects to fit your plan.",
                    ["exclude"],
                )
            )
        return zone, domains, left, projects, slots, issues

    async def preview(self, user: UUID, files: list[ImportFile]) -> BatchReview:
        now = self.now()
        zone, domains, left, projects, slots, issues = await self._validate(
            user, files, now
        )
        if not any(f.error is None for f in files):
            raise BatchError("NO_VALID_WORKBOOK", issues=issues)
        return self._review(
            user,
            BatchDraft(
                uuid4(),
                1,
                now + timedelta(minutes=self.ttl_minutes),
                str(zone),
                now,
                files,
                list(domains.values()),
                left,
                issues,
                **self._normalized(projects, slots),
            ),
        )

    @staticmethod
    def _normalized(projects: list[ProjectInput], slots: list[Interval]) -> dict:
        return {
            "normalized_projects": [
                {
                    "project_ref": p.row.ref,
                    "start_date": p.start.isoformat(),
                    "deadline": p.deadline.isoformat(),
                }
                for p in projects
            ],
            "normalized_tasks": [
                {
                    "task_ref": t.row.ref,
                    "project_ref": t.project_ref,
                    "effective_deadline": t.deadline.isoformat(),
                    "milestone_deadline": t.milestone_deadline.isoformat(),
                    "release": t.release.isoformat(),
                    "estimated_minutes": str(t.estimated_minutes),
                    "overdue": str(t.overdue).lower(),
                }
                for p in projects
                for t in p.tasks
            ],
            "summary": {
                "selected_projects": len(projects),
                "selected_tasks": sum(len(p.tasks) for p in projects),
                "selected_slots": len(slots),
            },
        }

    async def _resolved(
        self,
        user: UUID,
        draft: BatchDraft,
        files: list[ImportFile],
        now: datetime,
        fill_missing: bool,
    ) -> BatchDraft:
        zone, domains, left, projects, slots, issues = await self._validate(
            user, files, now
        )
        end = max(
            [now + timedelta(days=self.policy.window_days)]
            + [s.end for s in slots if s.start >= now]
        )
        if end > now + timedelta(days=3660):
            raise BatchError("CALENDAR_RANGE_LIMIT")
        data = await self.context.read(user, now, end, now)
        if str(data.hours.time_zone) != str(zone):
            raise BatchError("STALE_CONTEXT", 409)
        if not data.calendar_synced:
            issues.append(
                Issue(
                    "CALENDAR_SYNC_STALE",
                    "warning",
                    "none",
                    "batch",
                    SourceRef("", "", "system", 0),
                    "External calendar may be out of date.",
                    [],
                )
            )
        if data.active_session_refs:
            issues.append(
                Issue(
                    "ACTIVE_SESSION_UNCERTAIN_END",
                    "warning",
                    "schedule",
                    "batch",
                    SourceRef("", "", "system", 0),
                    "Scheduling deferred while a focus timer has no guaranteed end.",
                    ["unscheduled", "resolve_after_timer_ends"],
                )
            )
        # Version excludes clock-derived active-session bounds, but includes their IDs.
        snapshot = (
            str(zone),
            str(data.hours),
            left,
            sorted((str(k), v) for k, v in domains.items()),
            data.is_free,
            data.calendar_synced,
            data.active_session_refs,
            sorted(
                (s.ref, s.start.isoformat(), s.end.isoformat())
                for s in data.busy
                if s.ref not in data.active_session_refs
            ),
            sorted((str(k), str(v)) for k, v in data.k_by_domain.items()),
            sorted((str(k), str(v)) for k, v in data.productive_scores.items()),
            str(self.policy),
        )
        version = sha256(repr(snapshot).encode()).hexdigest()
        conflicts, changes, extra = resolve_schedule(
            projects, slots, issues, data, now, self.policy, fill_missing=fill_missing
        )
        return replace(
            draft,
            revision=draft.revision + 1,
            timezone=str(zone),
            server_now=now,
            files=files,
            domains=list(domains.values()),
            projects_left=left,
            issues=issues + extra,
            conflicts=conflicts,
            changes=changes,
            context_version=version,
            resolved=True,
            existing_intervals=data.busy,
            calendar_context={
                "day_start": str(data.hours.day_start),
                "day_end": str(data.hours.day_end),
                "works_on_weekend": str(data.hours.works_on_weekend).lower(),
                "buffer_minutes": str(data.hours.buffer_minutes),
                "search_end": (
                    now + timedelta(days=self.policy.window_days)
                ).isoformat(),
                "breaks": ",".join(f"{b.start}-{b.end}" for b in self.policy.breaks),
            },
            **{
                **self._normalized(projects, slots),
                "summary": {
                    **self._normalized(projects, slots)["summary"],
                    "conflict_pairs": len(conflicts),
                    "required_minutes": sum(c.required_minutes for c in changes),
                    "allocated_minutes": sum(c.allocated_minutes for c in changes),
                    "missing_minutes": sum(c.missing_minutes for c in changes),
                },
            },
        )

    async def resolve(
        self,
        user: UUID,
        review: BatchReview,
        edits: list[Edit],
        *,
        fill_missing: bool = False,
    ) -> BatchReview:
        now = self.now()
        draft = self._verify(user, review, now)
        files = apply_edits(draft.files, edits)
        return self._review(
            user, await self._resolved(user, draft, files, now, fill_missing)
        )

    async def confirm(
        self,
        user: UUID,
        review: BatchReview,
        request_id: UUID,
        *,
        allow_unscheduled: bool,
        schedule: bool = False,
    ) -> BatchResult:
        now = self.now()
        draft = self._verify(user, review, now)
        if not schedule and not allow_unscheduled:
            raise BatchError("EXPLICIT_UNSCHEDULED_REQUIRED")
        if not draft.resolved:
            raise BatchError("REVIEW_REQUIRED", 409)
        transaction = (
            self.repo.approved_transaction if schedule else self.repo.transaction
        )
        async with transaction():
            # Lock waits can cross a slot start or token expiry: validate at the
            # actual start of the guarded operation, not before waiting for locks.
            now = self.now()
            self._verify(user, review, now)
            # A stable anchor catches changed-payload reuse too. There is no durable
            # result ledger: repeats fail closed rather than pretend to replay.
            anchor = uuid5(user, f"import-batch-v2:{request_id}")
            await self.repo.allowance(user, lock=True)
            if await self.repo.existing_projects(user, [anchor]):
                raise BatchError("CONFIRM_REPLAY_UNAVAILABLE", 409)
            current = await self._resolved(user, draft, draft.files, now, False)
            if current.context_version != draft.context_version:
                raise BatchError("STALE_CONTEXT", 409)
            _, _, _, projects, _, issues = await self._validate(user, draft.files, now)
            errors = [
                i
                for i in issues
                if i.blocking_scope == "data" and i.severity == "error"
            ]
            if errors:
                raise BatchError(
                    "INVALID_BATCH",
                    409 if any(i.code == "PROJECT_LIMIT" for i in errors) else 422,
                    errors,
                )
            if not projects:
                raise BatchError("EMPTY_SELECTION")
            # New overdue outcomes must be reviewed after time crosses the cutoff.
            previous = {
                (i.entity_ref, i.code)
                for i in draft.issues
                if i.code in {"OVERDUE_PROJECT", "OVERDUE_TASK"}
            }
            latest = {
                (i.entity_ref, i.code)
                for i in issues
                if i.code in {"OVERDUE_PROJECT", "OVERDUE_TASK"}
            }
            if previous != latest:
                raise BatchError("STALE_CONTEXT", 409)
            accepted = (
                [s for c in draft.changes for s in c.proposed_slots] if schedule else []
            )
            by_task = {t.row.ref: t for p in projects for t in p.tasks}
            context = None
            if schedule:
                end = max(
                    [now + timedelta(days=self.policy.window_days)]
                    + [s.end for s in accepted]
                )
                context = await self.context.read(user, now, end, now)
                try:
                    schedule_issues = validate_approval(
                        projects,
                        draft.changes,
                        context,
                        now,
                        self.policy,
                        allow_unscheduled=allow_unscheduled,
                    )
                except ValueError as error:
                    raise BatchError("INVALID_ACCEPTED_SCHEDULE") from error
                if schedule_issues:
                    stale = any(
                        i.code in {"STALE_SLOT_TIME", "ACCEPTED_SLOT_CONFLICT"}
                        for i in schedule_issues
                    )
                    raise BatchError(
                        "STALE_CONTEXT" if stale else "INVALID_ACCEPTED_SCHEDULE",
                        409 if stale else 422,
                        schedule_issues,
                    )
            for file in draft.files:
                for task in [
                    t
                    for p in projects
                    for t in p.tasks
                    if t.row.source.file_id == file.file_id
                ]:
                    fixed_intent = any(
                        r.kind == "slot"
                        and r.original.get("slot_type") == "Fixed"
                        and key(r.original.get("task_id", ""))
                        == key(task.row.original.get("task_id", ""))
                        for r in file.rows
                    )
                    accepted_fixed = any(
                        s.task_ref == task.row.ref and s.slot_type == "Fixed"
                        for s in accepted
                    )
                    if (
                        fixed_intent
                        and not task.row.convert_to_flexible
                        and not accepted_fixed
                    ):
                        raise BatchError("EXPLICIT_FIXED_CONVERSION_REQUIRED")
            created, saved_tasks = [], []
            task_ids = {}
            milestone_count = 0
            for index, project in enumerate(sorted(projects, key=lambda p: p.row.ref)):
                project_id = anchor if index == 0 else uuid5(anchor, project.row.ref)
                await self.repo.create_plan_project(
                    user,
                    project_id,
                    NewProject(
                        project.row.values["name"].strip(),
                        project.row.values.get("description", "").strip() or None,
                        project.start,
                        project.deadline,
                    ),
                )
                created.append(
                    {"project_ref": project.row.ref, "project_id": str(project_id)}
                )
                milestones = {}
                for task in project.tasks:
                    name = key(task.milestone)
                    if name not in milestones:
                        milestones[name] = await self.repo.add_milestone(
                            user,
                            project_id,
                            NewMilestone(
                                task.milestone,
                                task.milestone_deadline,
                                len(milestones) + 1,
                            ),
                        )
                        milestone_count += 1
                    task_id = await self.repo.add_task(
                        user,
                        project_id,
                        NewTask(
                            milestones[name],
                            task.row.values["name"].strip(),
                            task.domain_id,
                            task.deadline,
                            task.estimated_minutes,
                            None,
                        ),
                    )
                    saved_tasks.append(
                        {"task_ref": task.row.ref, "task_id": str(task_id)}
                    )
                    task_ids[task.row.ref] = task_id
            approved_slots = []
            if schedule:
                assert context is not None
                for ref in sorted({s.task_ref for s in accepted}):
                    task_slots = [s for s in accepted if s.task_ref == ref]
                    fixed = (
                        task_slots[0] if task_slots[0].slot_type == "Fixed" else None
                    )
                    await self.repo.approve_imported_task(
                        user,
                        task_ids[ref],
                        fixed.start if fixed else None,
                        fixed.end if fixed else None,
                    )
                    for slot in task_slots:
                        task = by_task[ref]
                        k = (
                            None
                            if fixed or context.is_free
                            else context.k_by_domain.get(
                                task.domain_id, self.policy.initial_k
                            )
                        )
                        slot_id = uuid5(anchor, f"approved:{slot.ref}")
                        await self.repo.add_approved_slot(
                            user,
                            slot_id,
                            task_ids[ref],
                            slot.start,
                            slot.end,
                            k,
                            "Imported schedule reviewed and approved by the user.",
                        )
                        approved_slots.append(
                            {
                                "slot_ref": slot.ref,
                                "slot_id": str(slot_id),
                                "task_id": str(task_ids[ref]),
                                "start": slot.start.isoformat(),
                                "end": slot.end.isoformat(),
                                "status": "Approved",
                            }
                        )
            unscheduled = [
                ref for ref in task_ids if not any(s.task_ref == ref for s in accepted)
            ]
            return BatchResult(
                created,
                saved_tasks,
                milestone_count,
                len(saved_tasks),
                approved_slot_count=len(approved_slots),
                result_status="imported_with_schedule"
                if approved_slots
                else "imported_unscheduled",
                warnings=(
                    ("GOOGLE_SYNC_NOT_REQUESTED", "CONFIRM_REPLAY_UNAVAILABLE")
                    if approved_slots
                    else ("ORIGINAL_SLOTS_NOT_PERSISTED", "CONFIRM_REPLAY_UNAVAILABLE")
                ),
                approved_slots=approved_slots,
                unscheduled_task_refs=unscheduled,
            )
