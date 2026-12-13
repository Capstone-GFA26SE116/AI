# Work Profile — Cách tôi làm việc

Trạng thái: API và Work Profile web xong trên local · Branch: `feature/work-profile` · Cập nhật: 2026-12-10

## 0. Mục tiêu

Người dùng mở Work Profile để biết METANOIA sẽ dành bao nhiêu thời gian cho từng loại việc, hệ thống dựa vào đâu và điều gì đã thay đổi sau khi họ làm xong một việc. Chat cá nhân có thể dẫn người dùng đến đúng loại việc trong hồ sơ.

Commit `c854c58` đã có API nền. API trả trung vị ước tính và thực tế, K hiện tại, thống kê phiên theo buổi, thiết lập lịch và lần cập nhật K gần nhất. Mục tiêu của bản nâng cấp là biến các dữ liệu đó thành thông tin có thể dùng ngay khi lên lịch.

### Tiêu chí hoàn thành

- [x] AC1. Màn hình đầu tiên cho thấy ví dụ thời lượng đề xuất cho một task mới và nói rõ hồ sơ đang được áp dụng, dùng mặc định hay chỉ để tham khảo.
- [x] AC2. Hiện mức lệch điển hình theo từng loại việc và số mẫu trong kỳ. Tính chênh lệch trên từng cặp ước tính/thực tế của cùng một việc.
- [x] AC3. Hiện phiên làm theo buổi và số phiên đạt. Người dùng phân biệt được giờ đã chọn, điểm giờ dùng để xếp lịch và xu hướng quan sát riêng theo loại việc.
- [x] AC4. Một lần học K có thể truy về công việc nguồn và cho thấy tác động trước/sau bằng phút trên cùng một ước tính.
- [x] AC5. Giữ tương thích API hiện có, bảo vệ dữ liệu theo chủ tài khoản và bàn giao hợp đồng cập nhật cho FE.
- [x] AC6. Hiện ba việc đã hoàn thành gần nhất trong kỳ cho loại việc đang chọn, mỗi việc có ước tính, tổng thời gian thực tế hợp lệ và chênh lệch.
- [x] AC7. Hiện giờ bắt đầu phiên đầu và giờ kết thúc phiên cuối điển hình, kèm số ngày có ghi nhận. Ngày thiếu dữ liệu không được tính như ngày nghỉ.
- [ ] AC8 (giai đoạn sau). Đề xuất thiết lập giờ làm hoặc giờ nghỉ từ thói quen quan sát. Chỉ áp dụng vào lịch sau khi người dùng xác nhận phạm vi và khung giờ.

**Phạm vi của bản nâng cấp** gồm API đọc và thiết kế trang web. Nâng cấp câu trả lời của Chat AI, đổi thuật toán chọn buổi và phát hiện khoảng nghỉ lặp lại là các đầu việc sau. Bản đầu chỉ đọc nhịp làm việc. Giai đoạn áp dụng dùng Settings để người dùng xác nhận trước. Phần liên kết từ chat có thể mở đúng loại việc bằng query khi luồng chat được tích hợp.

## 1. Bên ngoài — UI, API và nguồn dữ liệu

### Màn hình web

| Thứ tự | Khu vực | Nội dung và hành động | Nguồn |
|---|---|---|---|
| 1 | **METANOIA sẽ dành bao lâu?** | Chọn loại việc và xem ví dụ với ước tính **60 phút**. Hiện số phút bộ xếp lịch tính trước khi đặt khung, trạng thái áp dụng và số việc đã học. K nằm trong chi tiết. | K hiện tại theo loại việc, gói đang hiệu lực và logic tính thời lượng của planner. |
| 2 | **Tôi thường ước tính lệch bao nhiêu?** | Ví dụ **Thường mất thêm 25 phút · 6 việc trong 90 ngày**. Mở chi tiết để xem hai trung vị hiện có. | Các cặp ước tính/thực tế trong `KBiasUpdateLog`, lọc theo ngày ghi nhận và loại việc. |
| 3 | **Công việc gần đây** | Ba việc gần nhất của loại đang chọn. Hiện **Ước tính / Thực tế / Chênh lệch**, ví dụ **60 / 85 / +25 phút**. Bấm tên việc để xem chi tiết khi còn quyền truy cập. | Cặp số phút đã xác minh trong `KBiasUpdateLog` và tên từ `Task` thuộc tài khoản. |
| 4 | **Tôi thường làm việc vào lúc nào?** | Hiện sáng, chiều, tối/đêm bằng số phiên và số đạt, ví dụ **5/6 phiên**. Đặt giờ onboarding và điểm giờ đang dùng cạnh xu hướng quan sát. Dưới 5 mẫu cho một buổi thì hiện **Chưa đủ dữ liệu**. | `FocusSession` và `Task.DomainId` cho quan sát theo buổi. `User.ProductiveBlocks` cho onboarding. `UserCircadianProfile` cho điểm theo giờ. |
| 5 | **Nhịp làm việc trong ngày** | Ví dụ **Phiên đầu thường bắt đầu khoảng 09:00 · Phiên cuối thường kết thúc khoảng 16:30 · Dựa trên 12 ngày có ghi nhận**. Hiện **Chưa đủ dữ liệu** khi mẫu ít. | `FocusSession` đã kết thúc và được xác nhận, nhóm theo ngày địa phương trên toàn bộ công việc cá nhân. |
| 6 | **METANOIA vừa học gì?** | Hiện công việc nguồn, thời điểm cập nhật và tác động trước/sau. Ví dụ **Với cùng ước tính 60 phút, hồ sơ Thiết kế tính từ 78 lên 87 phút**. Mở công việc nếu còn truy cập được. | `KBiasUpdateLog` có K cũ/mới và số phút của task nguồn. |
| Cuối trang | **Thiết lập đang áp dụng** | Múi giờ, ngày/giờ làm, giờ nghỉ và thời gian đệm. Có đường dẫn đến Settings. | `User` và cấu hình giờ nghỉ của planner. |

**Bộ lọc.** Chọn loại việc và 30/90 ngày. Khoảng ngày áp dụng cho thống kê lịch sử ở mục 2–5. Nhịp làm việc tính trên toàn bộ công việc cá nhân trong kỳ và có nhãn riêng, kể cả khi đang lọc một loại việc. Trạng thái K đang dùng, giờ ưu tiên hiện tại và lần cập nhật gần nhất có nhãn riêng. Một lần học vẫn có thể xuất hiện nếu nằm ngoài cửa sổ thống kê.

### API

| Method | Endpoint | Request | Response | Lỗi |
|---|---|---|---|---|
| GET | `/profile/work-profile` | Bearer JWT, `days=30\|90` mặc định 90, `domain_id` tùy chọn | Giữ trường hiện có. Đề xuất bổ sung trung vị chênh lệch từng việc, tối đa ba cặp gần đây cho loại việc được chọn, ví dụ thời lượng, trạng thái áp dụng tác động trước/sau của lần học mới nhất và nhịp làm việc trong ngày. | 401, 404, 422 |

- Tên trường bổ sung đề xuất: `median_duration_delta_minutes`, `recent_duration_examples`, `scheduling_example` `latest_update.scheduling_impact` và `daily_rhythm`. Schema đã triển khai và bàn giao trong `docs/work-profile-frontend.md`.
- Đọc DB bằng ID lấy từ JWT. Dữ liệu ví dụ gần đây thuộc tài khoản hiện tại và nằm trong kỳ đã chọn. Tên task chỉ trả khi còn thuộc người dùng. Work Profile chỉ đọc.
- Dùng dữ liệu và hàm tính sẵn có. Phần bổ sung dự kiến dùng schema hiện tại và chạy không cần LLM.

## 2. Bên trong — cách tính và trạng thái

1. **Mức lệch điển hình.** Tính `actual_minutes - estimated_minutes` trên từng bản ghi học K hợp lệ. Lấy trung vị có dấu trên cùng tập mẫu. Giá trị dương là thường mất thêm thời gian, giá trị âm là thường dùng ít thời gian hơn. Thiếu mẫu trả `null`. Giữ hai trung vị cũ trong chi tiết.
2. **Ví dụ thời lượng.** Dùng một task linh hoạt chưa bắt đầu, ước tính 60 phút, và gọi logic tính thời lượng của planner. Paid có K đã học thì dùng K hiện tại. Paid chưa có lịch sử thì dùng cấu hình K mặc định và ghi rõ nguồn. Free tính theo cơ chế Free hiện có, với K đã học hiển thị như thông tin tham khảo. Khi không có gói hiệu lực, UI hiển thị trạng thái chưa áp dụng. Số phút ví dụ là thời lượng công việc trước bước chia khung và làm tròn lịch.
3. **Phiên theo buổi.** Giữ quy tắc FR-18. Nhóm theo giờ bắt đầu trong múi giờ người dùng. Hiện số phiên đạt trên số đủ điều kiện. Nhãn quan sát mô tả kết quả phiên đã ghi nhận. Điểm mà planner ưu tiên hiện là điểm chung theo giờ từ hồ sơ giờ hiệu quả. Ưu tiên theo loại việc chỉ được hiển thị là đang áp dụng khi có thay đổi planner tương ứng.
4. **Lần học gần nhất.** Dùng cùng ước tính 60 phút để tính ví dụ theo K cũ và K mới. Nếu gói hiện tại chỉ cho xem K, ghi đây là tác động tham khảo. Tách số phút của task nguồn khỏi ví dụ 60 phút để người dùng biết task nào đã xảy ra và số nào là minh họa. Trường thời điểm lấy từ bản ghi học K.

5. **Cặp thời lượng gần đây.** Dùng thời điểm ghi log để chọn ba mẫu mới nhất trong kỳ và loại việc đã chọn. Thời gian thực tế là tổng phút của các phiên hợp lệ đã dùng khi học K. Ngày hoàn thành có thể hiển thị ở chi tiết task khi cần đối chiếu. Khi chưa có cặp hợp lệ, hiện trạng thái rỗng.
6. **Nhịp làm việc.** Dùng giờ địa phương của tài khoản và chỉ tính ngày có phiên cá nhân hợp lệ. Lấy giờ bắt đầu sớm nhất và giờ kết thúc muộn nhất trên từng ngày, sau đó lấy trung vị của hai dãy giờ riêng. Phiên qua nửa đêm được cắt tại biên ngày địa phương. Dùng những ngày đã kết thúc để giờ phiên cuối của hôm nay không bị tính sớm. Ngưỡng hiển thị đề xuất là **5 ngày có ghi nhận**. Nhãn UI là **phiên đầu ghi nhận** và **phiên cuối ghi nhận**. Hai mốc này mô tả thời gian có dữ liệu trên app.
7. **Phát hiện khoảng nghỉ và áp dụng (giai đoạn sau).** Tìm khoảng ngắt lặp lại quanh buổi trưa giữa hai phiên, loại khoảng trùng lịch bận đã biết và tính số ngày lặp lại. UI hỏi người dùng có muốn dùng khung đó làm giờ nghỉ. Tương tự, có thể đề xuất đổi giờ bắt đầu hoặc kết thúc. Sau xác nhận, lưu thiết lập theo phạm vi được chọn và dùng nó cho đề xuất mới. Kiểm tra khả năng lưu giờ nghỉ riêng theo tài khoản với Backend trước, vì planner hiện đọc giờ nghỉ trưa từ cấu hình chung.

### Nơi triển khai

- **Domain và application:** Dùng lại hàm tính thời lượng và quy tắc gói của bộ xếp lịch. Thêm dữ liệu cần trả cho Work Profile.
- **Repository:** Tính trung vị chênh lệch ngay trên các cặp bản ghi. Đọc tối đa ba cặp gần đây cho loại việc được chọn. Dùng lại cách xác định gói hiệu lực.
- **API và FE:** Mở rộng response theo hướng thêm trường. Cập nhật `docs/work-profile-frontend.md` với kiểu dữ liệu, ví dụ và trạng thái rỗng. FE dùng loại việc theo query để mở đúng ngữ cảnh khi điều hướng từ một đề xuất lịch.

## 3. Test

| ID | Tầng | Tình huống | Kết quả mong đợi | AC |
|---|---|---|---|---|
| T1 | Domain/SQL | Cặp (20, 40), (60, 62), (100, 100) | Trung vị chênh lệch là 2 phút. Giữ số mẫu và hai trung vị gốc. | AC2 |
| T2 | API/Application | Paid có K, paid chưa học, Free, tài khoản không có gói hiệu lực | Phút ví dụ và trạng thái phù hợp với cơ chế xếp lịch từng trường hợp. | AC1 |
| T3 | API/UI | Đổi 30/90 ngày, đổi loại việc, loại việc chỉ có ít phiên | Số liệu đúng cửa sổ, nhãn thiếu mẫu và nguồn dữ liệu rõ ràng. | AC2, AC3 |
| T4 | API/UI | Cập nhật K từ 1,30 lên 1,44, task nguồn còn truy cập được hoặc đã mất | Ví dụ 60 phút tính ra 78 và 87 phút với trường hợp có áp dụng K. Liên kết task chỉ hiện khi còn truy cập được. | AC4 |
| T5 | API/SQL | Token thiếu, tài khoản khác, response cho FE cũ | Xác thực và phạm vi dữ liệu đúng. Các trường response cũ vẫn dùng được. | AC5 |
| T6 | API/UI | Ba việc cùng loại có nhiều phiên đã xác nhận và một phiên chưa xác nhận | Hiện cặp thời lượng từ log hợp lệ, đúng loại việc, đúng kỳ và đúng thứ tự gần nhất. | AC6 |
| T7 | Domain/API | Giờ Việt Nam, ngày rỗng, phiên qua nửa đêm và ngày hiện tại chưa kết thúc | Tính trung vị theo ngày địa phương, đúng số ngày có ghi nhận và đúng trạng thái thiếu mẫu. | AC7 |
| T8 | UI/Planner (giai đoạn sau) | Khoảng ngắt trùng họp hoặc khoảng ngắt lặp lại, người dùng xác nhận đề xuất | Lọc khoảng bận. Sau xác nhận, đề xuất mới áp dụng đúng khung và giải thích nguồn. | AC8 |

## 4. Các bước code

- [x] **1.** Thêm trung vị chênh lệch theo từng việc và ví dụ cặp gần đây. Kiểm tra SQL với dữ liệu mẫu.
- [x] **2.** Thêm ví dụ thời lượng, nguồn, trạng thái áp dụng và tác động của lần học gần nhất. Kiểm tra các gói và hợp đồng tương thích.
- [x] **3.** Thêm thống kê nhịp làm việc theo ngày. Kiểm tra biên ngày và gắn nhãn số mẫu.
- [x] **4.** Cập nhật tài liệu bàn giao và triển khai các khối UI theo thứ tự trên. Kiểm tra bộ lọc, trạng thái rỗng và deep link theo loại việc.
- [ ] **5.** Demo bằng tài khoản mẫu có lịch sử. Chỉ vào thời lượng hiện tại, hoàn thành một việc cùng loại, tải lại hồ sơ và đối chiếu thay đổi với đề xuất lịch tiếp theo.

- [ ] **Giai đoạn sau.** Phát hiện khoảng nghỉ lặp lại và xác nhận qua Settings trước khi áp dụng vào đề xuất mới.

## 5. Nhật ký thay đổi

| Ngày | Thay đổi | Lý do |
|---|---|---|
| 2026-12-10 | Hoàn tất API nền tại `c854c58` | 2.655 pytest đạt, Ruff đạt và PostgreSQL 16 local xác minh trung vị, bộ lọc và phạm vi theo chủ. |
| 2026-12-10 | Viết lại plan nâng cấp | Ưu tiên quyết định xếp lịch mà người dùng nhìn thấy. Bổ sung chỉ số theo cặp, trạng thái áp dụng và tác động của lần học. |
| 2026-12-10 | Bổ sung Công việc gần đây và Nhịp làm việc | Hiện cặp ước tính/thực tế, giờ bắt đầu/kết thúc ghi nhận và cách xác nhận thói quen trước khi áp dụng. |
| 2026-12-10 | Triển khai API nâng cấp và màn hình web | 2.662 pytest, Ruff, PostgreSQL 16 local, build FE, lint file FE sửa và Chrome với dữ liệu giả đều đạt. |
