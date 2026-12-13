# Smart Import v2 — bàn giao phần AI

Phạm vi được xác nhận: chỉ sửa repo AI. Đặc tả nguồn là
`METANOIA_SMART_IMPORT_COMPLETE_CODEX.md`; không sửa Core Backend hoặc frontend.
Payload import cũ vẫn tương thích. Theo xác nhận mới ngày 2026-12-11, API AI được
lưu trực tiếp các slot import đã được duyệt thành `Approved`, không gọi API Core.
Không có thay đổi schema, migration, dependency hoặc lockfile.

## Chức năng đã triển khai

- Một workbook = một Project; upload nhiều XLSX, `Project`, `Tasks`, `Schedule` tùy chọn.
- Giữ dữ liệu gốc, dữ liệu chỉnh sửa và vị trí file/sheet/dòng/cột. Kiểm tra domain,
  ID, thời lượng, deadline, file trùng, công thức và giới hạn tài nguyên.
- BR19–22: giữ ngày bắt đầu quá khứ; cảnh báo quá hạn; đề xuất lại toàn bộ thời lượng
  Flexible quá khứ; Fixed quá khứ cần quyết định. Không tạo lịch sử hoàn thành.
- Phát hiện system/internal/cross-file trên khoảng gốc trước khi đề xuất; khoảng kề nhau
  không chồng lấn. Bảo vệ lịch cá nhân, lịch nhóm, Fixed và Google event theo policy hiện có.
- Focus Session cá nhân/nhóm còn chạy không có thời điểm kết thúc chắc chắn: bảo vệ toàn
  khoảng đang xét, hoãn đề xuất lịch và cho phép chọn import không lịch. Không dừng timer.
- Đề xuất bằng planner thuần, không LLM và không trừ quota AI. K chỉ điều chỉnh thời lượng
  theo gói hiện có; estimate không bị ghi đè. Giữ nguyên thời lượng slot đã nhập, báo mismatch.
- Preview/resolve không ghi DB, không tạo/supersede ScheduleProposal. Confirm có thể tạo
  Project/Milestone/Task cùng các ScheduleSlot đã chấp nhận (`Approved`) trong một transaction.
  Task có lịch chuyển thành `Scheduled`; task không lịch giữ `ToDo`.

## Hợp đồng API hiện tại

Tất cả dùng Bearer JWT hiện có. Xem schema đầy đủ tại `/openapi.json` hoặc `/docs`.

| Endpoint | Input | Output |
|---|---|---|
| `POST /projects/import/plan/preview` | Swagger chỉ có `files`, chọn một/nhiều file; vẫn nhận ngầm trường `file` từ client cũ | ExcelPreview cũ hoặc BatchReview mới |
| `POST /projects/import/plan/resolve` | `{review, edits: [], fill_missing: false}` | BatchReview mới |
| `POST /projects/import/plan` | Payload cũ, hoặc `{review, request_id, schedule: true, allow_unscheduled: false}` | Kết quả cũ, hoặc BatchResult có slot Approved |
| `POST /projects/import/batch/preview` | Multipart lặp lại trường `files` | `BatchReview {draft, token}` |
| `POST /projects/import/batch/resolve` | `{review, edits: [], fill_missing: false}` | BatchReview mới |
| `POST /projects/import/batch/confirm` | `{review, request_id, schedule, allow_unscheduled}` | BatchResult, HTTP 201 khi transaction thành công |

Luồng chính theo API đang dùng: upload qua `/projects/import/plan/preview`, gửi chỉnh sửa
và yêu cầu đề xuất qua `/projects/import/plan/resolve`, review kết quả rồi gọi
`POST /projects/import/plan` với nguyên `review` mới nhất và UUID `request_id` mới.
Payload review trên `/plan` mặc định `schedule=true`; `/batch/confirm` vẫn mặc định
`schedule=false` để giữ tương thích. Gửi cờ rõ ràng được khuyến nghị.
Payload cũ `{request_id, projects, milestones, tasks}` vẫn chỉ tạo dữ liệu, không tạo lịch.

Form preview chỉ hiển thị một bộ chọn `files` để Swagger không tự gửi thêm `file=string`.
Một file được tự nhận diện template cũ hoặc v2; nhiều file dùng template v2. Client cũ
vẫn gửi `file` được, nhưng không gửi đồng thời hai trường có dữ liệu. Chuỗi không phải
file upload bị từ chối; chỉ giá trị rỗng của trường không sử dụng được bỏ qua.

`review` là nguyên đối tượng response của preview/resolve trước đó. Không sửa trực tiếp
`draft`; gửi thay đổi qua `edits`, ví dụ:

```json
{
  "entity_ref": "<ref lấy từ response hiện tại>",
  "field": "deadline",
  "value": "2027-01-15"
}
```

- File: sửa `selected`, `create_new` bằng boolean. File lỗi phải được bỏ chọn để tiếp tục.
- Project: sửa `name`, `description`, `start_date`, `deadline`, `selected`.
- Task: sửa `task_id`, `milestone`, `milestone_deadline`, `name`, `domain`, `duration_hours`,
  `deadline`; quyết định boolean `selected`, `unscheduled`, `convert_to_flexible`.
- Slot: sửa `task_id`, `date`, `start_time`, `end_time`, `slot_type`, `selected`.
- Bỏ chọn Project/Task loại hậu duệ khỏi xử lý; các dòng vẫn giữ trong draft để review.
- `fill_missing=true` yêu cầu bổ sung lịch cho công việc chưa đủ slot; gửi lại lựa chọn này
  ở mỗi lần resolve. Flexible quá khứ tự được đề xuất lại dù `fill_missing=false`.
- Fixed ban đầu chỉ được import thành task Flexible không lịch khi task có
  `convert_to_flexible=true`, kể cả khi slot đã bị bỏ chọn. Không tự chuyển loại.
- `schedule=true`: duyệt **đúng toàn bộ `changes[].proposed_slots` đã review**; không
  tự tính giờ mới để lưu trong confirm. Mỗi task có lịch phải đủ phút, không còn
  `MANUAL_REQUIRED`. Thiếu một phần không được tự bỏ qua; sửa hoặc đánh dấu task
  `unscheduled=true` rồi resolve lại.
- `allow_unscheduled=true` cho phép task không có slot cùng tồn tại với task đã có lịch.
  Khi `schedule=false`, mọi task được tạo không lịch và phải có cờ này. Slot gốc chưa
  được giữ nguyên toàn bộ dưới dạng lịch sử; chỉ khoảng đã chấp nhận được ghi.
- Response confirm có `approved_slots` (ID thật, Task ID, thời gian, status),
  `approved_slot_count`, `unscheduled_task_refs`, `result_status` và warnings.
- Response draft có `issues`, `conflicts`, `changes`, `normalized_projects`,
  `normalized_tasks`, `existing_intervals`, `calendar_context`, `summary`, `capabilities`.
  Các giá trị trong `normalized_*` hiện là chuỗi; số tổng hợp trong `summary` là số nguyên.

Định dạng: ngày Excel thực hoặc chuỗi `YYYY-MM-DD`, giờ Excel thực hoặc `HH:MM`.
Không hỗ trợ chuỗi ngày dạng Việt Nam/slash trong v2; không đoán ngày mơ hồ.
Giờ DST mơ hồ/không tồn tại bị từ chối. Deadline ngày dùng helper hiện có: 23:59 theo
timezone người dùng. Slot qua đêm bị từ chối. Milestone Deadline mặc định bằng Project Deadline.

Draft stateless, HMAC ràng buộc người dùng và toàn bộ nội dung; hết hạn sau 30 phút
tính từ preview, không gia hạn khi resolve. Không có API GET/PATCH/DELETE hay khôi phục
sau refresh. Client phải giữ review mới nhất trong bộ nhớ, không tự retry confirm.
Revision mô tả phiên bản được ký; không có kho server để theo dõi revision mới nhất
giữa nhiều tab. Mọi confirm vẫn xác thực chữ ký và kiểm tra lại dữ liệu/context.

| Trạng thái | Trường hợp |
|---|---|
| 401 | Xác thực hiện có |
| 404 | `INVALID_OR_EXPIRED_DRAFT`, user không tồn tại |
| 409 | `STALE_CONTEXT`, giới hạn dự án thay đổi, `APPROVAL_CONCURRENT_WRITE`, `CONFIRM_REPLAY_UNAVAILABLE`, `NO_ACTIVE_PLAN` |
| 413 | Body hoặc tổng dung lượng batch quá lớn |
| 422 | Dữ liệu/lựa chọn sai, không có workbook hợp lệ, giới hạn parser/conflict |
| 503 | Thiếu/sai khóa ký riêng hoặc dependency không sẵn sàng |

Giới hạn: 10 file, 20 MiB/file, 50 MiB tổng file, 100 MiB giải nén/file, 1.000 ZIP entries,
5.000 dòng dữ liệu/64 cột mỗi sheet, 20.000 dòng bản ghi/batch, 4.096 ký tự/cell.
Body multipart tối đa 51 MiB; JSON tối đa 17 MiB, nội dung draft được ký tối đa 16 MiB.
Giới hạn project hiện có và subscription vẫn áp dụng.

Tìm kiếm mặc định dùng `SCHEDULE_WINDOW_DAYS` hiện có (7 ngày); ngày bắt đầu của Project
vẫn được tôn trọng. `SEARCH_HORIZON_LIMIT` khác với thiếu thời gian trước deadline.
Planner dùng hai thứ tự ổn định, và tối đa 24 hoán vị bổ sung khi có tối đa 6 task cạnh tranh.
Trên 200 task cần dời/bổ sung trả `SEARCH_BUDGET_LIMIT` và cho review/unscheduled;
không khẳng định tối ưu toàn cục hoặc bất khả thi. Trên 20.000 cặp xung đột trả
`CONFLICT_LIMIT`, yêu cầu giảm batch. Khoảng đọc lịch gốc tối đa 3.660 ngày.
Không tự chấp nhận partial schedule.

## Ghi Approved và các bảo đảm

- `schedule=true` ghi trực tiếp ScheduleSlot `Approved` từ repo AI theo xác nhận của
  người dùng; không gọi `save_proposal`, không tạo proposal hay hủy đề xuất cũ. Các slot
  trong preview/resolve vẫn chỉ là đề xuất, chỉ có ID thật sau confirm thành công.
- Task Flexible có slot chuyển thành `Scheduled`. Task Fixed chỉ hỗ trợ một khoảng
  Fixed hợp lệ và lưu `FixedStart/FixedEnd`, không nhân K. Task không lịch giữ
  `Flexible/ToDo` và Fixed ban đầu cần chuyển đổi rõ ràng. Estimate lấy từ Excel, `AiEstimatedMinutes=NULL`.
  Project mới `Active`, không default/client, tắt AI document access. Giữ Start Date và
  Deadline đã duyệt, kể cả quá hạn. Nếu Start Date thiếu và mặc định hôm nay vượt deadline,
  phải cung cấp Start Date hợp lệ; không tự sửa deadline hoặc bịa ngày bắt đầu.
- Khóa User và ID project neo cố định theo user/request ID chặn hai confirm batch AI
  tạo trùng khi project neo còn tồn tại. Cùng ID với payload cũ hoặc mới đều trả 409;
  chưa có durable result ledger nên không replay kết quả sau timeout. Không coi đây là
  bảo đảm idempotency lâu dài nếu project neo bị xóa bởi luồng khác.
- Transaction bảo vệ các INSERT và đổi trạng thái **task vừa tạo** cùng session.
  Lỗi khi ghi slot thứ hai rollback cả project, milestone, task và slot đầu tiên trong
  fake repository. Chưa kiểm chứng rollback/concurrency trên PostgreSQL thật.
- Trước khi đọc lại context và ghi Approved, import dùng runtime PostgreSQL
  `SHARE ROW EXCLUSIVE` table locks cho bảng lịch, task, focus và các nguồn context/quota.
  Guard chặn cả writer không dùng advisory lock AI. Không tạo lock/index qua migration.
  Lock wait tối đa 2 giây; toàn thao tác approval tối đa 15 giây. Lock timeout/deadlock
  trả 409, dependency/operation timeout trả 503; không thử lại ngầm.
- Đây là guard thô, có thể chặn writer của user khác trong lúc transaction chạy.
  Cần theo dõi contention nếu triển khai; batch quá lớn có thể timeout và rollback.
  Role DB phải có quyền lock các bảng, INSERT ScheduleSlot và UPDATE task mới. Thiếu
  quyền thì API từ chối, không chuyển sang ghi không guard. Chưa chạy test cạnh tranh Core thật.
- Xác nhận kiểm tra lại chữ ký, thời hạn, quota, domain, timezone, giờ làm, timer,
  lịch bận và **các khoảng đã duyệt** sau khi có guard. Slot quá giờ bắt đầu hoặc context
  đã đổi trả 409 và yêu cầu review lại; không thay giờ tự động trong confirm.
- Không gọi Google sync, job/notification service hay tạo ScheduleChangeLog của Core.
  Kết quả `Approved` dành cho lịch nội bộ; warnings có `GOOGLE_SYNC_NOT_REQUESTED`.
  Google Calendar và các side effect Core khác cần hợp đồng tích hợp riêng nếu được yêu cầu.

## Chạy local và fixture

Từ thư mục AI, dùng Python >=3.12 và dependency đúng `uv.lock`. Môi trường kiểm thử của
lần triển khai này ở `%TEMP%\metanoia-ai-import-venv`, ngoài repo.

```powershell
$env:UV_PROJECT_ENVIRONMENT = Join-Path $env:TEMP 'metanoia-ai-import-venv'
uv sync --frozen --python 3.12
uv run --frozen uvicorn metanoia_ai.api.main:app --host 127.0.0.1 --port 8000 --reload
```

Cấu hình `.env` bằng môi trường development đã xác nhận: `DATABASE_URL`, `JWT_SECRET`,
`JWT_ISSUER`, `JWT_AUDIENCE`, `BACKEND_BASE_URL` theo config hiện có; thêm
`IMPORT_DRAFT_SIGNING_KEY` là secret ngẫu nhiên riêng ít nhất 32 byte, khác JWT secret,
và `IMPORT_DRAFT_TTL_MINUTES=30`. Không cần GEMINI_API_KEY cho import này.
Chưa khởi động service hoặc gọi DB thật trong lần triển khai; startup hiện có chạy memory scan.

Fixture ở `demo/files/import-batch/`: `METANOIA_Import_v2.xlsx`, `Project_A.xlsx`,
`Project_B.xlsx`, `Project_C.xlsx`, `api-contract.example.json`.
JSON là response/request thực được serialize từ fake repositories và fake signing key,
chỉ để xem hợp đồng, không gửi lên service thật.

```powershell
uv run --frozen python scripts/generate_import_batch_fixtures.py --base-date 2026-12-14 --domain Coding
```

Thay ngày/domain theo user development khi demo. Các file đi kèm dùng D=2026-12-14;
meeting 08–10 phải tạo qua UI/API hiện có nếu demo tích hợp. Trong unit test đóng băng
08:00 ngày D, giờ làm 08–17, nghỉ 12–13, Free/K=1: A/B/C có 4 task, 8 giờ;
xung đột gốc system=2, internal=1, cross=3. Không dùng seed SQL.

## Kiểm chứng và file thay đổi

Baseline trước tính năng: **2.695 test đạt**; trước bổ sung Approved: **2.757 test đạt**.
Sau bổ sung Approved trên `/projects/import/plan`: **2.782 test đạt**, coverage **95,61%**
(ngưỡng 80%), thời gian 67,42 giây trên Python 3.12.15. Ruff, OpenAPI và
`git diff --check` đều đạt. Các test bổ sung kiểm tra đường API cũ/mới, lưu đúng slot
đã duyệt, Fixed/K, rollback sau slot đầu tiên, stale context/time, chống tạo trùng và guard SQL.
Lượt đầu regression gặp 9 lỗi setup do thư mục tạm pytest cũ bị từ chối truy cập;
đã chạy lại toàn bộ với thư mục `--basetemp` mới và đạt kết quả trên, không sửa assertion để bỏ lỗi.
Một cảnh báo deprecation có sẵn của FastAPI/Starlette TestClient dùng httpx vẫn còn;
không thêm dependency để xử lý cảnh báo không thuộc phạm vi này.
Không xem fixture hoặc mock transaction là bằng chứng E2E/concurrency trên DB thật.

```powershell
uv run --frozen ruff check .
$importTestDirectory = Join-Path $env:TEMP ('metanoia-import-tests-' + [guid]::NewGuid().ToString('N'))
uv run --frozen pytest -q -p no:cacheprovider --basetemp $importTestDirectory --cov=metanoia_ai --cov-report=term --cov-fail-under=80
git diff --check
```

Các lệnh thực thi trong phiên này dùng trực tiếp
`& "$env:TEMP/metanoia-ai-import-venv/Scripts/python.exe" -m pytest ...` và
`-m ruff check .`, tương đương chạy công cụ từ môi trường đã sync lockfile ở trên.
Report XML ở giai đoạn trước đã chuyển ra thư mục tạm; lượt cuối chỉ xuất report terminal.

Mã mới: `domain/import_batch.py`, `domain/import_schedule.py`, port/use case
`application/{ports,use_cases}/import_batch.py`, `infrastructure/files/{batch_excel,import_draft}.py`,
`infrastructure/db/import_batch_context.py`, `api/routes/import_batch.py`.
Wiring/config thay đổi: `api/deps.py`, `api/main.py`, `config.py`, `.env.example`.
Mở rộng approval trên `api/routes/excel_plan.py`, use case/port/repository Excel plan
và test `test_import_batch_approval.py`, `test_excel_plan_approval_api.py`,
`test_excel_plan_approval_repository.py`; bổ sung ngoại lệ quyền ghi import vào `database.md`.
Test mới nằm dưới `tests/unit/{api,application,domain,infrastructure}` cùng helper
`tests/import_batch_fixtures.py`. Generator và fixture như trên. Đặc tả người dùng được giữ nguyên.

Không sửa frontend/Core; chưa chạy browser E2E, FR-11 approval, real database rollback
hoặc test cạnh tranh với Core. Không có deploy, commit hoặc production write.
