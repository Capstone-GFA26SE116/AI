# Work Profile — Hồ sơ làm việc cá nhân

Trạng thái: Xong trên local · Branch: `feature/work-profile` · Cập nhật: 2026-12-10

## 0. Mục tiêu

- Web đọc một API để hiển thị thời lượng theo loại việc, thói quen theo buổi, thiết lập xếp lịch và lần học K gần nhất.
- Tiêu chí xong
  - [x] AC1. Trả trung vị trên cặp ước tính/thực tế đã học, số mẫu trong kỳ và K hiện tại cùng nguồn.
  - [x] AC2. Trả số phiên đủ điều kiện, số đạt theo loại việc và buổi bằng luật FR-18.
  - [x] AC3. Trả giờ làm, sở thích onboarding, điểm theo giờ hiện có và lần học mới nhất.
  - [x] AC4. Xác thực theo JWT, lọc tất cả truy vấn theo chủ tài khoản, hỗ trợ dữ liệu rỗng và bàn giao hợp đồng cho FE.
- Ngoài phạm vi gồm UI, sửa chat hoặc planner và huấn luyện mô hình.

## 1. Bên ngoài — nói chuyện với ai

| Method | Endpoint | Request | Response | Lỗi |
|---|---|---|---|---|
| GET | `/profile/work-profile` | Bearer JWT, `days=30|90` mặc định 90, `domain_id` UUID tùy chọn | Kỳ thống kê, settings, productive hours, loại việc, lần học mới nhất | 401, 404, 422 |

- Database đọc User, Domain, UserDomainProfile, KBiasUpdateLog, Task, Project, FocusSession và UserCircadianProfile. Dùng cấu hình giờ nghỉ của planner. API chỉ đọc.
- Tính toán trong code và SQL. API không dùng LLM hay quota.
- Bộ lọc chỉ tác động thống kê lịch sử và lần học theo loại việc. K và điểm giờ đang dùng thuộc hồ sơ hiện tại. Lần học mới nhất có thể nằm ngoài kỳ xem.

## 2. Bên trong — logic

- Domain định kiểu dữ liệu và quy ước buổi theo múi giờ tài khoản.
- Application gom hồ sơ, dùng lại GetProductiveHours và tiêu chí FR-18.
- Infrastructure đọc riêng theo chủ tài khoản. PostgreSQL tính trung vị lịch sử K. Áp dụng mốc bắt đầu gồm và kết thúc loại trừ.
- API trả schema Pydantic typed, tài liệu FE tiếng Việt và ví dụ JSON.
- Buổi sáng 06–12h, chiều 12–18h, tối/đêm 18–06h. Gán buổi theo giờ bắt đầu phiên. Trả đầy đủ các buổi cho từng loại có dữ liệu và số tối thiểu 5 để UI ghi nhận ít mẫu.
- Quan sát theo buổi hiển thị từ lịch sử cho mọi gói. Điểm giờ đang dùng lấy từ luồng FR-18. Free vẫn xem K như dữ liệu hồ sơ.
- Mốc thống kê là khoảng N ngày lịch tính đến hiện tại theo múi giờ tài khoản, gồm ngày hôm nay. Số liệu trung vị dùng thời điểm ghi log K. Thống kê buổi dùng thời điểm bắt đầu phiên.

## 3. Test

| ID | Tầng | Tình huống | Kết quả mong đợi | AC |
|---|---|---|---|---|
| T1 | Application | Các phiên giờ Việt Nam thuộc các loại khác nhau | Phân buổi đúng, dùng luật FR-18 | AC2 |
| T2 | API/Application | Tài khoản mới, bộ lọc loại việc, dữ liệu học | Giá trị null/0 rõ ràng, thống kê và hồ sơ đúng phạm vi | AC1–AC4 |
| T3 | API | JWT thiếu, query sai | 401, 422 | AC4 |
| T4 | Infrastructure | ID chủ tài khoản và biên thời gian | Các câu đọc truyền ID chủ tài khoản và bộ lọc đúng | AC1–AC4 |

## 4. Các bước code

- [x] **1.** Thêm domain, port, use case và repository.
- [x] **2.** Nối API, viết test và hợp đồng FE.

## 5. Nhật ký thay đổi

| Ngày | Thay đổi | Lý do |
|---|---|---|
| 2026-12-10 | Viết plan trước khi code | Thống nhất chỉ số và nguồn dữ liệu cho Work Profile |
| 2026-12-10 | Hoàn tất API và bàn giao FE | 2.655 pytest đạt, Ruff đạt. PostgreSQL 16 local xác minh trung vị, lọc loại việc và phạm vi theo chủ tài khoản. |
