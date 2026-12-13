# Work Profile — Bàn giao cho Frontend

## Điểm vào

Gọi `GET /profile/work-profile?days=90` qua AI client hiện có khi mở trang **Cách tôi làm việc**. Ví dụ bên dưới dùng hợp đồng API Work Profile hiện tại. Dùng access token của phiên hiện tại trong header `Authorization: Bearer <token>`.

- `days` nhận `30` hoặc `90`, mặc định `90`. Khoảng thống kê bắt đầu lúc 00:00 theo múi giờ người dùng và kết thúc tại thời điểm request.
- `domain_id` là UUID tùy chọn. API luôn trả danh sách `domains` để FE dựng bộ lọc và tự chọn thẻ thời lượng cần hiển thị. Tham số này thu hẹp `periods_by_domain` và `latest_update`. UUID không khớp loại việc trả map rỗng và cập nhật `null`.
- Có thể mở sẵn một loại việc qua query trên đường dẫn UI do FE chọn. Dùng cùng UUID để gọi API.

## Ánh xạ dữ liệu lên UI

| Khu vực | Trường API | Cách hiển thị |
|---|---|---|
| Thời lượng theo loại việc | `domains[]` gồm `domain_id`, `name`, `median_estimated_minutes`, `median_actual_minutes`, `duration_samples`, `learning_samples`, `k` | Hai trung vị tính trên cùng tập việc học K trong kỳ. Cho phép số lẻ. Hiện số mẫu của kỳ cạnh trung vị. K là hệ số đã học hiện tại và `learning_samples` là tổng số mẫu đã học theo loại việc. Free dùng K làm thông tin hồ sơ. |
| Thói quen theo buổi | `periods_by_domain[domainId][]` gồm `period`, `sessions`, `successful_sessions` | Hiện dạng **5/6 phiên đạt tiêu chí**. Nếu số phiên dưới `minimum_period_samples`, hiện **Chưa đủ dữ liệu**. Sáng 06:00–12:00, chiều 12:00–18:00, tối/đêm 18:00–06:00 theo giờ bắt đầu phiên. |
| Thiết lập lịch | `settings`, `breaks`, `productive_hours` | `settings` có múi giờ, giờ bắt đầu/kết thúc, cờ làm cuối tuần và số phút đệm sau việc. `breaks` là giờ nghỉ trong cấu hình xếp lịch. `productive_hours.blocks` là lựa chọn lúc onboarding. `top_hours` và `hours` lấy từ hồ sơ giờ hiệu quả hiện tại. |
| Cập nhật gần nhất | `latest_update` | Hiện công việc, thời lượng và thời điểm cập nhật. K trước/sau nằm trong chi tiết. Lần cập nhật có thể nằm ngoài khoảng đang xem. Nếu `task_title` là `null`, hiện tên loại việc và bỏ liên kết task. |

**Nhãn nguồn.** `productive_hours.hours[].source` nhận `onboarding` hoặc `learned`. Điểm theo giờ là chuỗi thập phân trong JSON. K và trung vị là số. Dùng nhãn **Bạn đã thiết lập** cho lựa chọn onboarding, **Học từ lịch sử** cho điểm `learned` và **Quan sát từ lịch sử** cho thống kê theo buổi.

**Ứng dụng khi xếp lịch cá nhân.** Gói được cấu hình học giờ hiệu quả (mặc định Premium) có thể ưu tiên buổi làm theo từng loại việc, dựa trên cùng dữ liệu 90 ngày của Work Profile. Buổi được chọn phải có ít nhất 5 phiên, hơn nửa đạt tiêu chí và tỷ lệ đạt cao nhất duy nhất. Khi thiếu mẫu hoặc bằng tỷ lệ, bộ xếp lịch dùng giờ hiệu quả chung. Nếu ưu tiên theo buổi làm giảm phần việc xếp được, hệ thống giữ phương án cơ sở. Lý do xuất hiện trong phần giải thích slot hiện có. Luồng Áp dụng & xếp lịch có thứ tự bản nháp ưu tiên giữ thứ tự và chọn khung sớm nhất.

**Giải thích số liệu.** Số phiên đạt dựa trên quy tắc FR-18 của hệ thống. Phiên có xác nhận, thuộc việc linh hoạt và đã kết thúc được tính vào mẫu. Phiên đạt khi kết thúc với lý do **Completed**, hoặc **Other** và đủ thời lượng tối thiểu theo cấu hình. Thống kê thời lượng lấy từ các cập nhật K đã ghi, dùng thời điểm cập nhật làm mốc cửa sổ.

## Ví dụ cấu trúc JSON

Ví dụ minh họa với `days=90&domain_id=00000000-0000-4000-8000-000000000001`.

```json
{
  "days": 90,
  "since": "2026-09-12T00:00:00+07:00",
  "until": "2026-12-10T16:00:00+07:00",
  "settings": {
    "time_zone": "Asia/Ho_Chi_Minh",
    "workday_start": "08:00:00",
    "workday_end": "18:00:00",
    "works_on_weekend": false,
    "buffer_minutes": 15
  },
  "breaks": [{"start": "12:00:00", "end": "13:00:00"}],
  "productive_hours": {
    "onboarded": true,
    "blocks": ["afternoon"],
    "hours": [{"hour": 14, "score": "0.80", "prior": "0.75", "source": "learned"}],
    "top_hours": [14]
  },
  "domains": [{
    "domain_id": "00000000-0000-4000-8000-000000000001",
    "name": "Design",
    "k": 1.44,
    "learning_samples": 8,
    "duration_samples": 6,
    "median_estimated_minutes": 60,
    "median_actual_minutes": 85,
    "median_duration_delta_minutes": 25,
    "scheduling_example": {
      "estimate_minutes": 60,
      "work_minutes": 87,
      "source": "learned"
    }
  }],
  "periods_by_domain": {
    "00000000-0000-4000-8000-000000000001": [
      {"period": "morning", "sessions": 3, "successful_sessions": 1},
      {"period": "afternoon", "sessions": 6, "successful_sessions": 5},
      {"period": "night", "sessions": 0, "successful_sessions": 0}
    ]
  },
  "minimum_period_samples": 5,
  "daily_rhythm": {
    "first_start": "09:00",
    "last_end": "16:30",
    "sample_days": 12,
    "minimum_days": 5
  },
  "recent_duration_examples": [{
    "task_id": "00000000-0000-4000-8000-000000000002",
    "task_title": "Thiết kế banner",
    "learned_at": "2026-12-10T14:30:00+07:00",
    "estimated_minutes": 60,
    "actual_minutes": 120
  }],
  "latest_update": {
    "task_id": "00000000-0000-4000-8000-000000000002",
    "task_title": "Thiết kế banner",
    "domain_id": "00000000-0000-4000-8000-000000000001",
    "domain_name": "Design",
    "learned_at": "2026-12-10T14:30:00+07:00",
    "estimated_minutes": 60,
    "actual_minutes": 120,
    "previous_k": 1.30,
    "current_k": 1.44,
    "scheduling_impact": {
      "estimate_minutes": 60,
      "previous_work_minutes": 78,
      "current_work_minutes": 87,
      "applies_to_schedule": true
    }
  }
}
```

## Trạng thái cần xử lý

- **Tài khoản mới:** `k` và trung vị là `null`, số mẫu bằng 0, `latest_update` có thể là `null`. Giờ làm vẫn dùng được. Khi `productive_hours.onboarded` là `false`, hiển thị lời mời chọn giờ ưa thích trong Settings.
- **401:** Theo luồng refresh token hoặc đăng nhập lại của app.
- **404:** Hiện thông báo không tìm thấy hồ sơ.
- **422:** Kiểm tra tham số `days` hoặc UUID của loại việc.
- **Lỗi mạng:** Giữ UI ở trạng thái lỗi với nút tải lại. Sau khi xác nhận thời gian làm việc và luồng hoàn thành thành công, tải mới Work Profile.

## Nâng cấp Work Profile

Đường dẫn web đề xuất là `/work-profile`. Dùng query `days=30|90` và `domain_id=<uuid>`. Khi chưa chọn loại việc, dùng loại có dữ liệu thời lượng hoặc phiên đã ghi nhận nếu có, rồi cập nhật URL để người dùng chia sẻ được đúng góc nhìn.

| Khu vực | Trường bổ sung | Hiển thị |
|---|---|---|
| METANOIA sẽ dành bao lâu? | `domains[].scheduling_example` gồm `estimate_minutes`, `work_minutes`, `source` | Ví dụ của một task mới, trước khi chia/làm tròn khung và cộng thời gian nghỉ. `learned`: đang áp dụng K đã học. `default`: dùng K mặc định. `reference_only`: Free dùng ước tính của người dùng. `unavailable`: chưa có gói hiệu lực, phút trả null. |
| Mức lệch điển hình | `domains[].median_duration_delta_minutes` | Số dương là thêm thời gian, số âm là ít hơn. Đây là trung vị của chênh lệch trên từng cặp. |
| Công việc gần đây | `recent_duration_examples[]` | Tối đa ba cặp theo loại đã chọn. Nếu request chưa truyền `domain_id`, API trả danh sách này rỗng. Mỗi cặp có `task_id`, `task_title`, `learned_at`, `estimated_minutes`, `actual_minutes`. Khi có tên, người dùng có thể mở chi tiết qua API Backend `GET /api/tasks/{taskId}`. Tên null thì dùng nhãn chung. |
| Nhịp làm việc | `daily_rhythm` gồm `first_start`, `last_end`, `sample_days`, `minimum_days` | Giờ theo múi giờ người dùng, tính từ các ngày đã kết thúc và trên toàn bộ công việc cá nhân. Dưới ngưỡng 5 ngày, giờ trả null và UI hiện chưa đủ dữ liệu. |
| Cập nhật gần nhất | `latest_update.scheduling_impact` gồm `estimate_minutes`, `previous_work_minutes`, `current_work_minutes`, `applies_to_schedule` | Hiện ví dụ trước/sau cùng ước tính, tách khỏi số phút của task nguồn. Gắn nhãn tham khảo nếu gói không áp dụng K. |

Thống kê theo buổi của từng loại việc hiện là **Quan sát từ lịch sử**. Hồ sơ điểm theo giờ chung dùng nhãn theo nguồn. Trang hồ sơ này đọc dữ liệu. Phát hiện khoảng nghỉ và lưu giờ làm mới thuộc giai đoạn tiếp theo.
