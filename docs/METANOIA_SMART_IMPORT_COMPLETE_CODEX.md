# METANOIA — Multi-Project Excel Import with Smart Scheduling

## Standalone implementation specification for Codex

**Implementation baseline:** The user has explicitly confirmed that the previous V1 specification has NOT been implemented. Start from the actual existing repository and legacy Excel import; do not assume any V1/V2 batch endpoints, DTOs, tables, UI, tests or scheduling adapter already exist. This single document supersedes all earlier proposed import specifications. No earlier Markdown file is required. The term “v2” below identifies the new template/feature relative to legacy import, not a prerequisite implementation.

**Approved scope:** BR01–BR22; one workbook = one project; multi-file upload; Project/Tasks/optional Schedule; all three conflict origins detected before any rescheduling; protect existing calendar, Fixed slots and active Focus Sessions; support explicit unscheduled imports and the four temporal rules. Preserve existing APIs. No database schema modifications or migrations. Technical choices and proposed endpoints remain subject to repository inspection; report blockers rather than silently changing approved rules.

## Execution instructions

Read this entire document before coding. Inspect AGENTS.md and the actual repository, then implement the feature from scratch on top of reusable existing components, in the order specified in Part A. Complete backend/API contract first, then integrate frontend against actual OpenAPI, then execute applicable tests in Part C. Do not stop at a plan if implementation is possible. If services or repository components are missing, implement independently safe portions and report exact blockers. Do not invent successful tests or assume the new APIs are running. Do not modify unrelated behavior or database schema. Report exact startup commands, changed files, actual test outcomes and remaining limitations. The earlier V1 multi-project-per-workbook proposal is explicitly out of scope; legacy existing functionality must remain compatible.

## Contents

- Part A — Backend and shared API specification (BR01–BR22)
- Part B — Frontend implementation and UX
- Part C — Local run, test, fixtures, demo and handoff guide
- Final checklist — acceptance and implementation report

---

# Part A — Backend and shared API specification

**Status:** approved business direction; technical contracts proposed pending repository verification. This document supersedes the previous multi-project-per-workbook specification. Implement actual code, not just a plan. Parts B and C below are shared contracts.

## A1. Non-negotiable instructions for Codex

- Inspect actual AI Service, Core Backend, FE, AGENTS.md and repository conventions before editing. Reuse canonical authorization, repository, subscription, validation, scheduling and calendar approval paths. Keep legacy import and FR-10/FR-11 behavior unchanged outside this feature. Do not discard unrelated local changes.
- **Do not change database schema.** No migrations, DDL, new tables/columns/enums/indexes, schema synchronization, changing constraints, dropping/resetting data, or executing SQL against production. Do not introduce a new database or storage dependency without approval. Normal authorized CRUD through existing contracts is allowed in a development/test environment. If a requirement cannot fit the existing schema or ownership/transaction contract, report the precise blocker, implement independent safe portions, and ask for approval before schema changes. Never silently substitute a different business rule.
- Do not add new Task.Status values for scheduling outcomes. Do not fake fixed slots, historical completions, focus sessions, priorities, or domain-hour scores. Never weaken validation globally to implement import-specific exceptions.
- Preview/resolve must not create projects, tasks, slots, focus sessions, proposals, or mutate existing calendar/quota. No LLM required. Observe existing subscription/feature entitlement policy; no hidden quota bypass. Never commit credentials, log tokens or send workbook content to a model by default.
- Inspect actual tests, run baseline before changes, add automated tests, run regressions and report results/limitations. Do not claim full integration if Core/FE or a test DB is unavailable.

## A2. Verified AI source and integration boundaries

Verified against supplied `AI(1).zip`, paths relative to `AI/src/metanoia_ai/` (not a verification of the deployed database or FE/Core repository):

| Path | Existing behavior / reuse |
|---|---|
| `api/routes/excel_plan.py` | POST `/projects/import/plan/preview` accepts one multipart `file`, 20 MiB; POST `/projects/import/plan` accepts JSON `request_id`, projects/milestones/tasks, returns 201. Keep these endpoints compatible. |
| `domain/excel_plan.py`, `infrastructure/files/excel_plan.py` | Legacy 3-sheet parser, `PlanRows`, `PlanIssue`, `validate`, `effective_deadline`; current past-project validation rejects dates before today. Isolate new rules from legacy. |
| `application/use_cases/import_excel_plan.py` | `ImportExcelPlan.preview/confirm`, domain and timezone lookup, subscription allowance, transaction, deterministic IDs from request ID and payload; sets project start to today, creates tasks without slots. New mode must preserve supplied Start Date and handle overdue import only where canonical creation contract permits. |
| `application/ports/excel_plan_repository.py`, `infrastructure/db/excel_plan_repository.py` | Existing authorized project creation and transaction; reuse, extend task-ID mapping if needed. |
| `application/ports/schedule_repository.py`, `infrastructure/db/schedule_repository.py` | `PlanningData`, work hours, fixed tasks, calendar events, approved slots, productive scores by hour, domain K factors; busy states include Approved/Due/InProgress/Overrun; group slots count as busy. |
| `domain/free_time.py`, `domain/planner.py`, `domain/schedule_duration.py` | Pure availability, planner, duration correction. Reuse via an import-only adapter; preserve existing planner tests. `free_time` excludes cancelled, all-day and Metanoia-generated Google events by current policy. |
| `application/use_cases/propose_schedule.py`, `api/routes/schedule.py` | FR-10 proposal flow may replace pending proposals; do NOT invoke side-effecting proposal creation during preview. |
| `domain/project_breakdown.py` | `task_deadline` uses local 23:59 for date-only task deadlines. Reuse existing semantics. |
| `api/main.py`, `config.py`, `.env.example` (repo root) | FastAPI app, required DB/JWT config, `/health`, `/me`. |

Read `AI/docs/database.md` before touching writes. It documents existing `TaskType` (`Flexible`, `Fixed`) at TASK level, Fixed requires `FixedStart/FixedEnd`; `Task.Status` is ToDo/Scheduled/InProgress/Done/Skipped. No Priority column. `Project` has CHECK Deadline >= StartDate. AI existing import writer creates only Flexible/ToDo tasks and active projects, StartDate=today; historical StartDate/overdue project is new policy, not current behavior. Verify Core rules and authorized create path. Never set start date to today to make an overdue record fit. If no start date is supplied for an overdue project and current default would violate a constraint, require a valid start date or confirmed omission only if existing schema/service permits it.

**Critical FR-11 boundary:** AI docs explicitly allow AI to write ScheduleSlot only as `Proposed`; approval and sync fields belong to Core Backend. `save_proposal` supersedes pending proposals. Do not directly insert Approved slots from AI or supersede unrelated proposals. Inspect actual Core FR-11 writer and integrate through it. A proposed slot is NOT a calendar success. Prefer existing Core transaction/orchestration to create selected entities and approve valid slots atomically. If services cannot share an atomic transaction, do not promise distributed rollback: either implement a verified existing idempotent orchestration with truthful per-step outcomes, or block scheduled confirm and offer explicit tasks-only import. No production schema changes to solve this.

**Fixed semantics:** Excel slot type is scheduling intent. Map to actual task-level Fixed only if existing Core supports the representation. A single Fixed interval can use the existing fixed-task path if valid. Multiple Fixed slots or mixed Fixed/Flexible slots for one task may not fit existing TaskType model. Flag `UNSUPPORTED_SLOT_INTENT` and let user revise/split explicitly through supported task/subtask flows; do not silently convert to Flexible or invent per-slot DB fields. Dropping a fixed slot and importing as Unscheduled may require explicit conversion to a valid Flexible task using existing fields. Preserve original intent in preview; persist only metadata supported by existing storage. Explain if historical original slots cannot be durably stored.

## A3. Approved rules BR01–BR18

| ID | Requirement |
|---|---|
| BR01 | Exactly one Project per workbook. Reject multi-project workbook in v2; legacy endpoint remains unchanged. |
| BR02 | Multiple XLSX files in one batch. |
| BR03 | Project, Tasks, Schedule sheets; Schedule optional or empty. |
| BR04 | A task may have no slot. |
| BR05 | A task may have multiple slots, subject to canonical representation. |
| BR06 | Load all relevant existing user calendar/context before conflict detection. |
| BR07 | Detect system vs imported conflicts. |
| BR08 | Detect conflicts within each workbook. |
| BR09 | Detect conflicts between all workbooks. |
| BR10 | Detect all conflicts on original normalized slots before any rescheduling. |
| BR11 | Never automatically move existing system schedules. |
| BR12 | Never automatically move a Fixed slot. |
| BR13 | Recommend moves for Flexible slots using supported user context. |
| BR14 | Equal priority: optimize global feasibility; use user preference or stable tie-break if equivalent. |
| BR15 | Allow valid tasks to import without a schedule if time is insufficient. |
| BR16 | User reviews and explicitly confirms. |
| BR17 | Revalidate latest calendar and business rules at confirm under concurrency protection. |
| BR18 | Never alter or stop an active Focus Session. |

## A4. Approved temporal rules (BR19–BR22)

Use one server-side timezone-aware `now` per operation (inject clock for tests); get user zone from existing repository, not browser timezone. Convert date-only deadlines via canonical deadline conversion; compare instants, not raw strings or UTC dates. Effective task deadline must respect project/milestone limits. Recompute on each edit/resolve/confirm.

| Rule | Condition | Required behavior |
|---|---|---|
| BR19 | Project OR effective Task deadline < now | Keep in Preview; `OVERDUE_PROJECT`/`OVERDUE_TASK` warning. No automatic proposal for affected tasks. User must explicitly choose import unscheduled preserving deadline (if existing Core permits), edit deadline(s) within hierarchy, or exclude. Project overdue blocks its descendants from scheduling. Do not infer completed status or create history of execution. |
| BR20 | Flexible slot is past, task/project still in date | Automatically propose a future replacement using the same planned work duration and supported scheduling policy; search from max(now, project start, other release constraints) to effective deadline. If no fit, warn and allow unscheduled/partial by explicit choice. |
| BR21 | Fixed slot is past, task/project still in date | Row-level `PAST_FIXED_SLOT` blocking schedule issue; no automatic replacement. User can enter future fixed time, explicitly convert to Flexible, or remove slot and import task unscheduled (or retain other valid slots if explicitly chosen). Revalidate representation and duration. |
| BR22 | Project Start Date is past, project Deadline still future | Valid, no error or warning solely for past start. Preserve start date in persistence. Planning starts at max(now, project start), not old date. |

Boundary defaults (proposed clarification for implementation): `deadline == now` is not overdue by strict rule, but positive-duration future slot cannot finish by it; report insufficient time. A slot with `start < now` is not valid for a newly imported execution interval, including partially elapsed slots; do not claim past minutes as worked. Treat a partially elapsed Flexible slot like BR20 for full planned duration; Fixed like BR21. `start == now` is allowed by temporal check, subject to rounding and final confirmation; if clock advances, stale proposal must be revalidated. `end == deadline` allowed if canonical deadline semantics permit. Apply BR19 before BR20/21. Deadline extension does not automatically turn Fixed into Flexible. User may decline all schedule suggestions. If slot removed, retain other approved imported slots only with explicit review. No historical `Done`, FocusSession, or actual duration synthesized.

## A5. Workbook contract v2 (new template)

One workbook = one new personal project. No automatic merging into existing projects. All codes scoped by `(batch_file_id, task_ref)`; same T01 in two files is distinct. Workbook identity/content hash detects exact duplicate uploads; same title is only a warning. Explicitly exclude duplicates or confirm create-new when appropriate; no name-based merge.

`Project` (key/value columns Field, Value): exactly one set of keys: Project Name (required), Description (optional), Start Date (optional subject to existing Core rule), Deadline (required). Reject repeated keys/second project sections. `Tasks` (header row): Task ID (unique per workbook, required), Milestone (required for current import structure), Task Name, Domain (active canonical name), Duration (h) positive, Deadline (optional, inherits milestone/project per canonical rule), optional Milestone Deadline if supported. Same milestone name groups tasks; inconsistent milestone dates are a validation issue. If omitted derive using existing supported inheritance, e.g. project deadline if required; confirm with Core. Keep task deadline <= milestone deadline <= project deadline; allow overdue values in new preview policy. For date-only project start preserve actual value. `Schedule`: Task ID, Date, Start Time, End Time, Slot Type (`Fixed`/`Flexible`); optional or empty. A task can repeat across rows here only. No separate Project Code required. Unknown/missing Slot Type requires review, no silent default.

Accept explicit Excel date/time cells and ISO `YYYY-MM-DD` / `HH:MM`; document supported Vietnamese date formats and reject ambiguous ones. Convert hour units to exact integer minutes using decimal, reject ambiguous/fractional-minute or nonpositive values. Enforce existing name/duration limits. No overnight slots in MVP unless canonical policy supports; reject invalid interval, missing fields, invalid timezone/DST, formulas in imported fields, archive bombs, excess file/row/cell size. Suggested limits: 10 files, existing 20 MiB/file, 50 MiB total, 5000 rows/64 columns per sheet, aggregate 20000 data rows; configure after checking deploy limits. Existing subscription and MAX_IMPORT_PROJECTS remain authoritative. Invalid file can be excluded while other selected files continue. Store original values and normalized values separately for review.

## A6. Main flow and detection

1. Upload and parse all files; return row-level issues and normalized data, select/exclude projects/tasks/slots; validate scope, references, limits, domain and date hierarchy. Read-only until confirm.
2. Load existing calendar for the full relevant interval (original future slots + proposed scheduling horizon), user timezone, work hours/breaks, existing fixed tasks, approved/due/in-progress/overrun slots, group busy slots, external events per canonical policy and active timers. Deduplicate Google events already represented by METANOIA. Warn on stale/expired calendar sync; do not claim remote availability. If a running timer has uncertain end, use canonical remaining-time protection; if unavailable, defer conflicting schedule or require revalidation after timer ends. Never stop it.
3. Detect system vs Excel, internal same-file, and cross-file conflicts over original intervals. Normalize to timezone-aware instants; half-open interval overlap `a.start < b.end and b.start < a.end`. Adjacent intervals do not overlap (existing buffers may still restrict). Count each unordered pair once, classify origin and attach flags (Fixed, active timer). Excluded/invalid/past slots are separate diagnostics; do not reserve invalid historical slots as future time.
4. Build one global conflict set before moving anything. Existing-existing overlap is diagnostic, not permission to edit system. Reserve valid protected intervals and nonconflicting imported slots; invalid Fixed requires user decision, not auto move. Detect connected conflict components; account for all proposed/retained slots and globally shared availability. Order of upload must not decide priority.
5. Generate proposed changes, retain original schedule, include reason codes, source location, required/allocated/missing minutes. Review all. Re-run validation/resolve after edit; do not silently accept outdated proposals.
6. Confirm only selected valid entities and explicitly accepted slots. Recheck latest context, time, subscription and permissions; stale context -> conflict response and new review. Persist via canonical owner and verify calendar outcome. Return created IDs and separate task import vs schedule results. No effects on existing slots, focus, unrelated proposal state.

## A7. Scheduling adapter and optimization

Hard constraints: no new overlap with any protected/accepted slot; now/project start <= start < end <= effective deadline; canonical working hours, breaks, availability, minimum chunk, buffer and rounding rules; no automatic move of fixed/system slots; no automatic estimate or deadline change; preserve total required minutes and task identity. Partial scheduling only when supported and explicitly confirmed, else unscheduled. Do not create subtasks automatically.

Use `PlanningData` and pure `free_time`, `plan_schedule`, `schedule_duration` functions where possible. Build temporary IDs for imported entities; no DB writes for planner input. Distinguish user estimate, effective K-adjusted work requirement (only when current plan/policy uses it), and planned slot duration. K is duration correction, not a domain-hour score. Do not overwrite estimate with adjusted duration; if adjusted requirement differs from imported slot duration, show mismatch and use canonical policy; preserve accepted imported duration rather than silently resizing. No data for personalized score -> canonical default, no invented scores. Existing planner horizon is configurable (example 7 days); do not claim infeasibility up to deadline if only searched limited horizon. Return `SEARCH_HORIZON_LIMIT` or bounded-search uncertainty separately; extend search within supported limits if necessary. `Slack = available minutes before effective deadline - remaining required minutes` is a heuristic, not proof of multi-task feasibility. Consider contiguous duration, allowed splitting and competing demand.

Default objective: first enforce all hard constraints; maximize fully scheduled tasks before deadlines, honor explicit user priorities if supported, preserve as many valid original slots as possible/minimize displacement, then improve productive-hour score and stable tie-break. Use existing priority logic where compatible; no new priority DB field. Reuse deterministic planner through import adapter; if greedy order cannot resolve all, try bounded alternative orders/placements for conflict group and validate globally. Do not claim globally optimal if using heuristic. Prefer earlier feasible gaps when otherwise equal, stable normalized identities/content ordering (not upload order); if still equivalent user preference or deterministic result. Existing nonconflicting flexible slots stay by default; if moving them is necessary to improve feasibility, show separate explicit opt-in proposal, never silently shift them. Fixed conflicts always require explicit decision. For equal deadlines/identical tasks, evaluate full schedule not pairwise winner; if 12h work and 8h capacity, warn at least 4h missing, don't shrink estimate. If no slots or incomplete slots, user can request auto-fill or leave unscheduled; BR20 is automatic recommendation for stale Flexible slots, not automatic persistence.

## A8. Shared API contract (proposed names; verify gateway/base URL and existing naming)

Use existing Bearer JWT auth and user-scoped access. JSON snake_case matching AI style, stable row IDs and source references. Endpoint names below are agreed implementation targets, not existing routes. Keep FE contract synchronized with actual OpenAPI. No new DB batch table. Prefer existing durable draft mechanism only if already suitable and authorized. Otherwise use bounded, signed, expiring stateless draft tokens with client-held normalized data (integrity, user binding, revision, TTL, server revalidation), not an unbounded in-memory dictionary or reliance on sticky sessions. Tokens must not contain secrets; avoid URLs/logging for draft payloads. If existing durable mechanism exists, batch GET/PATCH/DELETE optional; never fake durable restore. For stateless mode use POST endpoints below with draft body; FE must not expect GET/PATCH/DELETE. Codex must choose supported mode after inspection, document contract before FE implementation.

| Endpoint | Request | Response |
|---|---|---|
| POST `/projects/import/batch/preview` | multipart repeated `files` | draft, revision/token, files, projects/tasks/slots, issues, domains, projects_left, timezone, server_now |
| POST `/projects/import/batch/resolve` | JSON draft identity/token + current selected/edited normalized payload + user choices + expected revision | updated draft/revision/token, conflict summary, proposals, remaining issues, context version, totals |
| POST `/projects/import/batch/confirm` | JSON accepted latest draft + revision/token + selected proposal IDs/manual choices + `allow_unscheduled` + stable UUID `request_id` | 201 on full accepted operation; created IDs/counts, actual approved slots, unscheduled tasks, warnings, result status |

Optional existing durable store: GET `/projects/import/batch/{id}`, PATCH same, POST `/{id}/resolve`, POST `/{id}/confirm`, DELETE same; only expose if supported. Choose ONE consistent contract, update FE guide/OpenAPI. For stateless token use appropriate existing signing/key infrastructure, verify user/expiry/payload digest, never reuse JWT signing key casually. Do not trust FE-calculated minutes, ownership, conflict or accepted slots. Every edit is validated server-side; confirm accepts only reviewed version or generates a new review. Preview may return file errors in 200 if other files valid; 422 for invalid request/none valid. 401/403 auth, 404 unknown owned resource (no existence leaks), 409 stale calendar/revision/limit/idempotency mismatch, 413/422 size based on existing conventions, 503 dependency unavailable. Do not expose stack traces.

Logical DTOs (not schema):
```
SourceRef {file_id, filename, sheet, row_number, column?}
Issue {code, severity: warning|error, blocking_scope: data|schedule|none, source, entity_ref, message, allowed_actions[]}
Task {task_ref, project_ref, milestone_ref, name, domain, estimated_minutes, deadline, selected, source, overdue, schedule_status}
Slot {slot_ref, task_ref, start, end, slot_type, source, selected}
Conflict {id, type, left_ref, right_ref, overlap_start, overlap_end, flags[]}
Change {id, task_ref, original_slot?, proposed_slots[], action: KEEP|MOVE|ADD|REMOVE|UNSCHEDULED|MANUAL_REQUIRED, reason_codes[], required_minutes, allocated_minutes, missing_minutes}
Draft {batch_id, revision, token?, expires_at, timezone, server_now, files[], projects[], milestones[], tasks[], slots[], issues[], conflicts[], changes[], context_version?, summary}
```
Issue codes: OVERDUE_PROJECT, OVERDUE_TASK, PAST_FLEXIBLE_SLOT, PAST_FIXED_SLOT, INVALID_INTERVAL, OUTSIDE_WORK_HOURS, BREAK_TIME_CONFLICT, DEADLINE_VIOLATION, DURATION_MISMATCH, SYSTEM_CONFLICT, INTERNAL_FILE_CONFLICT, CROSS_FILE_CONFLICT, FIXED_SLOT_CONFLICT, ACTIVE_SESSION_CONFLICT, INSUFFICIENT_TIME, SEARCH_HORIZON_LIMIT, UNSUPPORTED_SLOT_INTENT, STALE_CONTEXT, PROJECT_LIMIT, DUPLICATE_FILE, DUPLICATE_TASK_REF. No automatic scheduling of overdue tasks. Status labels `Unscheduled`, `PartiallyScheduled`, `ConflictPending`, `AtRisk` are derived DTO/UI labels, not DB enum changes.

## A9. Confirmation, idempotency and concurrency

Use canonical transaction and locking strategy shared with ALL calendar writers (including manual scheduling, group slots and focus where relevant); locking only import requests does not prevent concurrent calendar writes. Check latest busy intervals while holding the canonical concurrency guard until commit. Verify actual DB constraints/transaction isolation; do not add indexes/locks via migration. If no shared guarantee exists, report blocker rather than claim race safety. Revalidate latest timezone, clock, project limit, domains, work hours, calendar, ownership, row rules and accepted slots. On stale context return 409 and preserve draft; don't auto-save new proposed times. Reuse existing idempotency infrastructure if available. Same user + request ID + exact accepted payload returns same result even after timeout, changed payload with reused ID must reject (existing legacy content-derived IDs alone don't guarantee this). If durable lookup/atomic replay cannot be implemented with existing facilities, explicitly report and do not promise safe retries. No invented new persistence. Keep file data out of logs; never share another user's schedule. Roll back all writes within single atomic transaction on failure. For non-atomic cross-service outcomes use only verified existing orchestrator and return true per-stage status; no hidden partial failure. Explicit tasks-only confirmation is distinct from accidental partial failure.

## A10. Unhappy cases and acceptance

See Part C for exact manual scenarios and tests. Required: invalid file and selection, multiple projects in one workbook, no Schedule, duplicate references, unsupported fixed mapping, invalid dates, overdue project/task decisions, stale Flexible and Fixed, past Start Date, three origins of conflict, adjacent intervals, same deadline and duration, all criteria equal, fixed-fixed and fixed-system, insufficient capacity, fragmented time, low/no productive score, active session, group/external busy slots, stale context, two concurrent confirms, retry, rollback, subscription changes. Preserve all unselected and existing data. Confirm only explicit accepted proposal. No new schema or regressions.

## A11. Implementation sequence and report

1. Inspect actual repos, baseline tests, schema/ownership and FR-11, report blockers. Choose draft contract and write shared OpenAPI/DTO fixtures before FE work.
2. Add v2 template/parser/normalization and date tests; leave legacy unchanged.
3. Build read-only global conflict detection and preview adapter; add deterministic scheduling tests, no LLM.
4. Implement review edits, source diagnostics, authorization, bounds and stale revisions.
5. Integrate canonical Core persistence/approval only after verifying representation, locking/idempotency; otherwise return explicit blocked capability and safe tasks-only path if supported.
6. FE integration per guide, automated and manual tests. Report changed files, real endpoints, verified database mapping (no schema changes), actual test commands/results, unresolved blockers, and migration diff (must be empty). Do not run production writes. Do not mark unsupported requirements done.

---

# Part B — Frontend implementation and UX

Read Part A first. It is the source of truth for BR01–BR22, scheduling rules and schema restrictions. This file specifies UI and integration, not a claim about current FE files. The supplied archive contains AI Service only; discover actual frontend stack, routes, package manager, API clients, component library, auth, localization, form validation and test infrastructure. Reuse them. Do not invent paths, use mock data in production or introduce a new UI framework. Do not edit database/migrations. Preserve existing import UI/API compatibility (new entry or explicit template version). Implement working code after the backend contract is available.

## B1. API integration

Inspect AI/Core gateway, existing bearer-token interceptor and OpenAPI. Use existing base URL config; do not hardcode localhost, credentials or duplicate auth. Keep one shared typed adapter. API names below are proposed targets coordinated with backend, not verified existing endpoints. Final OpenAPI overrides proposed naming, not business rules. Do not call an endpoint before backend implements it.

| UI action | API | Request |
|---|---|---|
| Upload/parse | POST `/projects/import/batch/preview` | multipart repeated `files` (FormData.append('files', file), do not set boundary manually) |
| Resolve after selected edits | POST `/projects/import/batch/resolve` | current draft + token/revision + edited normalized payload, selections, decisions, optional fill preference |
| Final import | POST `/projects/import/batch/confirm` | accepted draft/revision/token, selected proposal IDs, manual choices, allow_unscheduled, stable UUID request_id |
| Reload/edit/cancel | Optional GET/PATCH/DELETE `/projects/import/batch/{id}` | only if Backend has supported durable batch store; if stateless, keep draft in memory and use resolve, cancel locally |
| Refresh result | existing projects, milestones/tasks, calendar reads | use actual repository endpoints/cache keys; don't invent approval route |

For durable batch mode, resolve/confirm may be under `/{id}/resolve` and `/{id}/confirm`; choose the exact backend contract once. For stateless mode do not promise resume after refresh, and do not store raw workbook, draft token or personal data in localStorage without existing security policy. On exit show unsaved changes warning. Do not use legacy `/projects/import/plan` as a substitute for slot approval; existing legacy API creates project/milestone/task only. Core FR-11 must approve calendar slots via actual owner path. Proposed slots are not approved; show pending/failure explicitly, don't count as Calendar success.

Suggested adapter operations: `preview(files)`, `resolve(draft, edits, choices)`, `confirm(acceptedDraft, requestId)`, optional `getBatch`, `cancelBatch` only if implemented. Include timeout/error/cancellation patterns already used by project. Abort stale network requests where possible; apply response only if latest local request version. Invalidate reviewed schedule after changes to selections, deadlines, slots, type, work preference or user priority. Disable duplicate submissions. Retry same uncertain confirm with same ID and same payload only if backend guarantees safe replay; otherwise check result via supported endpoint before retry. New accepted payload requires new request ID. No optimistic calendar writes.

## B2. Navigation and UI structure

Reuse existing Projects page (Freelancer) and import modal/page convention. Add action “Import Projects from Excel” / “Import dự án từ Excel”. Keep legacy option if required. Wizard with 5 steps and Back/Cancel, stable draft state, loading and empty/error states. Use existing visual components, typography, locale and responsive design. Keep server timezone visible; use full dates with year, consistent 24-hour local time. Keyboard navigation, accessible labels, non-color-only status text, focus on first blocking issue, accessible tables, responsive calendar/list view.

### Step 1 — Upload Files

- Download template v2 (static workbook or existing download endpoint, generated by backend or shipped via existing FE assets). Explain `1 file = 1 Project`, `Project`, `Tasks`, optional `Schedule`, Task ID linkage, valid Domain and date/slot format. Show template version and limits from agreed backend config. Legacy multi-project workbook is not a v2 file.
- Drag/drop or select multiple `.xlsx`, removable file list, names, sizes, duplicate hint, count. Reject unsupported format early, backend still authoritative. File-specific errors allow exclusion and continuing valid files. Show progress/loading, no claim of upload if not complete. No files -> disable Continue. Don't restrict to one file by input accident.
- On successful preview move to Step 2; on no valid file remain here. Display timezone/now returned from server, project allowance.

Wireframe:
```
Import Projects                         Step 1 of 5
[Download Excel template v2]            1 file = 1 project
[ Drag/drop XLSX files or Browse ]
METANOIA.xlsx        Ready          [Remove]
CareerMate.xlsx      Ready          [Remove]
Old-plan.xlsx        Invalid format [Remove]
[Cancel]                            [Validate and continue]
```

### Step 2 — Data Preview

- Project accordion/tree with selection; Milestone groups, Tasks rows, separate nested Schedule rows. Show file/sheet/row links as text or scroll-to-row actions, not only generic error toast. Project counts and subscription remaining; select/exclude individual project/task/slot. Excluding project excludes descendants; exclude task excludes slots. Show excluded records, never hide silently.
- Editable name, dates, domain from server active domains, estimate, slot date/start/end/type; support confirmed actions. Show original vs edited values. Do not expose unsupported fields such as new DB Priority. Distinguish data-blocking errors from schedule-blocking errors and warnings. File-level invalid can be removed, invalid task data must be fixed or excluded.
- Dates and duration validation client-side for feedback but server decides. Display inherited deadline and effective deadline with source. Keep original past Start Date unchanged. Show unknown domain/Task ID, duplicated rows, insufficient slot duration, unsupported fixed representation. Do not silently convert task type or delete rows. Provide file filter/search/pagination for large batches.

#### Temporal UX (BR19–22)

| Condition | UI status / options |
|---|---|
| Project/Task overdue | Warning `Overdue` (show deadline and server now). Buttons: `Import without schedule`, `Extend deadline`, `Exclude`. If project overdue, show affected task count; update child decisions consistently. Never auto propose. If Core doesn't permit retaining overdue record, show backend blocker with edit/exclude options, do not fabricate success. |
| Past Flexible, deadline valid | `Past flexible slot — new time will be proposed`; automatically include in resolve. Show original time, future proposal, and reason; user can accept, edit or leave unscheduled. |
| Past Fixed, deadline valid | Row error `Past fixed slot — action required`; `Choose new fixed time`, `Convert to Flexible`, `Remove slot`. Explicit conversion confirmation; if task-level mapping unsupported show error. No automatic move. |
| Past Project Start Date, future deadline | Valid, no warning just for past start. Show scheduling begins no earlier than server now. |
| Deadline == now | Not overdue solely by comparison; show no positive-duration time remains if relevant. |
| Slot start before now but end after now | Same past-slot handling; never present elapsed minutes as completed work. |

Example:
```
Project: Old Website   Deadline: 2026-12-01    [Overdue]
  [Import without schedule] [Extend deadline] [Exclude project]
Project: METANOIA      Deadline: 2026-12-25    Valid
  T01 Login API        Flexible, 2026-12-01 08:00–10:00
      Past slot → future recommendation
  T02 Client meeting   Fixed, 2026-12-01 09:00–10:00
      [New fixed time] [Convert to Flexible] [Remove slot]
```

Changing a deadline revalidates hierarchy and eligibility. Extending task only cannot bypass overdue project/milestone. If task has multiple slots and user removes one, show remaining allocation and allow explicit keep or remove; no hidden work duration changes. Do not mark overdue as Done or create completed history. New fixed task may require canonical task-level representation; show `UNSUPPORTED_SLOT_INTENT` action to correct or exclude, not a fabricated calendar block.

### Step 3 — Conflict Detection

Call Resolve after data edits/selections are valid. Backend must load latest user context then detect all original conflicts before rescheduling. UI doesn't need three serial API requests; render backend's three categories. Display original slots in a single global calendar with existing system events marked locked; group busy slots and active Focus Session also protected. Show Work Hours, breaks and timezone. Existing calendar may be stale: warn based on backend response; don't assert Google sync if not confirmed.

Tabs or filters: `System vs Excel`, `Within file`, `Between files`, `Other issues`. Each conflict card shows source pair, task/project names, original date/time, overlap range, fixed/flexible, active timer flag, issue and allowed actions. Count unordered conflict pairs separately from affected slots/tasks (one task may appear many times). Never move existing slots from wizard. Same slot appearing in multiple conflicts must stay one entity. On fixed-fixed or fixed-system require explicit user resolution; UI can keep existing/fixed, edit imported fixed, convert imported slot, or remove imported slot. Do not silently change other events. Display enough data but respect privacy/minimal external event labels.

### Step 4 — Schedule Review & Confirmation

- Calendar before/after toggle or side-by-side, plus accessible table (Task, original interval, proposed interval(s), action, reason, required/allocated/missing minutes). Project-color legend plus labels: Keep, Move, Add, Unscheduled, Manual required. Show proposed vs approved clearly. Existing events remain locked. Explain deadline, slack, availability, productive-hour reasons only from backend; no invented domain compatibility percentages.
- Default strategy preserves valid original imported slots and moves conflicting/stale flexible slots only. If backend offers explicit optimization across other flexible imported slots, label it separately, require opt-in. User can request fill for tasks with no slot, or leave unscheduled. Fixed slots are never auto moved.
- Equal deadline/priority: display alternatives or stable recommended order, allow user select preference (if supported), no claim that first-uploaded project is higher priority. For insufficient time show missing minutes, deadline, next actions; allow unscheduled/partial only if supported and explicit. Display search horizon limitation differently from proven impossibility. No automatic changes to estimated duration, deadline or work hours.
- Allow edit/reject selected changes, rerun Resolve and review latest revision. If user enters conflicting slot, show server validation. User must explicitly approve final proposal and any unscheduled outcomes. Data-blocking errors prevent confirm. Schedule errors can be resolved by explicitly excluding invalid slot or choosing valid unscheduled outcome; never save overlapping/invalid slot. `Import without schedule` should be explicit, not silent fallback.
- Confirm button summary: selected projects/tasks, approved-to-be-created slots, unscheduled/partial count, unresolved count; checkbox or explicit button for `allow_unscheduled` when relevant. Disable while loading or stale. On 409 stale calendar/revision/limit, keep edits and return to Review with new proposal and require reconfirm. Never automatically confirm updated times.

### Step 5 — Import Result

Display actual backend counts, created IDs and links via existing project routes, verified approved slot count, pending/failed schedule if any, tasks unscheduled and reasons. Distinguish project import success from scheduling success. For verified atomic failure show no creation; for explicitly supported non-atomic outcome show each stage honestly and recovery action; never fabricate rollback. Buttons `View Projects`, `View Calendar`, `Review Unscheduled Tasks` (existing navigation). Refresh/invalidate actual query caches after success, do not start Focus Session. Keep request result until user leaves; no duplicate confirm.

## B3. FE error and state handling

| Response | UI behavior |
|---|---|
| 401/403 | existing authentication/entitlement UX, preserve draft only per existing safe policy |
| 404/expired token | explain draft expired/not available, reupload/restart |
| 409 stale context | refresh/re-resolve, require review, don't auto confirm |
| 409 project_limit | show wanted/remaining, allow deselect |
| 409 idempotency mismatch | do not retry changed payload with previous ID |
| 413/422 | file/row errors or validation summary, focus first issue |
| 503/timeout | retry resolve safely; confirm uncertain -> check result or exact retry only if supported |

Use server `severity`, `blocking_scope`, `allowed_actions`, `reason_codes` and source refs. Do not infer business success from HTTP 200 alone. Render unknown codes safely with generic error and server message; escape untrusted file names and values. Do not display raw SQL/stack traces. Store no JWT or draft token in new logging/storage mechanisms. Avoid exposing raw file data to third-party analytics.

## B4. Frontend implementation and acceptance

- Discover actual component/file names and package scripts; list files changed in final report. Extend shared API types and API adapter; add wizard using existing modal/page patterns. Coordinate exact stateless/durable API choice with Backend. Do not implement new endpoints in FE or fake Core approval.
- Add tests using existing FE framework: multi-file selection, remove invalid file, one-project validation, optional Schedule, multi-slot task, four temporal cases, three conflict categories, fixed resolution buttons, equal-priority selection, explicit unscheduled confirmation, latest revision protection, stale 409 recovery, double click, error/result display and cache refresh. Test date/timezone display, no hidden mutation, responsive/keyboard flow.
- Run actual repository scripts (`package.json` scripts if JS/TS); report commands and outputs. No new dependency unless justified and approved where needed. See Part C for E2E test fixtures/scenarios and local startup. Do not claim frontend tests pass unless executed. No source database changes.

---

# Part C — Local setup, testing and demo guide

This is a runnable guide for the **existing AI service** plus a test plan for the **new feature after Codex implements it**. No implementation has been performed by these documents. AI archive verified; Core Backend and FE startup scripts were not supplied. Use a dedicated development database and test user. Never test import against production. Do not run demo SQL seed/cleanup or migrations without inspecting and explicit approval. Do not expose credentials or tokens in screenshots/logs.

## C1. Before coding: Windows PowerShell, AI Service

From actual repo, in directory containing `pyproject.toml` and `uv.lock` (AI root):

```powershell
python --version
uv --version
uv sync --frozen
uv run --frozen ruff check .
uv run --frozen pytest -q -p no:cacheprovider
```

Python >=3.12 per pyproject; CI uses 3.12. Install uv using your team's trusted installation method if missing. `uv sync --frozen` installs pinned dependencies; do not update lockfile just to run tests. Baseline CI command (verified `.github/workflows/tests.yml`, unit tests use fakes, no DB/.env):

```powershell
uv run --frozen pytest -q -p no:cacheprovider --cov=metanoia_ai --cov-report=term --cov-report=xml --cov-fail-under=80 --junitxml=test-results.xml
```

Run focused existing tests:

```powershell
uv run --frozen pytest -q tests/unit/api/test_excel_plan_api.py tests/unit/application/test_import_excel_plan.py tests/unit/infrastructure/files/test_excel_plan.py tests/unit/domain/test_free_time.py tests/unit/domain/test_planner.py tests/unit/domain/test_planner_spread.py tests/unit/domain/test_schedule_duration.py tests/unit/application/test_propose_schedule.py tests/unit/infrastructure/test_schedule_repository.py
```

Record baseline failures rather than masking them. Codex must add v2 tests with actual filenames then run them and full suite. Avoid changing old assertions to accept regressions. CI coverage threshold 80%.

## C2. Start local services

### AI Service (verified module/commands)

```powershell
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
# Edit .env locally with development configuration; never commit it.
uv run --frozen uvicorn metanoia_ai.api.main:app --host 127.0.0.1 --port 8000 --reload
```

Required config verified in `config.py`/`.env.example`: DATABASE_URL (dev Supabase/Postgres, correctly URL encoded), JWT_SECRET, JWT_ISSUER, JWT_AUDIENCE matching Core Backend. Example issuer `METANOIA`, audience `METANOIA.Client`. Configure BACKEND_BASE_URL if canonical integration requires it. GEMINI_API_KEY/LLM_MODEL not needed for deterministic import if implemented without LLM; optional AI features use existing settings. Confirm development environment and DB before startup: lifespan starts background memory scan. Default scheduling window is 7 days, min chunk 30 min, round step 5 min, lunch 12–13 per example; test actual settings, not assumptions. Port 8000 is a local choice, change if occupied.

In another PowerShell terminal:

```powershell
Invoke-RestMethod http://127.0.0.1:8000/health
# expected: status = ok
Start-Process http://127.0.0.1:8000/docs
```

Get a real test user's JWT through existing Core login, then verify:

```powershell
$token = Read-Host 'Development access token'
$headers = @{ Authorization = "Bearer $token" }
Invoke-RestMethod http://127.0.0.1:8000/me -Headers $headers
```

`/health` only proves service responds; `/me` proves auth, not full DB/import connectivity. Do not log token, use short-lived dev credential. Swagger Authorize with bearer token (scheme may request token without prefix). Core should be up before end-to-end approval; use its documented launch configuration.

### Core Backend and Frontend (must inspect actual repo)

Core: locate README/AGENTS.md, solution/project files, launch settings, Docker/compose, actual DB and auth configuration. If .NET and matching project exists, typical `dotnet restore`, `dotnet run --project <actual-project.csproj>` and `dotnet test <actual-solution.sln>`; placeholders not executable until replaced. Verify no auto-migration/startup schema reset on test DB. Use canonical FR-11 approval endpoints and existing gateway. Codex must provide exact commands/ports from actual files after implementation.

Frontend: inspect `package.json`, lockfile, README and scripts. If npm + package-lock, typical `npm ci` then `npm run dev` (only if dev script exists); pnpm/yarn use project's pinned manager and frozen lockfile. Run `npm run` to inspect scripts; use actual lint/test/build commands. Configure existing FE API base URLs/proxy for Core + AI, not hardcoded. If browser blocks cross-origin requests, use existing proxy/CORS configuration; do not disable security broadly. Login as same test user. Start services in separate terminals; stop with Ctrl+C. No exact FE/Core commands verified in supplied AI archive.

## C3. API smoke tests after implementation

Open `/docs`, inspect actual OpenAPI generated by Codex; legacy routes exist now, new batch routes do not yet exist in supplied archive. Follow the chosen stateless/durable contract in backend report. Example multipart for proposed stateless route, from folder containing fixtures:

```powershell
curl.exe -X POST "http://127.0.0.1:8000/projects/import/batch/preview" -H "Authorization: Bearer $token" -F "files=@Project_A.xlsx" -F "files=@Project_B.xlsx" -F "files=@Project_C.xlsx"
```

Use actual returned draft/token/revision and payload to call Resolve, not invented IDs. In Swagger inspect schema and send selected valid data and user decisions; use actual response to fill Confirm accepted revision, choices, `allow_unscheduled`, and UUID `request_id` (PowerShell `[guid]::NewGuid().ToString()`). For durable mode use returned batch ID and actual route. Keep request/response fixtures from backend tests without secrets. Do not send fabricated proposal or confirm against production. Check `/docs` route existence before executing. On uncertain confirm, consult existing result/replay guarantee before retrying.

## C4. Build Excel fixtures with source template

Use Excel manually (or Codex can implement a fixture generator with openpyxl from existing dependencies; not required for live execution). Save three workbooks `Project_A.xlsx`, `Project_B.xlsx`, `Project_C.xlsx`, each containing exactly one Project. Dates below are example offsets relative to server now, NOT fixed historical December dates: choose two upcoming working days D and D+1 in test user's timezone; choose P a past day at least 2 days earlier; deadline D+1 unless stated. Set the test user Work Hours 08:00–17:00, lunch 12–13, weekdays via supported settings. Use actual active domains from preview (replace example Coding/Design/Writing if invalid). Use actual Excel date/time cells or ISO text with full year. For deterministic unit tests freeze now to D minus one day or 08:00 on D; set UTC/local timezone explicitly. Do not change OS clock.

Project sheet (each file): `Field | Value`, rows Project Name = A/B/C distinct test names, Description = test, Start Date = P, Deadline = D+1. Tasks sheet: `Task ID | Milestone | Task Name | Domain | Duration (h) | Deadline`. Schedule sheet: `Task ID | Date | Start Time | End Time | Slot Type`. Data:

| File | Task ID | Milestone | Task Name | Domain | Hours | Deadline | Schedule date | Start–End | Type |
|---|---|---|---|---|---:|---|---|---|---|
| A | T01 | Backend | Coding API | Coding | 2 | D | D | 08–10 | Flexible |
| A | T02 | Backend | Testing API | Coding | 2 | D+1 | D | 09–11 | Flexible |
| B | T01 | Design | Design UI | Design | 2 | D | D | 10–12 | Flexible |
| C | T01 | Report | Write Report | Writing | 2 | D | D | 10–12 | Flexible |

Create existing Calendar meeting on D 08–10 through canonical UI/API, not manual SQL. Ensure remaining slots available. T01 repeats between workbooks on purpose. Expected original conflict pairs: System=2 (meeting vs A/T01 and A/T02), Internal=1 (A/T01 vs A/T02), Cross=3 (A/T02 vs B/T01 and C/T01, B/T01 vs C/T01), total 6. No conflict between adjacent 08–10 and 10–12. One feasible proposal: keep meeting, one B/C task 10–12, Coding API 13–15, remaining B/C 15–17, Testing API D+1 08–10. Actual planner may produce another feasible result, including earlier day if within allowed interval and available; for exact fixture freeze start to D 08:00 or set project start D, and use mocked availability. Accept different valid proposals; don't assert arbitrary winner. Validate 4 imported tasks, 8 planned work hours under test policy with K disabled/1; if production K differs assert documented adjusted duration separately. No existing schedule changed, no Focus Session created.

For date-only deadline existing helper is 23:59 local; don't assume 17:00 deadline unless actual contract supports timestamp. Work Hours constrain final hour in fixture.

## C5. Manual E2E cases (new feature)

Test each independently using fresh test project names/IDs and isolated fixture calendars. Use supported cleanup for test-created entities only, never delete existing real work. Confirm preview causes no DB writes (including proposal supersession or quota charge). Re-read via UI/API after confirmation, not just toast. Expected behavior below is requirement, not measured result.

| ID | Setup/action | Expected |
|---|---|---|
| E01 | Upload A/B/C together | 3 projects, 4 tasks, 6 conflict pairs; global proposal as above, no upload-order priority |
| E02 | Upload one file with 2 projects | Reject v2 file, allow exclude, legacy unchanged |
| E03 | One valid and one corrupt/xls file | Error per file; continue valid file only after exclusion |
| E04 | No Schedule sheet/empty | Valid task data, optional fill or unscheduled |
| E05 | Same task has two distinct 1h slots | One task, two slots, 2h total; no duplicated estimate |
| E06 | Duplicate Task ID within Tasks; unknown Schedule ID | Row errors, no confirm until fix/exclude |
| E07 | Duplicate file and same title different file | Exact duplicate warning; no automatic merge |
| E08 | Invalid domain, duration 0/negative, malformed date | Correct row errors; fix or exclude |
| E09 | Project or Task Deadline P | OVERDUE warning; keep in preview, no schedule; explicitly import unscheduled if allowed; preserve dates |
| E10 | Extend overdue deadline to future | Recompute hierarchy, eligible for resolution; no auto fixed move |
| E11 | Exclude overdue project/task | Descendant selections updated; no imported excluded rows |
| E12 | Flexible slot P, deadline D+1 | Auto recommend future slot >= now before effective deadline; preserve planned duration |
| E13 | Fixed slot P, deadline D+1 | No auto proposal; row action required; set new fixed time |
| E14 | Repeat E13, convert to Flexible | Explicit conversion, now future proposal; map through supported task type |
| E15 | Repeat E13, remove slot | Import valid task unscheduled after explicit choice |
| E16 | Start Date P, deadline D+1 | No error for start, preserve P, no schedule in past |
| E17 | Deadline == now; slot start == now; partially elapsed slot | Strict overdue boundary; no positive slot by equal deadline; revalidate clock; partially elapsed as past |
| E18 | End <= start; missing time; outside work hours; lunch | Invalid/blocked slot, flexible alternatives only if feasible |
| E19 | Slot ends after effective deadline | No invalid persisted slot |
| E20 | Adjacent 08–10 and 10–12 | No interval overlap, separate buffer rule if configured |
| E21 | One Fixed and two Flexible at same time | Keep valid Fixed; move flexibles |
| E22 | Two Fixed or Fixed vs system calendar | Manual resolution, no auto move |
| E23 | Mixed Fixed/Flexible or multiple Fixed for one task | Canonical representation or explicit unsupported issue, no silent conversion |
| E24 | Three tasks same deadline/duration, different domains | Feasible global allocation, use actual productive scores/K only |
| E25 | All criteria equal, vary upload order | Same feasibility and stable tie policy, optional user preference |
| E26 | 12h work vs 8h capacity | At least 4h missing under K=1; explicit unscheduled choice, no estimate shrink |
| E27 | 3 x 1h gaps, task requires 3h continuous | Split only when policy allows; otherwise unscheduled |
| E28 | Only low-score or no personalized hours | Feasible lower-score/default schedule, no fabricated score |
| E29 | No fit within configured 7-day window, later deadline | SEARCH_HORIZON_LIMIT/uncertainty unless extended; not false infeasibility |
| E30 | Active Focus Session, group slot, external busy event | Protected by canonical rules; timer remains running; no changes to existing schedule |
| E31 | Calendar changed after review (other tab adds event) | Confirm rejects stale proposal/409, new review, no hidden auto confirmation |
| E32 | Subscription limit reached or changes before confirm | Block over-limit; deselect projects, validate again |
| E33 | Same confirm submitted twice, same payload | One result only if canonical idempotency supported; otherwise explicitly blocked unsafe retry |
| E34 | Same request ID with changed payload | Reject mismatch, no duplicate writes |
| E35 | Simultaneous accepted imports competing for slot | Canonical guard permits at most one overlapping approval; other must re-review; if guard unavailable report blocker |
| E36 | Inject repository failure after project insert | Atomic rollback in same transaction, no orphan; verify actual cross-service policy |
| E37 | AI/planner dependency failure | Clear error or explicit tasks-only option; no silent partial import |
| E38 | User edits accepted slot or deselects task | Invalidate revision, resolve again, no stale proposal |
| E39 | User B attempts user A draft/token | Denied; no data leak |
| E40 | Legacy single-file import and FR-10/FR-11 flows | Existing behavior/tests unchanged, no unrelated proposal supersession |

## C6. Automated tests Codex must add

Backend: use existing fakes and pytest style, inject now, deterministic UUIDs, timezone-aware comparisons. Parser tests with in-memory XLSX: schema, bounds, formulas, duplicates, date cells, optional Schedule, bad references. Domain tests: BR19–22 precedence, overdue project descendants, equality/partial elapsed, day-only timezone cutoff, overlap categories, dedup pairs, chained conflicts, preserve fixed and existing, horizon, capacity, tie/order independence, K policy, no invented data. Use-case tests: preview/resolve read-only (assert no writes), selected/excluded mapping, explicit choices, plan limit, stale context, revisions, ownership, idempotency, rollback, unsupported representation. API tests: multipart list, validation/status/errors, auth, contract snapshot. Core integration tests with existing dev/test infrastructure: canonical FR-11 write/approval, existing calendar and timers untouched, transaction and concurrent writers, verify actual constraints. Do not claim concurrency proven by mock-only tests. FE tests as specified in FE guide, use existing runner and mock server, real E2E if framework exists.

Suggested new test modules names only: `test_batch_excel_parser.py`, `test_import_temporal_rules.py`, `test_import_conflict_detection.py`, `test_import_schedule_resolution.py`, `test_import_batch_api.py`, `test_import_batch_confirm.py`. Place under actual repository test convention. Codex must report created paths and exact commands. Run full AI suite again with coverage as above, Core and FE existing tests/build, inspect `git status --short`, `git diff --stat`, `git diff --check`, and review migration/schema diff (must be empty). If repo uses multiple git roots check each. Do not run git reset/clean or commit without instruction.

## C7. Demo order and expected narrative (Vietnamese)

1. Vào Projects -> Import Projects, tải template, chọn A/B/C. Giải thích mỗi file một Project.
2. Preview dữ liệu và ngày: chỉ ra Start Date trong quá khứ vẫn hợp lệ; demo riêng overdue task, past Flexible và past Fixed (E09–E16).
3. Hiện calendar hiện có và 3 nhóm xung đột (2+1+3). Không dời lịch trong giai đoạn phát hiện.
4. Hiện before/after, lý do dời, Deadline và thời lượng. Demo ba task cùng Deadline; nếu thiếu thời gian, cho phép import chưa xếp lịch.
5. Confirm sau khi review, mở Projects và Calendar để chứng minh actual approved slots. Chỉ trình bày phần thực sự triển khai và kiểm thử; nếu Core approval chưa hỗ trợ, nói rõ chưa có slot approved.
6. Demo stale calendar bằng hai tab, thử confirm lại sau khi có lịch mới; hệ thống phải yêu cầu review. Không làm ảnh hưởng Focus Session.

## C8. Handoff checklist

Codex report must include repository inspection, chosen API contract and actual OpenAPI paths, mapping to existing tables/status and no schema diff, verified Core approval/idempotency/concurrency path (or blockers), FE changed files/screens, exact startup commands/ports and environment variable names without values, fixture locations, baseline vs new test counts/pass/fail, manual test observations, limitations. Never report proposed results as actual execution. These documents do not constitute a completed feature or test run.

---

# Final checklist — Definition of done

- [ ] Start from actual legacy source; no dependency on an implemented V1.
- [ ] All BR01–BR22 implemented or precise unsupported cases documented, with no silent rule changes.
- [ ] New three-sheet template and multi-file fixtures available; legacy template remains supported by legacy API.
- [ ] Preview and resolve are read-only; no overlapping or unapproved slot presented as confirmed calendar data.
- [ ] Actual backend contract documented and frontend integrated using real API clients; no production mock responses.
- [ ] Existing schema, migrations, enums and constraints unchanged; no production writes.
- [ ] Existing Focus Session, FR-10 and FR-11 behavior preserved.
- [ ] Automated tests and manual scenarios executed wherever environment permits; actual results and blockers recorded.
- [ ] Provide exact local startup and test commands for each service, API base URLs, test fixture paths, and required configuration names (never secrets).

**Final Codex report:** List inspected repositories, files created/modified, API contracts, existing entity mapping, database/schema diff verification, baseline and new test results, concurrency/approval verification, frontend screens, run instructions and limitations. Explicitly distinguish implemented, tested, and blocked requirements.
