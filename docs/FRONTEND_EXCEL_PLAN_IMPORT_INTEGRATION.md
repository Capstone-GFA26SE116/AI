# METANOIA — Frontend Excel Plan Import Integration

Implementation handover, verified against the AI Service workspace on **2026-12-12**.
This is a documentation deliverable, not a claim that the Frontend integration or production database verification has been completed.

## 1. Integration boundary and mandatory instructions

**Upgrade the existing Excel Import feature. Do not create a separate Smart Import page, navigation item, API client, or duplicate wizard.** Inspect the actual Frontend repository before editing it. Reuse its existing import components, modal/page conventions, styling, authentication interceptor, configured AI base URL, routing, state management, Project/Calendar read clients, cache invalidation and test runner. Do not redesign unrelated screens or introduce a UI/state library for this feature.

The Frontend import adapter must call **only** these operations:

| Operation | Method and AI-relative URL | Body | Successful response |
|---|---|---|---|
| Upload/parse | `POST /projects/import/plan/preview` | Multipart file upload | 200, legacy `ExcelPreview` or signed `BatchReview` |
| Validate edits and propose scheduling | `POST /projects/import/plan/resolve` | JSON `ResolveRequest` | 200, complete replacement `BatchReview` |
| Persist the accepted import | `POST /projects/import/plan` | JSON, legacy or Smart payload | 201, `SavedExcelPlan` or `BatchResult` |

Other import route families are outside this Frontend integration. Their existence in the AI Service does not authorize using them in this adapter. There are no import GET/PATCH/DELETE/resume/result-lookup operations in the selected contract.

The current workspace is the **AI repository**. No Frontend component names, local paths, read API URLs, query cache keys or package scripts were verified here. The Frontend Codex agent must discover those in its own repository, document the actual choices in its implementation report, and preserve existing conventions.

### 1.1 Verified sources and precedence

Paths in this table are relative to the AI repository, not Frontend file names.

| Concern | Source inspected |
|---|---|
| Public routes, upload dispatch, legacy/Smart union | `src/metanoia_ai/api/routes/excel_plan.py` |
| Shared request types, runtime error mapping, body limits | `src/metanoia_ai/api/routes/import_batch.py` (internal reuse only) |
| File picker schema and optional empty-part handling | `src/metanoia_ai/api/uploads.py` |
| Wiring, signing-key requirements, scheduling configuration | `src/metanoia_ai/api/deps.py`, `src/metanoia_ai/config.py`, `.env.example` |
| Bearer auth and active-account validation | `src/metanoia_ai/api/auth.py` |
| Legacy DTOs, parser, validation and persistence flow | `domain/excel_plan.py`, `infrastructure/files/excel_plan.py`, `application/use_cases/import_excel_plan.py` under `src/metanoia_ai/` |
| Smart DTOs, dates, references and hierarchy | `src/metanoia_ai/domain/import_batch.py` |
| Edits, preview, resolve, confirmation and results | `src/metanoia_ai/application/use_cases/import_batch.py` |
| Conflict detection and approval validation | `src/metanoia_ai/domain/import_schedule.py` |
| Existing availability, planner and duration policies | `src/metanoia_ai/domain/{free_time,planner,schedule_duration,project_breakdown}.py` |
| Calendar sources, subscription and active timers | `src/metanoia_ai/infrastructure/db/{import_batch_context,schedule_repository,quota_repository,project_import_repository}.py` |
| HMAC integrity and expiry | `src/metanoia_ai/infrastructure/files/import_draft.py` |
| Transaction, guards and Approved slot SQL | `src/metanoia_ai/infrastructure/db/excel_plan_repository.py` and its application port |
| Business specification and implementation notes | `docs/METANOIA_SMART_IMPORT_COMPLETE_CODEX.md`, `docs/SMART_IMPORT_HANDOFF.md`, `docs/database.md`, `plans/FR-08c.md` |
| Wire schemas | `metanoia_ai.api.main.app.openapi()` generated without starting the service |
| Automated evidence | Existing import API, application, domain, parser and repository tests listed in section 15 |

For this integration, implemented source and generated DTO schemas determine what can be sent today. Record differences from the older specification rather than implementing imaginary endpoints or fields. The OpenAPI response declarations currently describe success and framework 422; **additional runtime statuses below are verified in handlers and must also be handled**.

### 1.2 Important differences from the original specification

| Earlier proposal or expectation | Actual implementation / Frontend consequence |
|---|---|
| Separate new public import API family | Use the three Excel Plan operations above, inside the existing feature. Internal model names still contain `Batch`. |
| Core must approve imported slots separately | The user subsequently authorized direct Approved import in AI. Smart confirmation writes entities and accepted slots together; do not call a second approval API for this workflow. |
| One project per workbook universally | Applies to v2. The legacy template can contain multiple projects and retains its existing behavior. |
| Durable batch/draft storage | Draft is client-held and signed. No refresh restoration or result journal is implemented. |
| All original scheduling issues disappear after resolution | Original conflict/issue diagnostics may remain alongside valid replacements. Distinguish original diagnostics from unresolved accepted scheduling problems. |
| A priority editor, arbitrary new rows or manual editing of every proposed segment | These are not supported by the edit contract. See section 7. |
| Partial scheduling may be approved with an opt-in | Current confirmation rejects a task with nonempty accepted slots whose total is incomplete/excessive. `allow_unscheduled` is not a partial-schedule override. |
| Retry returns the prior Smart result | Smart repeats are rejected, not replayed. Legacy exact-payload replay behaves differently. See section 8. |
| Productive score per domain/hour | The read model supplies an hour-to-score map and separate domain K values. Do not invent domain/hour compatibility scores. |
| Opt-in reoptimization of otherwise valid original slots | No such request flag exists. `fill_missing` requests missing work, not permission to move all retained originals. |
| Internal Approved implies Google sync | No Google synchronization is requested by this import. Display the returned warning. |

## 2. Authentication, configuration and safety boundaries

All three operations use the existing Backend-issued **Bearer access JWT** in `Authorization`. The AI verifies the JWT issuer/audience/signature/expiry and rejects missing, invalid or deleted accounts with 401. Do not introduce a second login flow or hardcode a token. The import routes do not introduce a new role/priority permission contract; preserve the existing Frontend feature permissions.

Use the Frontend's configured AI base URL/proxy. Relative URLs below are appended to that existing configuration. Do not assume a Backend prefix or hardcode localhost into product code.

For JSON requests use `Content-Type: application/json`. For FormData, **let the browser set multipart Content-Type and boundary**. Remove any default JSON Content-Type header applied by the existing client to multipart requests.

`IMPORT_DRAFT_SIGNING_KEY` and `JWT_SECRET` belong exclusively to the AI Service environment. Never add them to Frontend environment variables, code, bundles, localStorage, analytics or network payloads. The draft `token` is an opaque integrity value, not the access JWT and not a secret signing key. Keep it in the import's in-memory state; do not parse, recreate, log or expose it in normal UI.

Preview and Resolve perform no application database writes, do not create proposals and do not charge LLM quota. Import uses deterministic parsing/planning, not an LLM. Confirmation is the persistence boundary and requires explicit user consent. Do not call Confirm for validation or button previews.

## 3. Workbook formats and upload limits

### 3.1 Legacy template

One selected legacy workbook uses the existing compatible flow. Canonical sheet/header names:

| Sheet | Header columns |
|---|---|
| `Projects` | `project_code`, `name`, `description`, `deadline` |
| `Milestones` | `project_code`, `milestone_code`, `name`, `deadline` |
| `Tasks` | `project_code`, `milestone_code`, `name`, `estimated_minutes`, `domain`, `deadline` |

The legacy parser also recognizes the sheet names `Danh sách dự án`, `Cột mốc`, `Công việc chi tiết`, and the corresponding combined forms such as `Danh sách dự án (Projects)`. Exactly one accepted name for each required table must exist. Preserve existing template assets rather than translating headers arbitrarily.

| Legacy Vietnamese sheet | Recognized header-to-field mapping |
|---|---|
| Projects | `Mã dự án` -> project_code; `Tên dự án` -> name; `Mô tả tổng quan & Mục tiêu cốt lõi` -> description; `Hạn hoàn thành (Deadline)` -> deadline |
| Milestones | `Mã dự án` -> project_code; `Mã cột mốc` -> milestone_code; `Tên cột mốc (Milestone)` -> name; `Hạn cột mốc` -> deadline |
| Tasks | `Mã cột mốc` -> milestone_code; `Dự án` -> project_name; `Tên công việc (Task)` -> name; `Thời lượng ước tính (giờ)` -> estimated_hours; `Hạn chót (Due Date)` -> deadline; optional `Loại việc` -> domain |

The Vietnamese task form resolves project codes from milestone parents and project names, and converts hours to whole minutes. A missing/unknown domain still needs correction through the legacy editor. Project/milestone codes use existing scoped normalization; the Frontend must not derive new IDs or guess ambiguous parent mappings.

Legacy dates/estimates are returned as strings in `PlanRow`. Empty task deadlines inherit milestone then project. Legacy confirmation sets Project Start Date to the user's current date, rejects past project deadlines, creates Flexible/ToDo tasks, and creates no ScheduleSlot. It does **not** implement all Smart temporal/hierarchy rules; do not promise v2 scheduling for a legacy preview. Retain the existing editable legacy row workflow and submit its legacy payload.

### 3.2 Smart template v2

Exactly one new personal Project per workbook. No merge into an existing project.

| Sheet | Required structure and supported values |
|---|---|
| `Project` | `Field`, `Value` columns. `Project Name` and `Deadline` required; `Description` and `Start Date` optional. Repeated/unknown keys or additional project sections are invalid. |
| `Tasks` | Headers `Task ID`, `Milestone`, `Task Name`, `Domain`, `Duration (h)` required. `Deadline` and `Milestone Deadline` headers/values optional. Task ID unique in this workbook. |
| `Schedule` | Optional, empty or header-only allowed. Headers `Task ID`, `Date`, `Start Time`, `End Time`, `Slot Type`. `Slot Type` must explicitly be `Fixed` or `Flexible`. A Task ID can repeat in this sheet. |

Same milestone name groups tasks within one workbook; grouping is case-insensitive. Inconsistent milestone deadlines are errors. Missing milestone deadline inherits Project Deadline; missing task deadline inherits milestone. Task deadline must be on/before milestone deadline, on/before Project Deadline. Domain must match an active name returned by the server; do not maintain a separate hardcoded domain list.

Use Excel date/time cells or strings `YYYY-MM-DD` / `HH:MM`. Slash/Vietnamese textual date formats are not supported in v2. Date cells with a non-midnight datetime value are not an alternative timestamp deadline contract. Date-only deadlines use the canonical **23:59 user-local** helper. Slot date/time is interpreted in the server-returned user timezone; ambiguous/nonexistent DST times and overnight/end-before-start intervals are invalid.

`duration_hours` is a decimal string representing hours; convert input to a string before an edit, not a JSON number. The backend requires positive, finite hours that convert to exact whole minutes, up to the supported 32-bit minute limit. `2.5` means 150 minutes; `0`, negative values, NaN and fractional-minute estimates are invalid. Do not round invalid input silently. Project/Milestone names are limited to 150 characters, Task names to 200, descriptions to 1,000 and Task ID to 100. The server remains authoritative.

| Bound | Implementation |
|---|---|
| Upload count | At most 10 files; existing maximum 20 projects and the user's project allowance also apply |
| File size | 20 MiB per file; 50 MiB aggregate uploaded bytes |
| Request envelope | 51 MiB for Preview multipart; 17 MiB for JSON operations |
| Archive | At most 1,000 ZIP entries and 100 MiB declared uncompressed bytes/file; encrypted/macro-bearing workbooks rejected |
| Sheet | 5,000 data rows and 64 columns; 4,096 characters per cell |
| Aggregate parsed records | 20,000 across the uploaded batch; each normalized Project row counts once, plus Tasks and Schedule rows |
| Signed payload | 16 MiB canonical draft limit |

Formulas in imported cells are rejected; paste formula results as values. Unknown v2 sheets/headers are not a free-form import contract. A structurally invalid file has an `error` and no partial parsed rows; exclude it if valid files remain. If all files are structurally invalid the Smart route returns 422. With a single file the legacy-first fallback may surface a legacy parser error instead of the multi-file error shape; handle both.

Exact duplicate file hashes require excluding duplicates or explicitly setting the duplicate file's `create_new=true`. Same project title is only a warning; there is no automatic merge or overwrite. Always preserve server-issued file/row refs, including duplicate occurrence suffixes. Two workbooks with Task ID `T01` refer to different tasks.

Project allowance is read from the existing active-subscription project-limit policy and counts the user's non-default, non-Archived projects. `projects_left=null` means no numeric limit; `0` is a real exhausted allowance, not a missing value. Do not calculate entitlement or remaining quota from displayed project cards. The Smart scheduling context additionally requires an active subscription; absence is reported at Resolve/Confirm rather than inferred from a null allowance. Import does not consume an LLM-call quota.

## 4. Complete wire types

These interfaces describe JSON, not JavaScript Date objects or database entities. Server response dataclasses emit their default fields too. JSON-schema defaults on embedded draft input are **not** permission to omit fields from a signed review: send the complete unmodified response.

```ts
type UUID = string;
type DateOnly = string; // YYYY-MM-DD
type Instant = string;  // ISO 8601 with Z or explicit offset

interface PlanRow {
  source: string; // required
  project_code: string;
  milestone_code: string;
  name: string;
  description: string;
  deadline: string;
  estimated_minutes: string;
  domain: string;
}
// PlanRow input: all fields except source default to "".
interface PlanRows {
  projects: PlanRow[];
  milestones: PlanRow[];
  tasks: PlanRow[];
}
interface PlanIssue { source: string; field: string; code: string }
interface ExcelPreview {
  rows: PlanRows;
  domains: string[];
  issues: PlanIssue[];
  project_limit: number | null;
  projects_left: number | null;
}
interface LegacyConfirmRequest extends PlanRows { request_id: UUID }
interface SavedExcelPlan {
  projects: { project_id: UUID; name: string }[];
  milestone_count: number;
  task_count: number;
}

interface SourceRef {
  file_id: string;
  filename: string;
  sheet: string;
  row_number: number;
  column: string | null;
}
type RowKind = "project" | "task" | "slot";
interface ImportRow {
  ref: string;
  kind: RowKind;
  source: SourceRef;
  values: Record<string, string>;   // current editable raw values
  original: Record<string, string>; // immutable original values
  selected: boolean;
  unscheduled: boolean;
  convert_to_flexible: boolean;
  cells: Record<string, SourceRef>;
}
interface ImportFile {
  file_id: string;
  filename: string;
  content_hash: string;
  rows: ImportRow[];
  error: string | null;
  selected: boolean;
  create_new: boolean;
}
interface ImportIssue {
  code: string;
  severity: "warning" | "error";
  blocking_scope: "data" | "schedule" | "none";
  entity_ref: string;
  source: SourceRef;
  message: string;
  allowed_actions: string[];
}
interface ImportInterval {
  ref: string;
  task_ref: string;
  file_id: string; // empty for protected system intervals
  start: Instant;
  end: Instant;
  slot_type: string; // imported/proposed values: Fixed or Flexible
  source: SourceRef;
  flags: string[];
}
type ConflictType =
  | "SYSTEM_CONFLICT"
  | "INTERNAL_FILE_CONFLICT"
  | "CROSS_FILE_CONFLICT";
interface ImportConflict {
  id: string;
  type: ConflictType;
  left_ref: string;
  right_ref: string;
  overlap_start: Instant;
  overlap_end: Instant;
  flags: string[];
}
type ScheduleAction = "KEEP" | "MOVE" | "ADD" | "UNSCHEDULED" | "MANUAL_REQUIRED";
interface ScheduleChange {
  id: string;
  task_ref: string;
  action: ScheduleAction;
  original_slots: ImportInterval[];
  proposed_slots: ImportInterval[];
  reason_codes: string[];
  estimated_minutes: number;
  required_minutes: number;
  allocated_minutes: number;
  missing_minutes: number;
}
interface ImportSummary {
  selected_projects: number;
  selected_tasks: number;
  selected_slots: number;
  conflict_pairs?: number; // added after Resolve
  required_minutes?: number;
  allocated_minutes?: number;
  missing_minutes?: number;
  [key: string]: number | undefined;
}
interface NormalizedProject {
  project_ref: string;
  start_date: DateOnly;
  deadline: DateOnly;
  [key: string]: string;
}
interface NormalizedTask {
  task_ref: string;
  project_ref: string;
  effective_deadline: Instant;
  milestone_deadline: DateOnly;
  release: Instant;
  estimated_minutes: string; // numeric string, not number
  overdue: string;           // "true" or "false", not boolean
  [key: string]: string;
}
interface ImportCapabilities {
  tasks_only_confirm: boolean;
  scheduled_confirm: boolean;
  safe_confirm_replay: boolean;
  durable_resume: boolean;
  [key: string]: boolean;
}
interface BatchDraft {
  batch_id: UUID;
  revision: number;
  expires_at: Instant;
  timezone: string;
  server_now: Instant;
  files: ImportFile[];
  domains: string[];
  projects_left: number | null;
  issues: ImportIssue[];
  conflicts: ImportConflict[];
  changes: ScheduleChange[];
  context_version: string | null;
  resolved: boolean;
  existing_intervals: ImportInterval[];
  calendar_context: Record<string, string>;
  summary: ImportSummary;
  normalized_projects: NormalizedProject[];
  normalized_tasks: NormalizedTask[];
  capabilities: ImportCapabilities;
}
interface BatchReview { draft: BatchDraft; token: string }
interface ResolveEdit { entity_ref: string; field: string; value: string | boolean }
interface ResolveRequest {
  review: BatchReview;    // required
  edits?: ResolveEdit[];  // default [], maximum 20,000
  fill_missing?: boolean; // default false
}
interface SmartConfirmRequest {
  review: BatchReview;       // required
  request_id: UUID;          // required
  schedule?: boolean;        // default TRUE on /projects/import/plan
  allow_unscheduled?: boolean; // default false
}
interface ApprovedImportSlot {
  slot_ref: string;
  slot_id: UUID;
  task_id: UUID;
  start: Instant;
  end: Instant;
  status: "Approved";
}
interface BatchResult {
  projects: { project_ref: string; project_id: UUID }[];
  tasks: { task_ref: string; task_id: UUID }[];
  milestone_count: number;
  task_count: number;
  approved_slot_count: number;
  result_status: "imported_with_schedule" | "imported_unscheduled";
  safe_confirm_replay: boolean;
  warnings: string[];
  approved_slots: ApprovedImportSlot[];
  unscheduled_task_refs: string[];
}
type PreviewResponse = ExcelPreview | BatchReview;
type ConfirmRequest = LegacyConfirmRequest | SmartConfirmRequest;
type ConfirmResponse = SavedExcelPlan | BatchResult;
```

### 4.1 Defaults and free-form dictionaries

| Type | Defaults / interpretation |
|---|---|
| `PlanRows` | Lists default empty in the domain; legacy Confirm still requires all three arrays in its request. |
| `SourceRef` | `column=null`; row number 0 and empty filename/file ID are used for batch/system diagnostics. |
| `ImportRow` | `selected=true`, `unscheduled=false`, `convert_to_flexible=false`, `cells={}`. `kind`, `ref`, `source`, `values`, `original` required. |
| `ImportFile` | `error=null`, `selected=true`, `create_new=false`. |
| `ImportIssue` | `allowed_actions=[]`; all other fields required. Treat unknown codes/actions as diagnostics, not executable function names. |
| `ImportInterval` | `flags=[]`. `minutes` is a Python property, **not** a JSON field on intervals. Compute display-only duration from instants. |
| `BatchDraft` | Fields through `issues` are required in OpenAPI; other collections default empty, `context_version=null`, `resolved=false`. Preserve all returned fields. |
| `capabilities` | Currently tasks-only/scheduled confirm true; safe replay/durable resume false. They are booleans, unlike normalized strings. |
| `calendar_context` | After Resolve: `day_start`, `day_end`, `works_on_weekend`, `buffer_minutes`, `search_end`, `breaks`. All values are strings; empty before Resolve. Do not calculate signing data from them. |
| `BatchResult` | Counts/status/warnings/slot lists have dataclass defaults; actual confirmation sets the emitted outcome. OpenAPI uses string-map arrays for created refs/slots; the interfaces above describe the actual keys produced by the use case. |

The server does not return a separate Smart Milestone array. Derive display grouping from Task `values.milestone` within each project, and use normalized task milestone deadlines. It returns a **milestone count**, not created milestone IDs. Likewise a Smart created-project ref has no `name`; join to the reviewed project row for labels. Do not invent missing response properties.

## 5. API 1 — Preview

`POST /projects/import/plan/preview`, authenticated multipart/form-data, 200 on successful parse/preview. No query parameters.

| Multipart field | Public/compatibility behavior |
|---|---|
| `files` | Public field; append one or multiple real File objects with the same key. Optional at schema level only to allow the compatibility alias; at least one upload is required at runtime. |
| `file` | Hidden from Swagger but accepted for a single legacy client upload; it also auto-detects a single valid v2 workbook. |

Never append `""`, `"string"`, a filename string, `null`, or JSON to these fields. An unused empty multipart value is tolerated for compatibility, not a recommended client representation. Two populated field names are rejected. Multiple parts named singular `file` are rejected.

```ts
function formForImport(files: File[]): FormData {
  if (files.length === 0) throw new Error("Choose at least one XLSX file.");
  const form = new FormData();
  for (const file of files) form.append("files", file, file.name);
  return form; // browser supplies Content-Type/boundary
}
function legacyForm(file: File): FormData {
  const form = new FormData();
  form.append("file", file, file.name);
  return form; // do not append an empty files field
}
function isSmartPreview(value: PreviewResponse): value is BatchReview {
  return "draft" in value && "token" in value;
}
```

With one upload, the route first tries the legacy parser, then falls back to a structurally valid v2 parser. Thus one file supplied as `files` can still return a legacy response. With multiple uploads it uses v2 processing for all files. Do not infer the response mode solely from the field name, filename or upload count; discriminate on `rows` versus `{draft, token}`.

Display `files[].rows` grouped by file and project. Map `kind` to project/task/schedule tables. A `values` entry is a string and can be missing/invalid; display raw data and issues without coercing the signed object. Use `cells[field]` for a precise cell location where available; fall back to row `source`. A formula/structure error may be encoded as an error-code prefix plus location in `ImportFile.error`; display safely without pretending it is an editable parsed row.

Preview Smart responses contain normalized data, issues, active domain names and allowance. Their `conflicts`/`changes` are empty and `resolved=false` until Resolve. Do not announce zero calendar conflicts on the basis of Preview alone.

### 5.1 Complete legacy examples

Illustrative values below are derived from a fake repository and fixed clock. They are not actual user imports.

Legacy Preview response:

```json
{
  "rows": {
    "projects": [
      {
        "source": "Projects!2",
        "project_code": "P1",
        "milestone_code": "",
        "name": "Example legacy project",
        "description": "Development fixture",
        "deadline": "2026-12-15",
        "estimated_minutes": "",
        "domain": ""
      }
    ],
    "milestones": [
      {
        "source": "Milestones!2",
        "project_code": "P1",
        "milestone_code": "M1",
        "name": "Milestone 1",
        "description": "",
        "deadline": "2026-12-15",
        "estimated_minutes": "",
        "domain": ""
      }
    ],
    "tasks": [
      {
        "source": "Tasks!2",
        "project_code": "P1",
        "milestone_code": "M1",
        "name": "Example task",
        "description": "",
        "deadline": "",
        "estimated_minutes": "120",
        "domain": "Coding"
      }
    ]
  },
  "domains": [
    "Coding"
  ],
  "issues": [],
  "project_limit": 10,
  "projects_left": 10
}
```

Legacy Confirm request (used later, not sent to Preview):

```json
{
  "request_id": "00000000-0000-0000-0000-0000000001f4",
  "projects": [
    {
      "source": "Projects!2",
      "project_code": "P1",
      "milestone_code": "",
      "name": "Example legacy project",
      "description": "Development fixture",
      "deadline": "2026-12-15",
      "estimated_minutes": "",
      "domain": ""
    }
  ],
  "milestones": [
    {
      "source": "Milestones!2",
      "project_code": "P1",
      "milestone_code": "M1",
      "name": "Milestone 1",
      "description": "",
      "deadline": "2026-12-15",
      "estimated_minutes": "",
      "domain": ""
    }
  ],
  "tasks": [
    {
      "source": "Tasks!2",
      "project_code": "P1",
      "milestone_code": "M1",
      "name": "Example task",
      "description": "",
      "deadline": "",
      "estimated_minutes": "120",
      "domain": "Coding"
    }
  ]
}
```

Legacy Confirm response:

```json
{
  "projects": [
    {
      "project_id": "9467c9a5-6cac-590b-becb-2fb621f09dba",
      "name": "Example legacy project"
    }
  ],
  "milestone_count": 1,
  "task_count": 1
}
```

### 5.2 Complete Smart Preview example

This and subsequent Smart examples are serialized from actual DTOs using **fake repositories, a fake signing key and a fixed clock**. They are structurally complete but cannot be submitted to a live AI Service. Do not change expiry or reuse their tokens. Live requests must use the full review returned by the user's running service.

```json
{
  "draft": {
    "batch_id": "334e0d5e-c154-4d88-ba6b-00cfcec60682",
    "revision": 1,
    "expires_at": "2026-12-14T01:30:00Z",
    "timezone": "Asia/Ho_Chi_Minh",
    "server_now": "2026-12-14T01:00:00Z",
    "files": [
      {
        "file_id": "f7823a54a2588d5a1b1117c2-0",
        "filename": "Example project.xlsx",
        "content_hash": "f7823a54a2588d5a1b1117c28e7e8456e12ace547763c69454469ac02e754267",
        "rows": [
          {
            "ref": "f7823a54a2588d5a1b1117c2-0:Project:2",
            "kind": "project",
            "source": {
              "file_id": "f7823a54a2588d5a1b1117c2-0",
              "filename": "Example project.xlsx",
              "sheet": "Project",
              "row_number": 2,
              "column": null
            },
            "values": {
              "name": "Example project",
              "description": "Test",
              "start_date": "2026-12-01",
              "deadline": "2026-12-15"
            },
            "original": {
              "name": "Example project",
              "description": "Test",
              "start_date": "2026-12-01",
              "deadline": "2026-12-15"
            },
            "selected": true,
            "unscheduled": false,
            "convert_to_flexible": false,
            "cells": {
              "name": {
                "file_id": "f7823a54a2588d5a1b1117c2-0",
                "filename": "Example project.xlsx",
                "sheet": "Project",
                "row_number": 2,
                "column": "B"
              },
              "description": {
                "file_id": "f7823a54a2588d5a1b1117c2-0",
                "filename": "Example project.xlsx",
                "sheet": "Project",
                "row_number": 3,
                "column": "B"
              },
              "start_date": {
                "file_id": "f7823a54a2588d5a1b1117c2-0",
                "filename": "Example project.xlsx",
                "sheet": "Project",
                "row_number": 4,
                "column": "B"
              },
              "deadline": {
                "file_id": "f7823a54a2588d5a1b1117c2-0",
                "filename": "Example project.xlsx",
                "sheet": "Project",
                "row_number": 5,
                "column": "B"
              }
            }
          },
          {
            "ref": "f7823a54a2588d5a1b1117c2-0:Tasks:2",
            "kind": "task",
            "source": {
              "file_id": "f7823a54a2588d5a1b1117c2-0",
              "filename": "Example project.xlsx",
              "sheet": "Tasks",
              "row_number": 2,
              "column": null
            },
            "values": {
              "task_id": "T01",
              "milestone": "M1",
              "name": "Code",
              "domain": "Coding",
              "duration_hours": "2",
              "deadline": "2026-12-15"
            },
            "original": {
              "task_id": "T01",
              "milestone": "M1",
              "name": "Code",
              "domain": "Coding",
              "duration_hours": "2",
              "deadline": "2026-12-15"
            },
            "selected": true,
            "unscheduled": false,
            "convert_to_flexible": false,
            "cells": {
              "task_id": {
                "file_id": "f7823a54a2588d5a1b1117c2-0",
                "filename": "Example project.xlsx",
                "sheet": "Tasks",
                "row_number": 2,
                "column": "A"
              },
              "milestone": {
                "file_id": "f7823a54a2588d5a1b1117c2-0",
                "filename": "Example project.xlsx",
                "sheet": "Tasks",
                "row_number": 2,
                "column": "B"
              },
              "name": {
                "file_id": "f7823a54a2588d5a1b1117c2-0",
                "filename": "Example project.xlsx",
                "sheet": "Tasks",
                "row_number": 2,
                "column": "C"
              },
              "domain": {
                "file_id": "f7823a54a2588d5a1b1117c2-0",
                "filename": "Example project.xlsx",
                "sheet": "Tasks",
                "row_number": 2,
                "column": "D"
              },
              "duration_hours": {
                "file_id": "f7823a54a2588d5a1b1117c2-0",
                "filename": "Example project.xlsx",
                "sheet": "Tasks",
                "row_number": 2,
                "column": "E"
              },
              "deadline": {
                "file_id": "f7823a54a2588d5a1b1117c2-0",
                "filename": "Example project.xlsx",
                "sheet": "Tasks",
                "row_number": 2,
                "column": "F"
              }
            }
          }
        ],
        "error": null,
        "selected": true,
        "create_new": false
      }
    ],
    "domains": [
      "Coding"
    ],
    "projects_left": 10,
    "issues": [],
    "conflicts": [],
    "changes": [],
    "context_version": null,
    "resolved": false,
    "existing_intervals": [],
    "calendar_context": {},
    "summary": {
      "selected_projects": 1,
      "selected_tasks": 1,
      "selected_slots": 0
    },
    "normalized_projects": [
      {
        "project_ref": "f7823a54a2588d5a1b1117c2-0:Project:2",
        "start_date": "2026-12-01",
        "deadline": "2026-12-15"
      }
    ],
    "normalized_tasks": [
      {
        "task_ref": "f7823a54a2588d5a1b1117c2-0:Tasks:2",
        "project_ref": "f7823a54a2588d5a1b1117c2-0:Project:2",
        "effective_deadline": "2026-12-15T23:59:00+07:00",
        "milestone_deadline": "2026-12-15",
        "release": "2026-12-14T01:00:00+00:00",
        "estimated_minutes": "120",
        "overdue": "false"
      }
    ],
    "capabilities": {
      "tasks_only_confirm": true,
      "scheduled_confirm": true,
      "safe_confirm_replay": false,
      "durable_resume": false
    }
  },
  "token": "7a22926fd5e0a7265e1c135a678a3fa0cfc096d266a14777ea3dc202f61a6e87"
}
```

## 6. API 2 — Resolve

`POST /projects/import/plan/resolve`, authenticated application/json, 200 with a complete new `BatchReview`. `review` is mandatory; `edits` defaults to `[]`, maximum 20,000; `fill_missing` defaults to false. Extra top-level properties are rejected.

**`review` must be the complete latest successful Preview/Resolve response, containing both `draft` and `token`.** Do not send only `draft`, a token alone, `review:null`, a JSON-encoded string, or a previous Resolve **request**. The response has only `draft` and `token` at its root; a Resolve request has `review`, `edits`, `fill_missing` at its root.

```ts
const request: ResolveRequest = {
  review: latestReview, // exact response object retained in memory
  edits: pendingEdits,
  fill_missing: completeSchedulingPreference,
};
// Replace latestReview atomically with the returned response on success.
```

### 6.1 Supported edits

`entity_ref` is either a returned `ImportFile.file_id` or an existing `ImportRow.ref`. It is not a Task ID cell, database UUID, change ID or generally a proposed slot ref. String cell edits are trimmed, limited to 4,096 characters, then validated. Boolean decisions require JSON booleans, not `"true"`/`"false"`.

| Entity | Supported `field` | `value` |
|---|---|---|
| File | `selected`, `create_new` | boolean |
| Project row | `name`, `description`, `start_date`, `deadline` | string; dates `YYYY-MM-DD` |
| Project row | `selected` | boolean |
| Task row | `task_id`, `milestone`, `name`, `domain`, `duration_hours`, `deadline`, `milestone_deadline` | string; hours remain decimal strings |
| Task row | `selected`, `unscheduled`, `convert_to_flexible` | boolean |
| Slot row | `task_id`, `date`, `start_time`, `end_time`, `slot_type` | string; date ISO, time HH:MM, type Fixed/Flexible |
| Slot row | `selected` | boolean |

Project/task exclusion has cascading **effective selection**; the server does not overwrite every child boolean. Preserve child choices so reselecting a parent can restore them. File exclusion is how to bypass an invalid file. Use `create_new=true` only after the user explicitly accepts creating another project for identical contents.

Milestones are groups, not separate editable Smart rows. Rename/change their date by editing each affected Task row consistently in the same Resolve request; conflicting dates within the same milestone group are rejected. To move a task to another milestone, edit its `milestone`. Use the returned active domain list for `domain`.

An empty string in an optional task/milestone deadline clears that override and restores the supported parent inheritance. An empty Project deadline, required task estimate or required name is invalid. An omitted/cleared Smart Project Start Date defaults to the user's current date only where the resulting date hierarchy is valid.

Example construction using real references from the latest response:

```ts
const project = latestReview.draft.files[0].rows.find(r => r.kind === "project")!;
const task = latestReview.draft.files[0].rows.find(r => r.kind === "task")!;
const edits: ResolveEdit[] = [
  { entity_ref: project.ref, field: "name", value: "Reviewed project name" },
  { entity_ref: task.ref, field: "duration_hours", value: "2.5" },
  { entity_ref: task.ref, field: "domain", value: latestReview.draft.domains[0] },
];
// Send with the untouched latestReview, then review the new schedule again.
```

### 6.2 Fixed conversion, removing slots and Unscheduled choices

- Set a Task row's `convert_to_flexible=true` only after explicit user consent. It changes the effective type of that task's imported slots; `original` remains intact.
- This decision is required when importing a task with original Fixed intent as Flexible/ToDo without a schedule, even if its original Fixed slot is deselected or edited away. Merely setting `allow_unscheduled` is insufficient.
- To keep a Fixed appointment, edit its existing Schedule row into a valid future interval and Resolve. A single valid Fixed interval is supported. Multiple Fixed or mixed Fixed/Flexible intervals per task require revision/splitting by the user; this API does not create subtasks automatically.
- To request Fixed again after a previous conversion, clear the task's conversion flag and edit the existing slot type/time explicitly; do not leave `convert_to_flexible=true` and expect `slot_type=Fixed` to win.
- Remove an existing source slot through its `selected=false`. Mark a task `unscheduled=true` when the user chooses no schedule for that task; Resolve again. Choosing task Unscheduled removes its proposed slots, not the task itself.
- Current edits cannot add/delete arbitrary rows, create subtasks, set database status, add priority, or directly edit `changes`. For a generated `proposal:...` ref without a Schedule row in `files[].rows`, the API cannot directly edit that segment: use a supported source-row edit and Resolve, mark the task unscheduled/excluded, or reupload a corrected workbook. This is an integration limitation, not a missing Frontend control to invent.

### 6.3 `fill_missing` and duration policy

`false` preserves feasible original slots and attempts replacement of lost/conflicting or past Flexible work. A task with no slots can remain unscheduled. It does not automatically fill every gap between existing allocation and the policy requirement.

`true` additionally attempts to fill missing work up to the required duration. Use it when the user requests a complete proposed schedule, including tasks with no original slots. This preference is **not stored as a draft field**: retain it separately in Frontend state and send it on every subsequent Resolve. Resending false can remove earlier generated additions; always display the newly returned review.

For Flexible work, the engine computes canonical minutes using current subscription/domain K policy (Free does not apply K; paid uses actual/default domain K). Required minutes are at least both the canonical requirement and total imported planned duration. Accepted originals are not silently resized. `estimated_minutes` remains the user's estimate. Fixed appointments use their actual blocked duration, not K. A remaining `DURATION_MISMATCH` warning does not mean a complete proposed replacement is invalid: compare allocated versus required minutes.

Example: 120 estimated/imported minutes and a policy requirement of 150 produce a warning. With false, 120 may remain allocated and 30 missing. With true and sufficient availability, the proposal contains 150 allocated minutes while the original estimate remains 120. Do not edit estimates just to hide this warning.

### 6.4 Complete illustrative Resolve request and response

These complete JSON examples use the fake review described in section 5.2. For a live request, substitute the **entire** live review object, not individual draft fields.

```json
{
  "review": {
    "draft": {
      "batch_id": "334e0d5e-c154-4d88-ba6b-00cfcec60682",
      "revision": 1,
      "expires_at": "2026-12-14T01:30:00Z",
      "timezone": "Asia/Ho_Chi_Minh",
      "server_now": "2026-12-14T01:00:00Z",
      "files": [
        {
          "file_id": "f7823a54a2588d5a1b1117c2-0",
          "filename": "Example project.xlsx",
          "content_hash": "f7823a54a2588d5a1b1117c28e7e8456e12ace547763c69454469ac02e754267",
          "rows": [
            {
              "ref": "f7823a54a2588d5a1b1117c2-0:Project:2",
              "kind": "project",
              "source": {
                "file_id": "f7823a54a2588d5a1b1117c2-0",
                "filename": "Example project.xlsx",
                "sheet": "Project",
                "row_number": 2,
                "column": null
              },
              "values": {
                "name": "Example project",
                "description": "Test",
                "start_date": "2026-12-01",
                "deadline": "2026-12-15"
              },
              "original": {
                "name": "Example project",
                "description": "Test",
                "start_date": "2026-12-01",
                "deadline": "2026-12-15"
              },
              "selected": true,
              "unscheduled": false,
              "convert_to_flexible": false,
              "cells": {
                "name": {
                  "file_id": "f7823a54a2588d5a1b1117c2-0",
                  "filename": "Example project.xlsx",
                  "sheet": "Project",
                  "row_number": 2,
                  "column": "B"
                },
                "description": {
                  "file_id": "f7823a54a2588d5a1b1117c2-0",
                  "filename": "Example project.xlsx",
                  "sheet": "Project",
                  "row_number": 3,
                  "column": "B"
                },
                "start_date": {
                  "file_id": "f7823a54a2588d5a1b1117c2-0",
                  "filename": "Example project.xlsx",
                  "sheet": "Project",
                  "row_number": 4,
                  "column": "B"
                },
                "deadline": {
                  "file_id": "f7823a54a2588d5a1b1117c2-0",
                  "filename": "Example project.xlsx",
                  "sheet": "Project",
                  "row_number": 5,
                  "column": "B"
                }
              }
            },
            {
              "ref": "f7823a54a2588d5a1b1117c2-0:Tasks:2",
              "kind": "task",
              "source": {
                "file_id": "f7823a54a2588d5a1b1117c2-0",
                "filename": "Example project.xlsx",
                "sheet": "Tasks",
                "row_number": 2,
                "column": null
              },
              "values": {
                "task_id": "T01",
                "milestone": "M1",
                "name": "Code",
                "domain": "Coding",
                "duration_hours": "2",
                "deadline": "2026-12-15"
              },
              "original": {
                "task_id": "T01",
                "milestone": "M1",
                "name": "Code",
                "domain": "Coding",
                "duration_hours": "2",
                "deadline": "2026-12-15"
              },
              "selected": true,
              "unscheduled": false,
              "convert_to_flexible": false,
              "cells": {
                "task_id": {
                  "file_id": "f7823a54a2588d5a1b1117c2-0",
                  "filename": "Example project.xlsx",
                  "sheet": "Tasks",
                  "row_number": 2,
                  "column": "A"
                },
                "milestone": {
                  "file_id": "f7823a54a2588d5a1b1117c2-0",
                  "filename": "Example project.xlsx",
                  "sheet": "Tasks",
                  "row_number": 2,
                  "column": "B"
                },
                "name": {
                  "file_id": "f7823a54a2588d5a1b1117c2-0",
                  "filename": "Example project.xlsx",
                  "sheet": "Tasks",
                  "row_number": 2,
                  "column": "C"
                },
                "domain": {
                  "file_id": "f7823a54a2588d5a1b1117c2-0",
                  "filename": "Example project.xlsx",
                  "sheet": "Tasks",
                  "row_number": 2,
                  "column": "D"
                },
                "duration_hours": {
                  "file_id": "f7823a54a2588d5a1b1117c2-0",
                  "filename": "Example project.xlsx",
                  "sheet": "Tasks",
                  "row_number": 2,
                  "column": "E"
                },
                "deadline": {
                  "file_id": "f7823a54a2588d5a1b1117c2-0",
                  "filename": "Example project.xlsx",
                  "sheet": "Tasks",
                  "row_number": 2,
                  "column": "F"
                }
              }
            }
          ],
          "error": null,
          "selected": true,
          "create_new": false
        }
      ],
      "domains": [
        "Coding"
      ],
      "projects_left": 10,
      "issues": [],
      "conflicts": [],
      "changes": [],
      "context_version": null,
      "resolved": false,
      "existing_intervals": [],
      "calendar_context": {},
      "summary": {
        "selected_projects": 1,
        "selected_tasks": 1,
        "selected_slots": 0
      },
      "normalized_projects": [
        {
          "project_ref": "f7823a54a2588d5a1b1117c2-0:Project:2",
          "start_date": "2026-12-01",
          "deadline": "2026-12-15"
        }
      ],
      "normalized_tasks": [
        {
          "task_ref": "f7823a54a2588d5a1b1117c2-0:Tasks:2",
          "project_ref": "f7823a54a2588d5a1b1117c2-0:Project:2",
          "effective_deadline": "2026-12-15T23:59:00+07:00",
          "milestone_deadline": "2026-12-15",
          "release": "2026-12-14T01:00:00+00:00",
          "estimated_minutes": "120",
          "overdue": "false"
        }
      ],
      "capabilities": {
        "tasks_only_confirm": true,
        "scheduled_confirm": true,
        "safe_confirm_replay": false,
        "durable_resume": false
      }
    },
    "token": "7a22926fd5e0a7265e1c135a678a3fa0cfc096d266a14777ea3dc202f61a6e87"
  },
  "edits": [
    {
      "entity_ref": "f7823a54a2588d5a1b1117c2-0:Tasks:2",
      "field": "name",
      "value": "Reviewed example task"
    }
  ],
  "fill_missing": true
}
```

```json
{
  "draft": {
    "batch_id": "334e0d5e-c154-4d88-ba6b-00cfcec60682",
    "revision": 2,
    "expires_at": "2026-12-14T01:30:00Z",
    "timezone": "Asia/Ho_Chi_Minh",
    "server_now": "2026-12-14T01:00:00Z",
    "files": [
      {
        "file_id": "f7823a54a2588d5a1b1117c2-0",
        "filename": "Example project.xlsx",
        "content_hash": "f7823a54a2588d5a1b1117c28e7e8456e12ace547763c69454469ac02e754267",
        "rows": [
          {
            "ref": "f7823a54a2588d5a1b1117c2-0:Project:2",
            "kind": "project",
            "source": {
              "file_id": "f7823a54a2588d5a1b1117c2-0",
              "filename": "Example project.xlsx",
              "sheet": "Project",
              "row_number": 2,
              "column": null
            },
            "values": {
              "name": "Example project",
              "description": "Test",
              "start_date": "2026-12-01",
              "deadline": "2026-12-15"
            },
            "original": {
              "name": "Example project",
              "description": "Test",
              "start_date": "2026-12-01",
              "deadline": "2026-12-15"
            },
            "selected": true,
            "unscheduled": false,
            "convert_to_flexible": false,
            "cells": {
              "name": {
                "file_id": "f7823a54a2588d5a1b1117c2-0",
                "filename": "Example project.xlsx",
                "sheet": "Project",
                "row_number": 2,
                "column": "B"
              },
              "description": {
                "file_id": "f7823a54a2588d5a1b1117c2-0",
                "filename": "Example project.xlsx",
                "sheet": "Project",
                "row_number": 3,
                "column": "B"
              },
              "start_date": {
                "file_id": "f7823a54a2588d5a1b1117c2-0",
                "filename": "Example project.xlsx",
                "sheet": "Project",
                "row_number": 4,
                "column": "B"
              },
              "deadline": {
                "file_id": "f7823a54a2588d5a1b1117c2-0",
                "filename": "Example project.xlsx",
                "sheet": "Project",
                "row_number": 5,
                "column": "B"
              }
            }
          },
          {
            "ref": "f7823a54a2588d5a1b1117c2-0:Tasks:2",
            "kind": "task",
            "source": {
              "file_id": "f7823a54a2588d5a1b1117c2-0",
              "filename": "Example project.xlsx",
              "sheet": "Tasks",
              "row_number": 2,
              "column": null
            },
            "values": {
              "task_id": "T01",
              "milestone": "M1",
              "name": "Reviewed example task",
              "domain": "Coding",
              "duration_hours": "2",
              "deadline": "2026-12-15"
            },
            "original": {
              "task_id": "T01",
              "milestone": "M1",
              "name": "Code",
              "domain": "Coding",
              "duration_hours": "2",
              "deadline": "2026-12-15"
            },
            "selected": true,
            "unscheduled": false,
            "convert_to_flexible": false,
            "cells": {
              "task_id": {
                "file_id": "f7823a54a2588d5a1b1117c2-0",
                "filename": "Example project.xlsx",
                "sheet": "Tasks",
                "row_number": 2,
                "column": "A"
              },
              "milestone": {
                "file_id": "f7823a54a2588d5a1b1117c2-0",
                "filename": "Example project.xlsx",
                "sheet": "Tasks",
                "row_number": 2,
                "column": "B"
              },
              "name": {
                "file_id": "f7823a54a2588d5a1b1117c2-0",
                "filename": "Example project.xlsx",
                "sheet": "Tasks",
                "row_number": 2,
                "column": "C"
              },
              "domain": {
                "file_id": "f7823a54a2588d5a1b1117c2-0",
                "filename": "Example project.xlsx",
                "sheet": "Tasks",
                "row_number": 2,
                "column": "D"
              },
              "duration_hours": {
                "file_id": "f7823a54a2588d5a1b1117c2-0",
                "filename": "Example project.xlsx",
                "sheet": "Tasks",
                "row_number": 2,
                "column": "E"
              },
              "deadline": {
                "file_id": "f7823a54a2588d5a1b1117c2-0",
                "filename": "Example project.xlsx",
                "sheet": "Tasks",
                "row_number": 2,
                "column": "F"
              }
            }
          }
        ],
        "error": null,
        "selected": true,
        "create_new": false
      }
    ],
    "domains": [
      "Coding"
    ],
    "projects_left": 10,
    "issues": [],
    "conflicts": [],
    "changes": [
      {
        "id": "change:f7823a54a2588d5a1b1117c2-0:Tasks:2",
        "task_ref": "f7823a54a2588d5a1b1117c2-0:Tasks:2",
        "action": "ADD",
        "original_slots": [],
        "proposed_slots": [
          {
            "ref": "proposal:f7823a54a2588d5a1b1117c2-0:Tasks:2:0",
            "task_ref": "f7823a54a2588d5a1b1117c2-0:Tasks:2",
            "file_id": "f7823a54a2588d5a1b1117c2-0",
            "start": "2026-12-14T08:00:00+07:00",
            "end": "2026-12-14T10:00:00+07:00",
            "slot_type": "Flexible",
            "source": {
              "file_id": "f7823a54a2588d5a1b1117c2-0",
              "filename": "Example project.xlsx",
              "sheet": "Tasks",
              "row_number": 2,
              "column": null
            },
            "flags": []
          }
        ],
        "reason_codes": [
          "RESCHEDULE_FLEXIBLE"
        ],
        "estimated_minutes": 120,
        "required_minutes": 120,
        "allocated_minutes": 120,
        "missing_minutes": 0
      }
    ],
    "context_version": "b2c76619c936aa4802df46d88b11d16576823c0df04da8fdd0b3ec7c047af59e",
    "resolved": true,
    "existing_intervals": [],
    "calendar_context": {
      "day_start": "08:00:00",
      "day_end": "17:00:00",
      "works_on_weekend": "false",
      "buffer_minutes": "0",
      "search_end": "2026-12-21T01:00:00+00:00",
      "breaks": "12:00:00-13:00:00"
    },
    "summary": {
      "selected_projects": 1,
      "selected_tasks": 1,
      "selected_slots": 0,
      "conflict_pairs": 0,
      "required_minutes": 120,
      "allocated_minutes": 120,
      "missing_minutes": 0
    },
    "normalized_projects": [
      {
        "project_ref": "f7823a54a2588d5a1b1117c2-0:Project:2",
        "start_date": "2026-12-01",
        "deadline": "2026-12-15"
      }
    ],
    "normalized_tasks": [
      {
        "task_ref": "f7823a54a2588d5a1b1117c2-0:Tasks:2",
        "project_ref": "f7823a54a2588d5a1b1117c2-0:Project:2",
        "effective_deadline": "2026-12-15T23:59:00+07:00",
        "milestone_deadline": "2026-12-15",
        "release": "2026-12-14T01:00:00+00:00",
        "estimated_minutes": "120",
        "overdue": "false"
      }
    ],
    "capabilities": {
      "tasks_only_confirm": true,
      "scheduled_confirm": true,
      "safe_confirm_replay": false,
      "durable_resume": false
    }
  },
  "token": "90ec14e7e0d4da3181ce71b4b33cc1f13d61c21d17f17eca2fb296c6c23e080b"
}
```

## 7. Conflicts, issues, actions and scheduling display

### 7.1 Original conflicts versus accepted proposals

`draft.conflicts` is detected on eligible, normalized **original intervals before rescheduling**. It remains a diagnostic of what was uploaded. Past/overdue/explicitly unscheduled/excluded work does not reserve invalid historical time as future availability. The engine uses half-open overlap: `a.start < b.end && b.start < a.end`; adjacent endpoints do not overlap. Buffer rules may still prevent adjacency.

| `type` | Meaning | UI |
|---|---|---|
| `SYSTEM_CONFLICT` | Imported versus protected existing context | Show existing interval locked, with source flags |
| `INTERNAL_FILE_CONFLICT` | Two imported intervals in the same workbook | Show both row/file locations |
| `CROSS_FILE_CONFLICT` | Imported intervals in distinct workbooks | Show both project/file labels; no upload-order priority claim |

Each conflict has one stable pair ID, left/right refs, actual overlap start/end and flags. Count unordered pairs separately from affected tasks/slots. Look up original rows/intervals by ref and system entries through `existing_intervals`. Never expose a control to move system events. Existing-existing overlaps are not edit authorization.

System flags currently include `calendar`, `group`, `fixed`, `external`, `ACTIVE_SESSION_CONFLICT`, `UNCERTAIN_END`; conflict flags may also include `Fixed`. They are string arrays and should tolerate future values. System intervals intentionally have minimal labels and empty file/task refs. Do not derive private event titles or imported TaskType from a protected system interval's generic type.

Nonempty original `conflicts` is not alone a reason to block final confirmation if replacements are valid. Conversely, empty original conflicts is not proof of sufficient capacity or valid scheduling.

### 7.2 Scheduling actions and reason codes

| Action | Meaning |
|---|---|
| `KEEP` | Proposed intervals equal retained originals |
| `MOVE` | Task had original slots and proposal differs; can include retained plus additional slots |
| `ADD` | Slots proposed for a task without originals |
| `UNSCHEDULED` | No proposed slots, whether by choice, overdue state or unavailable capacity; inspect reasons |
| `MANUAL_REQUIRED` | User action still required, particularly protected Fixed conflicts |

There is no current emitted `REMOVE` action or per-proposal accept/reject ID API. Removal is expressed by supported selections/Unscheduled edits and another Resolve. All final proposed slots are accepted together by `schedule=true`.

`reason_codes` currently include `DURATION_MISMATCH`, `PAST_FLEXIBLE_SLOT`, `RESCHEDULE_FLEXIBLE`, `INSUFFICIENT_TIME`, `SEARCH_HORIZON_LIMIT`, `OVERDUE_TASK`, `UNSCHEDULED_BY_CHOICE`. Labels must explain the user effect without inventing priority scores. Unknown reason codes should render a generic readable diagnostic.

Display one row per task change and expandable interval rows. Splitting into several proposed slots still represents one task and one estimate. Show original and proposal calendars/tables, action, reasons, estimated/required/allocated/missing work minutes and user timezone. Proposed slots are not persisted events until Confirm returns success.

### 7.3 Issue code catalog

Use server `severity`, `blocking_scope`, `entity_ref`, `source`, `message` and `allowed_actions`, but map actions to the supported edit table, not arbitrary endpoint names. Some actions are suggestions to revise/reupload because arbitrary insertion/splitting is not implemented. Generic `problem()` issues default to `edit/exclude`; use the code-specific behavior below for clearer UI.

| Codes / families | Interpretation and Frontend action |
|---|---|
| `INVALID_PROJECT`, `INVALID_TASK`, `INVALID_TASK_REF`, `INVALID_DOMAIN`, `DUPLICATE_TASK_REF`, `ONE_PROJECT_REQUIRED` | Data blocking: correct supported values or exclude the affected entity/parent. |
| `DUPLICATE_FILE` | Data blocking until duplicate exclusion or explicit create-new decision. |
| `DUPLICATE_TITLE` | Warning; label separate creation, never merge. |
| `PROJECT_LIMIT` | Reduce selected projects and Resolve; allowance may change again at Confirm. |
| `OVERDUE_PROJECT`, `OVERDUE_TASK` | Warning, no automatic scheduling; edit deadlines, choose supported unscheduled import or exclude. |
| `PAST_FLEXIBLE_SLOT` | Historical interval; full original duration is proposed again when eligible. |
| `PAST_FIXED_SLOT` | Manual decision required; new Fixed time, explicit Flexible conversion or supported unscheduled choice. |
| `INVALID_INTERVAL`, `UNKNOWN_TASK_REF`, `DEADLINE_VIOLATION` | Correct/remove existing Schedule rows or exclude/mark task unscheduled and Resolve. Invalid slots must not be persisted. |
| `OUTSIDE_WORK_HOURS`, `BREAK_TIME_CONFLICT`, `ROUNDING_VIOLATION` | Original interval may be replaced for Flexible work; review actual proposal. For Fixed work require a supported manual correction. |
| `FIXED_SLOT_CONFLICT`, `UNSUPPORTED_SLOT_INTENT` | No automatic Fixed move; revise/convert/exclude, respecting task-level representation. |
| `DURATION_MISMATCH` | Compare original estimate, policy requirement and final allocation; warning can remain after successful filling. |
| `INSUFFICIENT_TIME` | Current bounded planning did not allocate all work before deadline. Do not shrink the estimate silently. |
| `SEARCH_HORIZON_LIMIT` | Deadline beyond search window; failure within the window is not proof of infeasibility up to deadline. |
| `SEARCH_BUDGET_LIMIT` | More than 200 tasks require moves/additions; reduce selection or choose unscheduled. |
| `CALENDAR_SYNC_STALE` | External data may be stale; show warning without claiming remote availability. |
| `ACTIVE_SESSION_UNCERTAIN_END` | Running personal/group focus timer conservatively protects the entire considered interval; defer scheduling or explicitly import without schedule. Never stop the timer. |
| `UNRESOLVED_SCHEDULE` | A task still has `MANUAL_REQUIRED`; user decision/Resolve needed. |
| `PARTIAL_SCHEDULE_NOT_SUPPORTED` | Nonempty accepted allocation is not the required total; fill/revise or mark task unscheduled and Resolve. |
| `INVALID_ACCEPTED_SCHEDULE`, `INVALID_SLOT_REF` | Accepted review is inconsistent; refresh/review, never hand-edit signed data. |
| `STALE_SLOT_TIME`, `ACCEPTED_SLOT_CONFLICT` | Confirm returns stale-context rejection; resolve and require another review. |
| `CALENDAR_RANGE_LIMIT`, `CONFLICT_LIMIT`, `DRAFT_SIZE_LIMIT` | Technical bounds; reduce horizon/batch/selection and restart as necessary. |

Parser file errors include `XLSX_REQUIRED`, `FILE_TOO_LARGE`, `UNSAFE_WORKBOOK`, `UNREADABLE_WORKBOOK`, `INVALID_V2_SHEETS`, `COLUMN_LIMIT`, `SHEET_LIMIT`, `CELL_LIMIT`, `INVALID_PROJECT_HEADER`, and location-suffixed families `MISSING_HEADER:...`, `FORMULA_CELL:...`, `INVALID_PROJECT_FIELD:...`, `REPEATED_PROJECT_FIELD:...`, `INVALID_HEADERS:...`, `EXTRA_CELLS:...`. Do not compare a location-suffixed code exclusively for exact equality to its prefix. For a malformed file without rows, offer exclusion/reupload, not a nonexistent cell-edit operation.

Legacy issues have `{source, field, code}` only. Codes include `required_or_too_long`, `too_long`, `invalid_date`, `past_project_deadline`, `duplicate`, `unknown_project`, `unknown_milestone`, `unknown_domain`, `invalid_minutes`, `missing_deadline`. Legacy parser/request errors use lowercase codes such as `xlsx_required`, `workbook_too_large`, `expected_sheet`, `invalid_headers`, `formula_cell`, `sheet_limit`, `column_limit`, `unreadable_workbook`. Preserve their different shape.

### 7.4 Planner limits and interpretation

Existing calendars, imported Fixed intervals and valid retained original Flexible slots are protected. Flexible originals are considered using stable deadline/ref ordering, not upload position. The import adapter tries two deterministic pending-task orderings, plus at most 24 permutation candidates for six or fewer pending tasks, and evaluates complete-task feasibility, allocation and actual productive-hour scores. This is a heuristic, not global optimization or a proof of impossibility.

Work hours, lunch/break configuration, buffer, rounding and minimum split chunk follow existing policy. The default search window is seven days, default rounding five minutes, split minimum 30 minutes and maximum work block 180 minutes; use the returned context and deployment configuration, not these defaults as UI guarantees. A short positive task is not invalid merely because it is below the split minimum. Original intervals can be checked beyond the search window, bounded to 3,660 days. Conflict enumeration is capped at 20,000 pairs and rejects over-limit input rather than returning a purported complete partial conflict list.

## 8. API 3 — Confirm

`POST /projects/import/plan`, authenticated application/json. Both successful forms return **201**. Do not mix payload formats or send Resolve-only fields to this operation.

### 8.1 Legacy confirmation

Required: `request_id` UUID and `projects`, `milestones`, `tasks` arrays. Project array length 1–20; milestone/task arrays at most 5,000 each. `PlanRow.source` required; other row fields default to empty strings and are business-validated. See complete request/response in section 5.1.

Legacy creates Project/Milestone/Task in one transaction with project-limit checks. It returns project IDs/names and milestone/task counts, no task ID list and no approved slot count. Never describe this result as scheduling success.

Existing exact legacy replay can return the prior result if all content-derived project IDs exist. Partial existence returns `partial_import`. IDs depend on payload contents as well as request ID: **do not claim legacy changed-payload reuse is rejected by a durable idempotency ledger**. Generate a new ID only for a deliberately new accepted operation; never use new IDs for uncertain retries.

### 8.2 Smart confirmation

Required: full `review` and UUID `request_id`. On this endpoint `schedule` defaults to **true**, `allow_unscheduled` defaults to false; explicitly send both. Extra top-level fields are forbidden. In particular do not send `edits`, `fill_missing`, or legacy arrays. A request containing `review` cannot silently fall through to legacy creation.

| Flags | Meaning / prerequisites |
|---|---|
| `schedule=true`, `allow_unscheduled=false` | Approve every proposed slot; every selected task must have complete valid accepted work, no manual-required outcome. |
| `schedule=true`, `allow_unscheduled=true` | Approve proposed work and allow tasks with **zero** accepted slots. Still rejects incomplete nonempty allocations and unresolved manual decisions. |
| `schedule=false`, `allow_unscheduled=true` | Create all selected data without any slots. Original Fixed intent requires explicit task conversion to valid Flexible unscheduled representation. Resolve is still required before confirmation. |
| `schedule=false`, `allow_unscheduled=false` | Rejected: explicit unscheduled consent required. |

The server verifies signature/ownership/expiry, requires `resolved=true`, checks the latest context, limits/domains/hierarchy and newly overdue outcomes, and validates **the original signed accepted intervals** against current time, release, deadline, work hours, breaks, buffers and protected/accepted intervals. It does not silently replace the accepted proposal with freshly recomputed times during Confirm.

The signed draft's `changes[].proposed_slots` is the complete accepted schedule. There is no additional accepted-slot-ID list, per-slot partial approval payload, or server-generated plan ID to substitute for the review. Reject/edit choices must go through supported Resolve edits first.

### 8.3 Transaction and persisted representation

- The AI creates new Project/Milestone/Task records and selected accepted ScheduleSlots in one session/transaction. Errors roll back that transaction; do not present a half-created result as success.
- New projects are Active, personal/non-default, with no client and AI document access off. Smart Start Date/deadline is preserved, including supported past dates; no existing project is merged/updated.
- Flexible task estimate remains the imported estimate and `AiEstimatedMinutes` is null. Tasks with slots become `Scheduled`; valid single-interval Fixed tasks receive `TaskType=Fixed`, `FixedStart/FixedEnd`, no K scaling. Tasks without slots remain Flexible/ToDo after any necessary explicit conversion.
- Slots are inserted as `Approved`, with actual work minutes, current applicable K for Flexible work, and an import approval explanation. No unrelated pending proposal is superseded; no existing task/slot/calendar event/focus session is moved or stopped.
- The SQL uses runtime `SHARE ROW EXCLUSIVE` table guards over calendar/context/quota sources, a two-second lock wait and a 15-second approved-operation timeout. These are coarse guards that can delay other users' writes. Insufficient DB privileges fail closed; the Frontend must not retry in a loop or claim concurrency guarantees were production-tested.
- Google sync, Core jobs/notifications and ScheduleChangeLog writes are not requested here. `Approved` means internal database calendar state; it is not proof that a Google event exists.

### 8.4 Result and uncertainty

`projects.length` is the created project count. `milestone_count`/`task_count` are explicit. `approved_slot_count` and `approved_slots` refer to real persisted IDs returned after successful transaction completion, not proposal counts. `unscheduled_task_refs` maps back to the reviewed task rows. `result_status` is `imported_with_schedule` if at least one slot was created, otherwise `imported_unscheduled`; it is not a new database Task status.

Warnings currently are:

| Warning | User-facing consequence |
|---|---|
| `GOOGLE_SYNC_NOT_REQUESTED` | Internal schedule imported; Google synchronization was not requested. |
| `ORIGINAL_SLOTS_NOT_PERSISTED` | A tasks-only import did not persist original/proposed intervals as execution history. |
| `CONFIRM_REPLAY_UNAVAILABLE` | Safe result replay is not supported; protect uncertain submissions. |

Smart creates a stable anchor project ID from user/request ID and checks it under a user lock. If that anchor already exists, an unexpired valid repeat returns `409 CONFIRM_REPLAY_UNAVAILABLE`; changed-payload reuse is also blocked while the anchor exists. It **does not** return the original result. If the review expires first, 404 can occur before the duplicate check. There is no durable result journal and deleting the anchor elsewhere weakens long-term duplicate detection.

On timeout/network loss, enter an **uncertain outcome** state. Keep the exact submitted payload/request ID in memory, disable new submission, and refresh the existing Project/Calendar read clients. If IDs are known, read those entities. If IDs are unknown, user/time/title matching can assist investigation but is not definitive proof; use established support/reconciliation rather than inventing a result lookup URL. Do not generate a new request ID, reupload and resubmit automatically. Even a later expired-draft response does not prove the earlier operation failed.

### 8.5 Complete illustrative Smart Confirm examples

Fake/fixed-clock examples only. A live `review` must come from the user's newest successful Resolve response, without changes or truncation. These examples intentionally do not contain a live access JWT or signing secret.

```json
{
  "review": {
    "draft": {
      "batch_id": "334e0d5e-c154-4d88-ba6b-00cfcec60682",
      "revision": 2,
      "expires_at": "2026-12-14T01:30:00Z",
      "timezone": "Asia/Ho_Chi_Minh",
      "server_now": "2026-12-14T01:00:00Z",
      "files": [
        {
          "file_id": "f7823a54a2588d5a1b1117c2-0",
          "filename": "Example project.xlsx",
          "content_hash": "f7823a54a2588d5a1b1117c28e7e8456e12ace547763c69454469ac02e754267",
          "rows": [
            {
              "ref": "f7823a54a2588d5a1b1117c2-0:Project:2",
              "kind": "project",
              "source": {
                "file_id": "f7823a54a2588d5a1b1117c2-0",
                "filename": "Example project.xlsx",
                "sheet": "Project",
                "row_number": 2,
                "column": null
              },
              "values": {
                "name": "Example project",
                "description": "Test",
                "start_date": "2026-12-01",
                "deadline": "2026-12-15"
              },
              "original": {
                "name": "Example project",
                "description": "Test",
                "start_date": "2026-12-01",
                "deadline": "2026-12-15"
              },
              "selected": true,
              "unscheduled": false,
              "convert_to_flexible": false,
              "cells": {
                "name": {
                  "file_id": "f7823a54a2588d5a1b1117c2-0",
                  "filename": "Example project.xlsx",
                  "sheet": "Project",
                  "row_number": 2,
                  "column": "B"
                },
                "description": {
                  "file_id": "f7823a54a2588d5a1b1117c2-0",
                  "filename": "Example project.xlsx",
                  "sheet": "Project",
                  "row_number": 3,
                  "column": "B"
                },
                "start_date": {
                  "file_id": "f7823a54a2588d5a1b1117c2-0",
                  "filename": "Example project.xlsx",
                  "sheet": "Project",
                  "row_number": 4,
                  "column": "B"
                },
                "deadline": {
                  "file_id": "f7823a54a2588d5a1b1117c2-0",
                  "filename": "Example project.xlsx",
                  "sheet": "Project",
                  "row_number": 5,
                  "column": "B"
                }
              }
            },
            {
              "ref": "f7823a54a2588d5a1b1117c2-0:Tasks:2",
              "kind": "task",
              "source": {
                "file_id": "f7823a54a2588d5a1b1117c2-0",
                "filename": "Example project.xlsx",
                "sheet": "Tasks",
                "row_number": 2,
                "column": null
              },
              "values": {
                "task_id": "T01",
                "milestone": "M1",
                "name": "Reviewed example task",
                "domain": "Coding",
                "duration_hours": "2",
                "deadline": "2026-12-15"
              },
              "original": {
                "task_id": "T01",
                "milestone": "M1",
                "name": "Code",
                "domain": "Coding",
                "duration_hours": "2",
                "deadline": "2026-12-15"
              },
              "selected": true,
              "unscheduled": false,
              "convert_to_flexible": false,
              "cells": {
                "task_id": {
                  "file_id": "f7823a54a2588d5a1b1117c2-0",
                  "filename": "Example project.xlsx",
                  "sheet": "Tasks",
                  "row_number": 2,
                  "column": "A"
                },
                "milestone": {
                  "file_id": "f7823a54a2588d5a1b1117c2-0",
                  "filename": "Example project.xlsx",
                  "sheet": "Tasks",
                  "row_number": 2,
                  "column": "B"
                },
                "name": {
                  "file_id": "f7823a54a2588d5a1b1117c2-0",
                  "filename": "Example project.xlsx",
                  "sheet": "Tasks",
                  "row_number": 2,
                  "column": "C"
                },
                "domain": {
                  "file_id": "f7823a54a2588d5a1b1117c2-0",
                  "filename": "Example project.xlsx",
                  "sheet": "Tasks",
                  "row_number": 2,
                  "column": "D"
                },
                "duration_hours": {
                  "file_id": "f7823a54a2588d5a1b1117c2-0",
                  "filename": "Example project.xlsx",
                  "sheet": "Tasks",
                  "row_number": 2,
                  "column": "E"
                },
                "deadline": {
                  "file_id": "f7823a54a2588d5a1b1117c2-0",
                  "filename": "Example project.xlsx",
                  "sheet": "Tasks",
                  "row_number": 2,
                  "column": "F"
                }
              }
            }
          ],
          "error": null,
          "selected": true,
          "create_new": false
        }
      ],
      "domains": [
        "Coding"
      ],
      "projects_left": 10,
      "issues": [],
      "conflicts": [],
      "changes": [
        {
          "id": "change:f7823a54a2588d5a1b1117c2-0:Tasks:2",
          "task_ref": "f7823a54a2588d5a1b1117c2-0:Tasks:2",
          "action": "ADD",
          "original_slots": [],
          "proposed_slots": [
            {
              "ref": "proposal:f7823a54a2588d5a1b1117c2-0:Tasks:2:0",
              "task_ref": "f7823a54a2588d5a1b1117c2-0:Tasks:2",
              "file_id": "f7823a54a2588d5a1b1117c2-0",
              "start": "2026-12-14T08:00:00+07:00",
              "end": "2026-12-14T10:00:00+07:00",
              "slot_type": "Flexible",
              "source": {
                "file_id": "f7823a54a2588d5a1b1117c2-0",
                "filename": "Example project.xlsx",
                "sheet": "Tasks",
                "row_number": 2,
                "column": null
              },
              "flags": []
            }
          ],
          "reason_codes": [
            "RESCHEDULE_FLEXIBLE"
          ],
          "estimated_minutes": 120,
          "required_minutes": 120,
          "allocated_minutes": 120,
          "missing_minutes": 0
        }
      ],
      "context_version": "b2c76619c936aa4802df46d88b11d16576823c0df04da8fdd0b3ec7c047af59e",
      "resolved": true,
      "existing_intervals": [],
      "calendar_context": {
        "day_start": "08:00:00",
        "day_end": "17:00:00",
        "works_on_weekend": "false",
        "buffer_minutes": "0",
        "search_end": "2026-12-21T01:00:00+00:00",
        "breaks": "12:00:00-13:00:00"
      },
      "summary": {
        "selected_projects": 1,
        "selected_tasks": 1,
        "selected_slots": 0,
        "conflict_pairs": 0,
        "required_minutes": 120,
        "allocated_minutes": 120,
        "missing_minutes": 0
      },
      "normalized_projects": [
        {
          "project_ref": "f7823a54a2588d5a1b1117c2-0:Project:2",
          "start_date": "2026-12-01",
          "deadline": "2026-12-15"
        }
      ],
      "normalized_tasks": [
        {
          "task_ref": "f7823a54a2588d5a1b1117c2-0:Tasks:2",
          "project_ref": "f7823a54a2588d5a1b1117c2-0:Project:2",
          "effective_deadline": "2026-12-15T23:59:00+07:00",
          "milestone_deadline": "2026-12-15",
          "release": "2026-12-14T01:00:00+00:00",
          "estimated_minutes": "120",
          "overdue": "false"
        }
      ],
      "capabilities": {
        "tasks_only_confirm": true,
        "scheduled_confirm": true,
        "safe_confirm_replay": false,
        "durable_resume": false
      }
    },
    "token": "90ec14e7e0d4da3181ce71b4b33cc1f13d61c21d17f17eca2fb296c6c23e080b"
  },
  "request_id": "00000000-0000-0000-0000-0000000001f5",
  "schedule": true,
  "allow_unscheduled": false
}
```

```json
{
  "projects": [
    {
      "project_ref": "f7823a54a2588d5a1b1117c2-0:Project:2",
      "project_id": "e19bec5f-2749-5907-ada8-8a35e54da59e"
    }
  ],
  "tasks": [
    {
      "task_ref": "f7823a54a2588d5a1b1117c2-0:Tasks:2",
      "task_id": "b9d9afc3-b94a-4b29-be10-c84df4e3b2d9"
    }
  ],
  "milestone_count": 1,
  "task_count": 1,
  "approved_slot_count": 1,
  "result_status": "imported_with_schedule",
  "safe_confirm_replay": false,
  "warnings": [
    "GOOGLE_SYNC_NOT_REQUESTED",
    "CONFIRM_REPLAY_UNAVAILABLE"
  ],
  "approved_slots": [
    {
      "slot_ref": "proposal:f7823a54a2588d5a1b1117c2-0:Tasks:2:0",
      "slot_id": "547fd17b-b585-52c6-b5c1-ae7dddce3935",
      "task_id": "b9d9afc3-b94a-4b29-be10-c84df4e3b2d9",
      "start": "2026-12-14T08:00:00+07:00",
      "end": "2026-12-14T10:00:00+07:00",
      "status": "Approved"
    }
  ],
  "unscheduled_task_refs": []
}
```

## 9. Business rules and Frontend behavior

BR rules below apply to the Smart v2 branch unless explicitly qualified. Preserve legacy behavior rather than silently applying incompatible v2 semantics to old payloads.

| Rule | Implemented behavior and Frontend instruction |
|---|---|
| BR01 | Exactly one Project in a v2 workbook; reject extra sections/keys. Legacy multi-project workbooks remain compatible. |
| BR02 | Upload multiple XLSX files in repeated `files` fields; show/remove each filename. |
| BR03 | Project/Tasks required, Schedule optional/empty. Do not require scheduling just to parse task data. |
| BR04 | Task can have no slot. User may request filling or explicitly import it unscheduled. |
| BR05 | Flexible task can have multiple slots; render one task with multiple interval rows and a single estimate. Fixed restrictions remain. |
| BR06 | Resolve loads current user context over original future intervals and the planning horizon. FE must not substitute cached calendar availability as authoritative. |
| BR07 | Show system/import conflict pairs and locked existing intervals. |
| BR08 | Show internal same-file pairs with sheet/row refs. |
| BR09 | Show cross-file pairs with both project labels. |
| BR10 | Original conflicts are enumerated before recommendations; preserve before/after display. Eligible future originals are used; invalid historical time is diagnosed separately. |
| BR11 | Existing system schedules are never automatically moved. |
| BR12 | Imported Fixed intervals are never automatically moved; require explicit supported user decisions. |
| BR13 | Flexible replacements respect actual user context and policy; FE does not generate schedules. |
| BR14 | Stable global planning heuristics, not upload priority. No new persistent priority field or explicit priority edit exists. |
| BR15 | Supported tasks may be imported without a schedule through explicit choices; incomplete nonempty allocations do not become approved partial schedules. |
| BR16 | Require review of the latest proposal and explicit final confirmation before any persistence. |
| BR17 | Confirm revalidates context/time/permissions/limits under database guards; 409 requires new review, not automatic confirmation of new times. |
| BR18 | Running personal/group Focus Sessions protect availability; no stop/alter timer action in this feature. |
| BR19 | Overdue Project or effective Task deadline remains visible with warnings and no schedule. Offer supported unscheduled import, deadline edits or exclusion. Overdue parent blocks scheduling descendants. |
| BR20 | Past/partly elapsed Flexible interval with valid deadlines is proposed again in the future for its full planned duration; do not count elapsed minutes as work. |
| BR21 | Past/partly elapsed Fixed requires future-time edit, explicit Flexible conversion or removal plus valid unscheduled conversion. Extending deadline alone is not conversion. |
| BR22 | Past Start Date is valid and preserved if hierarchy is valid. Planning starts at max(now, project start), not the past date. |

Deadline comparison is strictly `< now`; equality alone is not overdue, but cannot fit positive future work. Accepted `start==now` and `end==deadline` are temporal boundaries, not immunity to time advancing before Confirm. Date/time comparisons are instants in the server-selected timezone, never UTC date-string comparisons in the browser. For an overdue project with no Start Date, defaulting to today would violate Start Date <= Deadline; require a valid explicit start or edit/exclude. The service does not invent Done status, FocusSessions or historical actual duration.

## 10. Upgrade the existing UI workflow

Use six logical steps within the existing modal/page. They need not be six new routes. Keep existing navigation and backward-compatible labels, adding contextual controls only where supported.

| Step | Responsibilities, loading/empty/error states |
|---|---|
| 1 — Upload | Download existing template assets through the application's supported mechanism; expose v2 alongside legacy with clear labels. Show one/multiple XLSX selection, filenames/sizes, remove action and configured size/count checks. Disable Preview while empty/uploading. No duplicate menu entry. |
| 2 — Data preview | Discriminate response mode. Legacy keeps existing row editor/confirm flow. Smart groups workbook -> project -> milestone -> tasks -> source slots. Show selection, original/current values, inherited deadlines, active domains, source links and file errors. Queue edits separately. |
| 3 — Detect/resolve | Call Resolve after edits, render the three original conflict categories and locked context. Show pair counts versus task counts. Provide supported source-row corrections, conversion and exclusion. Retain draft if a request fails. |
| 4 — Review schedule | Calendar plus accessible table using existing components. Before/after, reasons, full dates/timezone, required versus estimate versus allocation, split intervals and manual-required states. Re-resolve after every accepted edit/choice; no silent estimate/deadline changes. |
| 5 — Confirm | Explicit user action, stable UUID, one request in flight. Display projects/tasks/slots/unscheduled totals and consent for zero-slot tasks. Submit only correct payload. No optimistic database calendar events. |
| 6 — Result | Show actual counts, IDs, approved intervals, unscheduled refs and warnings. Link through existing routes, refresh actual Project/Milestone/Task/Calendar clients/caches. Excluded entities were not failures or writes; actual failure does not come with fabricated success IDs. |

### 10.1 Recommended responsibilities, without invented file names

- Existing import container: mode discrimination, lifetime of full review, generation counter, queued edits, fill/unscheduled preferences, request ID and transitions.
- Existing upload component: browser File objects and removal before upload; replace the draft on reupload. Adding new workbooks to an existing signed draft through edits is unsupported.
- Data table/tree: derived view model, grouped milestone/task rows and cell-level edits. Never two-way-bind an input directly to the signed object.
- Conflict/review view: source lookup, locked system intervals, original/proposed calendars and accessible non-calendar table.
- Confirmation/result view: explicit acceptance, immutable submission snapshot, pending/uncertain state, actual result and existing read/cache refresh.
- One existing-client-backed import service: only the three allowed URL constants; typed errors, request cancellation and no new auth handling.

Use existing validation, translations, toast/inline-error patterns and focus management. Provide keyboard-accessible controls, labels for file pickers, a first-error focus target and status text/icons in addition to color. Use scrollable tables/accordions and a list view on narrow screens; do not require a new calendar library. Escape filenames, names and server messages; render no raw HTML or SQL/stack traces.

Use existing pagination/virtualization, search and workbook filters for large batches. Filtering/paging affects only the derived display model; never truncate rows or diagnostics in the saved/sent signed review.

### 10.2 State transitions

```mermaid
stateDiagram-v2
    [*] --> Selecting
    Selecting --> Uploading: Preview
    Uploading --> Selecting: request or file failure
    Uploading --> LegacyPreview: rows response
    Uploading --> SmartPreview: draft and token response
    LegacyPreview --> Confirming: accepted legacy rows
    SmartPreview --> Resolving: valid edits and choices
    Resolving --> SmartPreview: correctable request error
    Resolving --> Reviewing: newest successful review
    Reviewing --> Resolving: edit or context refresh
    Reviewing --> Expired: expiry
    Reviewing --> Confirming: explicit acceptance
    Confirming --> Result: 201
    Confirming --> Reviewing: rejected before commit, needs review
    Confirming --> Uncertain: timeout or network loss
    Uncertain --> Result: existing reads establish success
    Uncertain --> Uncertain: outcome not established
    Expired --> Selecting: reupload and resolve
    Result --> [*]
```

Do not route every failure automatically to Reviewing: invalid/expired signatures require restarting, authentication requires existing login behavior, and uncertain writes must remain protected. For unexpected server errors during Confirm, use uncertainty/reconciliation rather than assuming a rollback was observed.

```mermaid
sequenceDiagram
    actor User
    participant UI as Existing Excel Import UI
    participant AI as AI Service
    participant DB as Existing Database
    User->>UI: Choose workbook(s)
    UI->>AI: POST /projects/import/plan/preview (FormData)
    AI-->>UI: ExcelPreview OR full signed BatchReview
    alt Smart review
        User->>UI: Edit/select/request schedule
        UI->>AI: POST /projects/import/plan/resolve (review, edits, fill_missing)
        AI->>DB: Read current context only
        AI-->>UI: New complete signed review and proposals
        User->>UI: Review and explicitly confirm
        UI->>AI: POST /projects/import/plan (review, UUID, flags)
        AI->>DB: Guard, revalidate, persist entities and Approved slots atomically
        DB-->>AI: Commit or reject/rollback
        AI-->>UI: 201 result OR error requiring action
    else Legacy preview
        User->>UI: Review legacy rows
        UI->>AI: POST /projects/import/plan (UUID and three row arrays)
        AI->>DB: Create legacy entities without slots
        AI-->>UI: 201 SavedExcelPlan OR validation/limit error
    end
    UI->>UI: Refresh existing Project/Calendar reads after established success
```

## 11. Frontend state, API adapter and validation examples

### 11.1 Preserve the signed review

Keep `latestReview: BatchReview | null` in memory; keep form drafts/pending `ResolveEdit[]`, fill preference and unscheduled consent **outside** it. Preserve strings exactly, including ISO offsets and fractional seconds. Do not deserialize timestamps to Date inside the saved object, add client-only properties, sort/mutate its arrays in place, remove diagnostic fields, cast normalized strings to numbers/booleans in place, or omit fields that look redundant.

Replace the complete review only after a successful **current** Resolve. A returned revision increases, but the server has no cross-tab latest-revision journal; the client must prevent stale asynchronous responses. Invalidate confirmation immediately on local edits, selection changes, fill preference changes or upload changes, even before a Resolve request starts. Queue edits until successfully applied. When a Resolve is aborted/uncertain, retain a coherent previous review and explicit queued edits; do not merge two server drafts.

Use `expires_at` for a visible expiry timer, adjusted using `server_now` if needed. Browser clocks are not the server's authority. Resolve does not extend the original Preview expiry. After expiration, reupload and resolve again; do not change `expires_at` locally. If user navigation/refresh discards state, warn using existing unsaved-work behavior. There is no server draft recovery endpoint.

### 11.2 Adapter using the existing authenticated transport

The transport below is an interface boundary for the project's existing client, **not** a request to build another HTTP/auth stack. Adapt its cancellation/error conventions and configured AI URL. For FormData it must omit JSON Content-Type and preserve browser boundary generation.

```ts
interface ExistingAITransport {
  post<T>(path: string, body: unknown, options?: { signal?: AbortSignal }): Promise<T>;
}
const PLAN_IMPORT = {
  preview: "/projects/import/plan/preview",
  resolve: "/projects/import/plan/resolve",
  confirm: "/projects/import/plan",
} as const;

function createExcelImportAdapter(client: ExistingAITransport) {
  return {
    preview(files: File[], signal?: AbortSignal): Promise<PreviewResponse> {
      return client.post(PLAN_IMPORT.preview, formForImport(files), { signal });
    },
    resolve(request: ResolveRequest, signal?: AbortSignal): Promise<BatchReview> {
      return client.post(PLAN_IMPORT.resolve, request, { signal });
    },
    confirm(request: ConfirmRequest): Promise<ConfirmResponse> {
      return client.post(PLAN_IMPORT.confirm, request);
    },
  };
}

// Serialize complete reviews with the existing JSON client. Do not pick a subset.
const resolveRequest: ResolveRequest = {
  review: latestReview,
  edits: queuedEdits,
  fill_missing: fillPreference,
};
const smartConfirmation: SmartConfirmRequest = {
  review: latestReview,
  request_id: crypto.randomUUID(),
  schedule: true,
  allow_unscheduled: explicitUnscheduledConsent,
};
// Freeze this accepted request ID/payload for the duration and uncertainty of this
// submission; do not call randomUUID again inside a retry interceptor.
```

The variables in this integration snippet come from the existing feature state. They are not literal JSON placeholders to paste into Swagger. Complete wire JSON examples are in sections 5, 6 and 8.

### 11.3 Prevent stale responses

```ts
let requestGeneration = 0;
let activeResolve: AbortController | null = null;
// invalidateReview must also run as soon as local form/selection changes occur.
async function resolveLatest(
  request: ResolveRequest,
  adapter: ReturnType<typeof createExcelImportAdapter>,
  apply: (review: BatchReview) => void,
) {
  const generation = ++requestGeneration;
  activeResolve?.abort();
  const controller = new AbortController();
  activeResolve = controller;
  const response = await adapter.resolve(request, controller.signal);
  if (generation !== requestGeneration || controller.signal.aborted) return;
  apply(response); // replace complete draft AND token, then mark reviewed state
}
```

Use the project's established async state/query layer to integrate this pattern. Handle cancellation/rejection in the caller; it is not an import error toast on every keystroke. Abort Preview/Resolve when appropriate. Do not treat aborting Confirm as proof the server did not commit.

### 11.4 Confirmation enable/disable conditions

Disable Smart scheduled confirmation while uploading/resolving/confirming, with pending local edits, without a successful current review, with expired draft, missing consent, no selected valid projects, data-blocking issues, unsupported Fixed decisions, any `MANUAL_REQUIRED`, or any task that has nonempty proposed slots whose allocated total is not exactly its required minutes. Also block when a selected task has zero proposed slots and `allow_unscheduled` has not explicitly been accepted. Treat `safe_confirm_replay=false` as authoritative during uncertainty.

Do not simply require `conflicts.length===0`: those describe originals. Do not blindly block every historical schedule diagnostic after a valid replacement: inspect current changes and unresolved source/Fixed decisions. Do not blindly allow everything with `allow_unscheduled=true` either. Fix/remove invalid source slots through supported edits, or deliberately mark affected tasks unscheduled, then Resolve. The server performs the final temporal/context validation and may still reject.

For tasks-only confirmation, require a resolved, current signed review, no data-blocking errors, explicit tasks-only consent and any required original Fixed conversion. Do not accidentally send `schedule=false` because a checkbox default was lost.

### 11.5 Date/time and derived display model

Use `Intl.DateTimeFormat` with `review.draft.timezone` for all timestamp intervals. Show full local date/year and 24-hour times. Keep date-only strings as calendar dates; do not use UTC parsing that shifts their day. Label the timezone and source of inherited deadlines. Original Excel date/time text, normalized effective deadlines and proposed intervals are different display concepts.

For derived views only, use `Number(task.estimated_minutes)` on normalized numeric strings and `task.overdue === "true"`. JavaScript `Boolean("false")` is true and is incorrect here. `calendar_context.works_on_weekend` is also a string. Never write conversions back into the signed object. Estimate/K-related messages must use actual server requirements; no invented K score or efficiency percentage.

## 12. Error handling reference

The API has two main error shapes and a legacy variation. Normalize them in the existing adapter without discarding useful source details.

```json
{"detail":{"code":"STALE_CONTEXT","issues":[]}}
```

```json
{"detail":[{"type":"missing","loc":["body","ApprovedReviewBody","request_id"],"msg":"Field required"}]}
```

```json
{"detail":{"code":"invalid_plan","issues":[{"source":"Tasks!2","field":"domain","code":"unknown_domain"}]}}
```

Framework validation can include branch-specific paths from the legacy/Smart union. A legacy-branch message does not mean a Smart request should include legacy arrays; inspect the Smart branch errors too. `detail` may also be a string. Show safe user-facing text; never log the full request/review/JWT when reporting a failure.

| HTTP/code | Frontend action |
|---|---|
| 401 | Use existing authentication flow. Preserve in-memory work only per existing policy; resuming after identity changes requires a new user-owned review. |
| 404 `INVALID_OR_EXPIRED_DRAFT` | Explain invalid/expired/other-user draft; restart Preview/Resolve. Never adjust expiry or strip fields. After uncertain Confirm, still reconcile outcome. |
| 404 `USER_NOT_FOUND` / legacy User not found | Account unavailable; existing account/session handling. |
| 409 `STALE_CONTEXT` | Keep supported form choices; Resolve against current context, display differences and require explicit review again. Expired token requires restart. Never auto-confirm new slots. |
| 409 `PROJECT_LIMIT` path / `INVALID_BATCH` containing a PROJECT_LIMIT issue / legacy `project_limit` | Explain allowance, deselect projects, Resolve. A changed allowance can surface as STALE_CONTEXT first because it is part of context hashing. |
| 409 `APPROVAL_CONCURRENT_WRITE` | Lock contention/deadlock/serialization rejection; ask user to refresh/resolve/review and confirm deliberately. No background retry loop. |
| 409 `CONFIRM_REPLAY_UNAVAILABLE` | Same Smart request anchor exists; verify existing results. Do not mint another request ID automatically. |
| 409 `REVIEW_REQUIRED` | Preview alone cannot confirm Smart; Resolve first. |
| 409 `NO_ACTIVE_PLAN` | Resolve context lacks an active subscription; existing subscription/support flow. Do not bypass the gate. |
| 409 legacy `partial_import` | Existing IDs only partly present; manual reconciliation, no destructive cleanup or blind retry. |
| 413 `REQUEST_SIZE_LIMIT`, `BATCH_SIZE_LIMIT` | Reduce upload/payload size and reupload if necessary. |
| 422 `FILE_REQUIRED`, `INVALID_FILE_UPLOAD`, `SINGLE_FILE_FIELD_REQUIRED`, `USE_FILE_OR_FILES` | Upload actual File objects with exactly one field convention. Do not send text placeholders or both populated aliases. |
| 422 `xlsx_required`, `workbook_too_large` | Single-upload validation; choose XLSX within limits. |
| 422 `FILE_COUNT_LIMIT`, `BATCH_ROW_LIMIT`, `CONFLICT_LIMIT`, `CALENDAR_RANGE_LIMIT`, `DRAFT_SIZE_LIMIT` | Reduce selected files/rows/range or restart with smaller input. |
| 422 `NO_VALID_WORKBOOK` | Nothing structurally valid; fix/reupload. File issue details may be attached. |
| 422 `INVALID_EDIT`, `UNKNOWN_EDIT_REF` | Only existing file/row refs and whitelisted fields/types allowed. Do not target generated proposal IDs or arbitrary properties. |
| 422 `EMPTY_SELECTION` | At least one selected project is needed. |
| 422 `INVALID_BATCH` | Show attached data issues and fix/exclude before Resolve/Confirm. |
| 422 `INVALID_ACCEPTED_SCHEDULE` | Show nested schedule issues, including incomplete allocation/manual decisions; fix through Resolve. |
| 422 `EXPLICIT_UNSCHEDULED_REQUIRED` | Tasks-only needs explicit consent; scheduled zero-slot tasks also require consent, potentially nested under invalid accepted schedule. |
| 422 `EXPLICIT_FIXED_CONVERSION_REQUIRED` | Original Fixed intent cannot silently become Flexible/ToDo; convert explicitly and Resolve. |
| 422 framework validation | Wrong JSON, `review:null`, missing UUID, text multipart file, extra `edits/fill_missing` on Confirm, mixed legacy/Smart payloads. Correct request construction. |
| 503 `IMPORT_SIGNING_KEY_REQUIRED` | Server configuration missing, too short or reusing JWT secret. Show service unavailable/support message. Never ask the browser user to provide a signing secret. |
| 503 `IMPORT_DEPENDENCY_UNAVAILABLE` | DB/network/operation unavailable or timed out. Preview/Resolve can be retried deliberately; Confirm uncertainty requires reconciliation. |
| Unexpected 5xx/non-JSON/network error | Existing generic error UX. For Confirm, protect against duplicates and reconcile; do not invent a successful rollback observation. |

Not every parser failure or unforeseen exception is converted to one of these friendly codes. Unknown codes/statuses must fail safely with a generic message and preserve draft state when possible. This document does not promise production integration was exercised.

## 13. Local setup and manual API testing

### 13.1 AI Service startup

Run from the AI repository with Python >=3.12 and the pinned lockfile. Use a development database/test user. This repository's lifespan starts a memory scan; do not point a manual integration exercise at an unapproved production database.

```powershell
cd D:\Capstone\METANOIA_AI\AI
$env:UV_PROJECT_ENVIRONMENT = Join-Path $env:TEMP 'metanoia-ai-import-venv'
uv sync --frozen --python 3.12
uv run --frozen uvicorn metanoia_ai.api.main:app --host 127.0.0.1 --port 8000 --reload
```

Configure the server `.env` locally, never commit values:

| Variable | Requirement |
|---|---|
| `DATABASE_URL` | Existing PostgreSQL/Supabase development URL; URL-encode password special characters |
| `JWT_SECRET`, `JWT_ISSUER`, `JWT_AUDIENCE` | Match actual Core-issued JWT configuration; example issuer/audience in `.env.example` are METANOIA / METANOIA.Client |
| `BACKEND_BASE_URL` | Existing valid http(s) Backend URL required by Settings; not the Frontend AI URL |
| `IMPORT_DRAFT_SIGNING_KEY` | Independent random server secret, at least 32 UTF-8 bytes, different from JWT_SECRET |
| `IMPORT_DRAFT_TTL_MINUTES` | Default 30, configurable 1–120; restart when changing settings |
| Scheduling settings | Existing `SCHEDULE_WINDOW_DAYS`, rounding/minimum chunk/max block, lunch and K defaults; actual user work hours/buffer come from existing context |

No Gemini/LLM key is required for deterministic Excel import. The DB role needs the existing import INSERT permissions plus authorized new-task UPDATE, ScheduleSlot INSERT and runtime table-lock privileges for approval. The Frontend cannot grant those permissions or fix server secrets.

Get a real development JWT through the existing login. Verify the service/authorization using the existing local health/me checks if needed, then use Swagger at `http://127.0.0.1:8000/docs`. Swagger Authorize expects the access token for its Bearer scheme. Do not paste JWTs, signing secrets or live reviews into shared documentation/test fixtures.

Fixture assets: `demo/files/import-batch/METANOIA_Import_v2.xlsx`, `Project_A.xlsx`, `Project_B.xlsx`, `Project_C.xlsx`. The JSON contract fixture in the same directory uses fake repositories/signing data and is not a live request. Legacy assets follow the existing feature/template; backend legacy parser tests also construct valid in-memory workbooks.

Regenerate v2 demo files with a suitable future working day and an actual active domain name:

```powershell
uv run --frozen python scripts/generate_import_batch_fixtures.py --base-date 2026-12-14 --domain Coding
```

The bundled date is an example, not a rolling future guarantee. Choose new dates if needed. The generator writes local fixture workbooks only; it does not seed a database. For conflict fixtures, create any existing meeting through the established UI/API, not SQL.

### 13.2 Swagger steps using only the selected import operations

1. Authorize and open `POST /projects/import/plan/preview`. Its current Swagger form exposes only `files`. Reset stale form state after a server restart/hard refresh if an older `file` field remains.
2. Choose one v2 workbook or A/B/C once each. Execute. Expect a response with `draft` and `token`; a legacy workbook instead produces `rows`. Do not submit an extra `file=string` or a file path as text.
3. For Smart, copy the entire Preview response into the `review` property of the Resolve request; add `edits: []` and `fill_missing: true` when complete scheduling is wanted. Use the complete live JSON, not an illustrative token or ellipsis from this document.
4. Execute `POST /projects/import/plan/resolve`. Read its response: original `conflicts`, proposed `changes`, `issues`, summary, timezone, expiry. Its root is `{draft, token}`. A request root `{review, edits, fill_missing}` is not the response to copy to Confirm.
5. Make supported edits through another Resolve with the newest review. For example, change a task's `duration_hours` using that task row's ref. Resolve again and review the changed allocation. Do not edit signed fields in place.
6. Open `POST /projects/import/plan`. Choose the Smart request alternative and send only `review`, a newly generated accepted-operation UUID `request_id`, explicit `schedule: true`, `allow_unscheduled: false` (or deliberate zero-slot consent). Put the **entire Resolve response object** inside `review`, not null or a quoted string. Do not include `edits`, `fill_missing` or legacy arrays.
7. Execute only after user review: this writes the development database. Expect 201, actual IDs and `approved_slots[].status=Approved` if work was scheduled. Read back through the established Project/Calendar views; do not stop at a toast.
8. For a legacy Preview, use the legacy Confirm payload with the edited three arrays and UUID. It creates entities without slots and retains the old result shape. Do not call Resolve with a legacy preview lacking a signed review.

The executable request **construction** is illustrated by the TypeScript adapter: `review` is the saved server object. JSON examples in this document are deliberately fake and structurally complete. There is no instruction to submit the fake review to a running service or copy a placeholder into a JSON property.

### 13.3 Postman steps

Use the same three URLs with the configured AI base URL and the same test-user Bearer token. For Preview, Body -> form-data, repeat the `files` key and set **each row's type to File**; select actual workbooks. Do not manually set Content-Type. To test an old client, use a single File row named `file` instead, never both conventions together.

For Resolve and Confirm, choose Body -> raw -> JSON. Populate their JSON using the latest actual response and the exact shapes above. Keep reviews/JWTs in local, unsynced test state; do not export live credentials or personal workbook content in a shared Postman collection. Review before sending Confirm. Save only sanitized observations/counts for the handover; do not treat the fake JSON examples as test authentication.

## 14. Manual/Frontend test matrix and acceptance criteria

These are required scenarios and expected behavior, not claims of completed browser or live-DB execution. Run on isolated development data and preserve existing user schedules. Use existing cleanup UI/services only for entities created by the exercise; no migrations, reset or SQL cleanup.

| # | Scenario and steps | Expected result / acceptance |
|---|---|---|
| 1 | Upload a valid legacy workbook as singular `file`, then as one `files`; review/edit and legacy Confirm. | Legacy `rows` response both times; correct entity counts/IDs, no slots; existing UX still works. Use separate intentional imports/IDs, not accidental retries. |
| 2 | Upload one v2 workbook with optional/empty Schedule. | Signed Preview, one project; false leaves no-slot tasks available for unscheduled choice; true attempts full scheduling. |
| 3 | Upload A/B/C once each via repeated `files`; remove a file before upload. | Selected filenames/counts correct, three projects/four tasks when all included; no `file=string`; selected removal honored. |
| 4 | Create an existing meeting on D 08–10, then Resolve A/B/C. | System conflict pairs identify protected meeting overlaps; existing meeting unchanged. |
| 5 | Resolve A with its two overlapping original intervals. | One internal pair for A; original overlap shown before any suggested move. |
| 6 | Resolve A/B/C together, then in a different upload order. | Three cross-file pairs for documented originals; stable identities/feasibility, no first-file priority claim. |
| 7 | Set a policy test where 120 estimated/imported minutes require 150; Resolve false then true. | Original estimate stays 120; mismatch warning; incomplete allocation cannot approve. With available capacity true allocates 150. Do not assume live K equals the fixture's test K. |
| 8 | Fixed versus system and Fixed versus Fixed; separately a valid single Fixed interval and Flexible conflicts. | Fixed conflicts require explicit decision, Flexible may move. Valid single Fixed can persist with correct type/times; mixed/multiple Fixed for one task is unsupported. |
| 9 | Overdue Project, then overdue effective Task within a valid Project. | Warnings visible, no proposal for affected work; edit hierarchy, exclude or explicitly import unscheduled. Valid past start required for overdue project creation. |
| 10 | Past/partly elapsed Flexible slot with valid deadlines. | Future recommendation preserves full planned work; no historical completion or elapsed-work synthesis. |
| 11 | Past/partly elapsed Fixed slot; try new time, conversion, then removal/unscheduled in separate exercises. | No auto move. Supported future Fixed works; conversion requires task decision. Removal alone cannot silently create Flexible from original Fixed intent. |
| 12 | Past Project Start Date and future deadline. | No warning solely for start; preserve start in persisted project; planning starts no earlier than current time. |
| 13 | Start a personal/group Focus Session through established UI and Resolve. | Protected busy interval/uncertain-end warning; no timer stop or mutation; scheduled proposals deferred while required. |
| 14 | More work than available capacity; separately deadline beyond bounded search window. | Missing minutes and correct insufficiency/horizon distinction. No estimate shrink, false global infeasibility claim or implicit partial approval. |
| 15 | Change names, domain, duration, dates, milestone grouping, slot selection/time and task/file selection using edits. | New review replaces both draft/token; originals preserved; cascading effective selection; unsupported fields/proposal refs rejected. |
| 16 | Resolve a complete valid schedule, explicitly confirm through `/projects/import/plan`. | 201, real Project/Task/slot IDs, milestone count, `Approved` slots, Scheduled tasks, read-back matches accepted intervals. No optimistic success before response. |
| 17 | Mark one task unscheduled and Resolve; compare mixed scheduling with tasks-only flags. | Explicit zero-slot consent required; mixed result lists unscheduled refs; tasks-only creates no slots. Partial nonempty work still rejected; Fixed conversion enforced. |
| 18 | Wait past `expires_at`, then Resolve/Confirm; test identity change/signature tampering in a test environment. | 404 invalid/expired/other-user draft; restart; no editing expiry or assuming it is renewed by Resolve. |
| 19 | After review, add a calendar event in another tab or let a proposed start become past; Confirm. | 409, no hidden replacement/automatic confirmation. Refresh/resolve and require new review. |
| 20 | Double-click Confirm, repeat same valid Smart request ID, test network timeout/connection loss. | One request in flight; no duplicate successful creation from replay; 409 when anchor exists, uncertainty retained after timeout, no automatic new-ID retry. Real concurrency requires separate live DB verification. |
| 21 | After established success, navigate/read existing Project and Calendar views. | Actual IDs/counts/approved time intervals visible; cache refresh uses existing clients, Google warning retained, no fabricated milestone ID links. |
| 22 | Regress existing Import UI: cancel/back, responsive/keyboard flow, legacy formats, auth/limits and errors. | Same entry/modal/navigation, no new duplicate feature, no unrelated screen changes. 401/413/422/503 and stale async response handling preserve coherent state. |

For the bundled A/B/C originals and the matching D meeting, expect **system=2, internal=1, cross=3, total=6 original pairs**. Without the meeting the imported-only fixture has four pairs. For an isolated Free/K=1 scenario with 08–17 work hours, lunch 12–13, no additional busy time and frozen planning start D 08:00, a feasible allocation totals eight work hours over D/D+1. Different live K, work hours, buffer, current date, existing calendar and productive scores can change allocation and slot count. Assert constraints and totals under the actual test policy, not one arbitrary winning project or time order.

Frontend automated coverage should exercise the discriminated response union, FormData without empty fields, edit-to-Resolve construction, token preservation, stale response suppression, expiry, source issue rendering, manual Fixed actions, consent/partial gating, mixed payload rejection, one-submit behavior, uncertain outcomes and cache refresh. Use the existing mock server/test tools. Add real browser/DB read-back tests only with approved development infrastructure; mocked responses do not prove production persistence.

## 15. Backend evidence, checks and known integration blockers

Relevant existing automated test modules:

- `tests/unit/api/test_excel_plan_api.py`: legacy uploads/confirmation, including singular and plural upload compatibility.
- `tests/unit/api/test_excel_plan_approval_api.py`: existing endpoint Smart round trip, stale context, unscheduled mode, mixed payload rejection, one-picker OpenAPI, three files and upload validation.
- `tests/unit/api/test_import_batch_api.py`: shared DTO/handler behavior and error handling; this is implementation evidence, not another Frontend adapter to add.
- `tests/unit/application/test_import_excel_plan.py`, `test_import_batch_confirm.py`, `test_import_batch_approval.py`: legacy persistence, read-only review, signatures, selections, rollback, exact accepted slots, Fixed/K, stale time, guard acquisition, mixed unscheduled outcomes and repeat protection.
- `tests/unit/domain/test_import_temporal_rules.py`, `test_import_schedule_resolution.py`: temporal precedence, original conflict groups, buffers/work hours/lunch, capacity, horizons and policy sizing.
- `tests/unit/infrastructure/files/test_batch_excel_parser.py`, `tests/unit/infrastructure/test_import_batch_context.py`, `test_excel_plan_approval_repository.py`: bounds/parser, protected sources and SQL ownership/guard behavior using test doubles.

Existing reports recorded 2,782 backend tests passing before the later upload-form refinements. That historical count is not a new complete-suite execution claim for this documentation task. Current validation performed for this document is listed in the final verification note below. No production database, actual Core concurrency, browser integration, Google sync or Frontend build has been established by those unit tests.

| Limitation/blocker | Integration instruction |
|---|---|
| Frontend repository/read clients not inspected here | Discover existing components, auth, base URL, project/calendar APIs and cache keys there. Do not invent them from this document. |
| No arbitrary proposal-segment edit/row insertion | Restrict controls to actual edits; source-row changes/reupload/unscheduled are supported alternatives. Escalate a product requirement for richer editing instead of faking it. |
| No durable resume/result lookup/latest-revision journal | In-memory review, explicit restart on expiry, client async guards and uncertainty protection are mandatory. |
| No safe Smart result replay | Verify existing data on uncertain Confirm; do not silently create duplicates. This cannot be fixed solely with a Frontend retry button. |
| Coarse guarded SQL, deployment role and live concurrency not exercised | Verify DB privileges/latency/transaction/competing writers in development before rollout. Do not weaken guards in Frontend. |
| Google/Core side effects not integrated | Do not advertise Google synchronization, notifications or job scheduling completion based on Approved insertion alone. |
| Legacy/v2 behaviors and errors differ | Preserve the legacy branch and robustly discriminate/normalize responses. Do not upgrade a legacy response to Smart by inventing a token. |
| OpenAPI omits many runtime error declarations | Implement both DTO schema handling and the verified runtime error table. No API change is made by this documentation task. |

Final Frontend acceptance requires the existing entry to support both templates; only the three selected import operations; complete signed-review integrity; correct conflict/before-after display; supported user decisions and partial-work protection; explicit atomic confirmation; actual Project/Calendar refresh/read-back; protected existing schedules/Focus Sessions; legacy regression; and no unrelated UI or schema changes.

### Documentation verification record

Performed for this documentation task on 2026-12-12:

- Generated `app.openapi()` locally without starting the service and inspected the selected operation request/response unions, required fields and defaults, including the hidden legacy upload alias and public binary `files` picker.
- Generated eight complete legacy/Smart example bodies from the actual DTOs, fixed-clock application use cases and fake repositories. Validated request bodies with the actual Pydantic models; verified the fake review signature with its test signer; exercised a fake scheduled confirmation returning one Approved slot. No live signing key or user attachment was used as an example.
- Parsed all **11 JSON code blocks** successfully, checked **22 manual scenarios**, BR01–BR22 coverage, two Mermaid diagram blocks and balanced code fences. Diagram rendering and Frontend TypeScript compilation were not run in this AI-only workspace.
- Confirmed every import URL in this document belongs to the exact three-operation allowlist. No other import operation is instructed for Frontend integration.
- Ran **96 existing import-related tests: all passed**; one existing FastAPI/Starlette TestClient deprecation warning remains. These cover API, application, domain, parser/context and SQL repository tests with fakes. The complete backend suite was not rerun for this documentation-only change.
- Compared hashes for all 481 pre-existing tracked/unignored workspace files against a baseline captured before writing: no existing file changed. The sole new deliverable is this Markdown file. Pre-existing local application changes from earlier work remain untouched.
- No Frontend code, application code, database schema, migration, existing API, dependency or lockfile was changed in this task. No service startup, real DB confirmation, browser/Postman integration, external message, deploy, commit or push was performed.

The executed focused command used the previously lockfile-synced Python environment:

```powershell
& "$env:TEMP/metanoia-ai-import-venv/Scripts/python.exe" -m pytest -q -p no:cacheprovider `
  tests/unit/api/test_excel_plan_api.py `
  tests/unit/api/test_excel_plan_approval_api.py `
  tests/unit/api/test_import_batch_api.py `
  tests/unit/application/test_import_excel_plan.py `
  tests/unit/application/test_import_batch_confirm.py `
  tests/unit/application/test_import_batch_approval.py `
  tests/unit/domain/test_import_temporal_rules.py `
  tests/unit/domain/test_import_schedule_resolution.py `
  tests/unit/infrastructure/files/test_batch_excel_parser.py `
  tests/unit/infrastructure/test_import_batch_context.py `
  tests/unit/infrastructure/test_excel_plan_approval_repository.py
```
