# Project Chat và xếp lịch — Kế hoạch sửa lỗi

Trạng thái: Nháp · Branch dự kiến: `fix/project-chat-reliability-and-planning` · Cập nhật: 2026-12-13

## 0. Mục tiêu

- **Làm gì:** Ổn định AI Chat trên web/mobile, giữ bối cảnh theo dự án và giúp người dùng tạo hoặc sửa kế hoạch rồi xếp lịch.
- **Ai gọi, khi nào:** Người dùng mở chat dự án, nhắn tin, đính kèm tài liệu, duyệt bản nháp hoặc yêu cầu đổi lịch. AI Assistant trên mobile dùng chung phần xử lý lỗi nhà cung cấp.
- **Tiêu chí xong:**
  - [ ] **AC1 — Lỗi 502.** Phân biệt hết hạn mức Gemini, timeout, lỗi nhà cung cấp, phản hồi sai cấu trúc và lỗi lấy tài liệu. Khi Gemini lỗi tạm thời và Groq được cấu hình, fallback hoạt động trong giới hạn thời gian của yêu cầu. Khi cả hai lỗi, người dùng nhận thông báo phù hợp và có thể thử lại mà không tạo dữ liệu trùng.
  - [ ] **AC2 — Nhớ theo dự án.** Chat mới cùng dự án đọc được yêu cầu đã chốt, nội dung đã bác bỏ và tóm tắt tài liệu còn quyền truy cập. Quyết định mới có thể thay quyết định cũ. Dự án khác và tài khoản khác được cách ly.
  - [ ] **AC3 — Giảm token tài liệu.** File dài được tóm tắt và tái sử dụng theo phiên bản. Có số liệu token trước/sau trên cùng kịch bản và kiểm tra bản tóm tắt còn đúng yêu cầu, ràng buộc và deadline.
  - [ ] **AC4 — Cá nhân hóa.** Khi có dữ liệu, bản nháp xét giờ rảnh, giờ làm hiệu quả, K theo loại việc và các việc tương tự. Nếu khối lượng vượt số giờ rảnh khả dụng, hiển thị cả hai số và nêu lựa chọn để người dùng điều chỉnh.
  - [ ] **AC5 — Sửa kế hoạch đang chạy.** Xem trước các thao tác thêm, thay, hủy việc chưa xong hoặc đề xuất đổi hạn. Giữ lịch sử và khóa các việc đã hoàn thành. Chỉ ghi sau khi xác nhận.
  - [ ] **AC6 — Chat linh hoạt.** Nhận diện được ý định bàn bạc, lên khung sơ bộ, cập nhật kế hoạch hoặc xếp lịch. Người dùng có thể bấm nút để chọn rõ hành động. Khi thiếu dữ liệu quan trọng, hỏi tối đa hai câu hoặc tạo bản nháp có giả định nếu người dùng yêu cầu.
  - [ ] **AC7 — Khung giờ lặp.** Tái hiện ca lịch trống xếp hàng loạt lúc 9:00. Sửa thứ tự ưu tiên nếu lịch đề xuất bỏ qua lựa chọn phù hợp hơn. Lịch lặp 9:00 vẫn hợp lệ khi phù hợp giờ làm, deadline và ưu tiên của người dùng.
- **Ngoài phạm vi:** Huấn luyện lại Gemini, đổi nhà cung cấp mặc định, thiết kế lại toàn bộ mobile hoặc tự ghi thay đổi lên lịch khi chưa được duyệt.

## 1. Bên ngoài — nói chuyện với ai

### API

| Method | Endpoint | Request | Response | Lỗi |
|---|---|---|---|---|
| POST | `/chat/conversations/{conversation_id}/messages` và `/messages/files` | Tin nhắn, file và chế độ hiện có | Phản hồi hiện có. Đề xuất bổ sung ý định, giả định và thay đổi cần duyệt | Giữ tương thích mã HTTP, bổ sung mã lỗi dễ xử lý nếu cần |
| POST | Luồng Apply draft hiện có | Bản nháp, phần người dùng giữ lại và phiên bản dữ liệu được duyệt | Thay đổi đã áp dụng hoặc yêu cầu tải lại khi dữ liệu đổi | Quyền, xung đột phiên bản, thao tác không hợp lệ |
| POST | `/assistant/turn` | Giọng nói đã chuyển thành chữ hoặc tin nhắn | Phản hồi hiện có, thống nhất thông báo khi AI tạm thời không khả dụng | Phân biệt quota của app và lỗi nhà cung cấp |
| Hiện có | API đề xuất và xác nhận lịch | Công việc hợp lệ và khung giờ đã chọn | Lịch đề xuất, cảnh báo và lý do chọn giờ | Kiểm tra lại khi lịch bận hoặc dữ liệu đổi trước lúc ghi |

### Database

- Đọc dự án, milestones, việc và trạng thái, chat, tài liệu, lịch bận đa dự án, giờ làm, hồ sơ làm việc và lịch sử liên quan qua cơ chế phân quyền hiện có.
- Tái sử dụng lịch sử chat và bản nháp hiện có. Thiết kế dữ liệu dùng chung theo dự án cho quyết định đã xác nhận và tóm tắt tài liệu. Chốt schema, migration, cách vô hiệu hóa khi đổi quyền/xóa file cùng Backend trước khi code.
- Khi áp dụng thay đổi nhiều bản ghi, dùng cơ chế giao dịch và chống áp dụng trùng của luồng ghi. Kiểm tra quyền và phiên bản dữ liệu tại thời điểm lưu.

### Dịch vụ khác

- Azure App Service và log để xác định nguyên nhân 502 trên bản deploy.
- Gemini và fallback Groq đã có trong code. Kiểm tra cặp cấu hình model/key trên Azure qua trạng thái có hoặc thiếu, tránh ghi giá trị bí mật vào log.
- FE web cần hiển thị giả định, cảnh báo tải, phần thay đổi cần duyệt và lỗi dễ hiểu. Mobile kiểm tra lỗi/fallback của Assistant với API hiện có. Soạn hợp đồng tích hợp cho FE trước khi bàn giao.

## 2. Bên trong — logic

### Code nằm ở đâu

- `api/routes/project_chat.py`, `api/routes/assistant.py`, `api/deps.py`, `application/llm_chat.py` và `infrastructure/llm/` cho lỗi, timeout và fallback.
- `application/use_cases/send_project_chat_message.py`, `application/project_chat_writer.py` và `infrastructure/db/project_chat_repository.py` cho context, file, ý định và bản nháp.
- `application/use_cases/get_work_profile.py`, các repository lịch rảnh và tìm việc tương tự cho dữ liệu cá nhân.
- `domain/planner.py` và luồng đề xuất lịch hiện có cho cách chọn giờ. Phối hợp Backend ở luồng sửa task, milestone và time slot.

### Luồng xử lý

1. **Ổn định 502.** Tái hiện trên web và mobile bằng câu ngắn, sau đó thử web có file. Đối chiếu request ID, thời gian từng lần gọi, mã lỗi Gemini, kết quả Groq và nguồn 502 từ app hoặc Azure. Khi cần, chỉnh retry có giới hạn, tôn trọng thời gian chờ của nhà cung cấp và dành thời gian cho fallback. Đo lỗi trên staging trước khi quyết định trả phí.
2. **Dùng chung bối cảnh dự án.** Mỗi lượt lấy quyết định đang có hiệu lực, dữ liệu dự án mới nhất, tóm tắt cuộc chat hiện tại và vài lượt gần nhất. Ghi quyết định khi người dùng nói rõ hoặc chấp nhận thay đổi. Việc bỏ một task khỏi bản nháp cần phân biệt với việc bác bỏ hẳn yêu cầu đó để tránh AI ghi nhớ sai.
3. **Tóm tắt file.** Dùng file ngắn trong giới hạn context. Với file dài, tạo bản tóm tắt một lần theo nội dung và phiên bản, giữ các yêu cầu chính, mốc bàn giao và ràng buộc. Khi nghiệp vụ cần chi tiết, lấy lại đoạn liên quan sau khi kiểm tra quyền. File đổi, bị xóa hoặc mất quyền thì phần trích và tóm tắt cũ hết hiệu lực.
4. **Lập kế hoạch theo bối cảnh.** Backend/AI service tính số giờ trống từ giờ làm, lịch bận, múi giờ và deadline, hợp nhất các khoảng bận chồng nhau. Dùng K theo loại việc ở bước tính thời lượng dự kiến theo quy tắc hiện có, tránh áp dụng hai lần. LLM dùng dữ liệu đã tính để đề xuất công việc và giải thích, còn bộ xếp lịch kiểm tra khung giờ cụ thể.
5. **Nhận diện ý định và tạo bản nháp.** Nút thao tác rõ ràng được ưu tiên. Nếu người dùng xin khung mẫu khi thiếu brief, nêu giả định. Nếu thiếu deadline, có thể cho xem bản nháp sơ bộ và yêu cầu bổ sung trước khi xếp lịch khi quy tắc hiện tại yêu cầu. Với cấu trúc đã có, đề xuất cập nhật theo ID để hạn chế tạo trùng.
6. **Sửa có duyệt.** Bản xem trước hiển thị việc mới, việc bị thay/hủy, hạn cũ và hạn mới. Kiểm tra lại trạng thái và xung đột khi Apply. Yêu cầu như “ngày 22/12 tôi bận” tạo đề xuất dời slot, giữ nguyên task; yêu cầu bỏ phạm vi dự án tạo đề xuất sửa kế hoạch.
7. **Kiểm tra lịch 9:00.** Code hiện ưu tiên ngày ít việc và dùng giờ sớm nhất để phân xử khi các tiêu chí khác bằng nhau. Thu log lựa chọn của ca tái hiện để kiểm tra giả thuyết này. So sánh lịch dồn đầu ngày với phương án xếp theo giờ hiệu quả và khối lượng từng ngày. Chọn quy tắc theo ngày rảnh, độ gấp và sở thích của người dùng. Không đảo giờ ngẫu nhiên. Giải thích lý do nếu 9:00 vẫn là lựa chọn phù hợp.

### Luật & trường hợp đặc biệt

- Bảo toàn lịch cố định, lịch bận, deadline, múi giờ và các điều kiện đặt slot hiện hành. Nếu thiếu chỗ, hiển thị phần chưa xếp và lý do.
- Xử lý bối cảnh cũ thiếu dữ liệu, tài liệu thay đổi giữa hai lượt, người dùng đổi ý, deadline sắp tới và nhiều yêu cầu Apply đồng thời.
- Log lỗi và số liệu token theo luồng/provider, tránh log prompt, nội dung file, token đăng nhập và API key.

## 3. Test

| ID | Tầng | Tình huống | Kết quả mong đợi | AC |
|---|---|---|---|---|
| T1 | Unit/API + staging web/mobile | Gemini trả 429, timeout hoặc lỗi 5xx. Groq thành công hoặc cũng lỗi | Đúng tuyến fallback và mã nguyên nhân. Phản hồi trong giới hạn chờ. Log khớp yêu cầu | AC1 |
| T2 | API | JSON sai, tải tài liệu lỗi, người dùng bấm thử lại | Thông báo đúng loại lỗi. Bản nháp và dữ liệu ghi không trùng | AC1 |
| T3 | Integration | Chốt A, bỏ B, mở chat khác cùng dự án, sau đó đổi ý về B. Thử truy cập từ dự án/tài khoản khác | Đọc đúng quyết định mới nhất và giữ đúng phạm vi quyền | AC2 |
| T4 | Integration | Gắn file dài, chat tiếp và mở chat mới. Sau đó sửa, xóa hoặc thu hồi quyền | Giảm token trên cùng kịch bản. Tóm tắt đúng phiên bản và quyền | AC2, AC3 |
| T5 | Unit/API | Lịch bận chồng nhau, nhiều dự án, thiếu lịch sử cá nhân hoặc vượt quỹ giờ | Giờ rảnh không bị trừ hai lần. K không nhân hai lần. Cảnh báo nêu giờ cần và giờ có | AC4 |
| T6 | Integration | Thay việc trễ, hủy việc chưa làm, sửa hạn, đụng việc đã xong, dữ liệu đổi khi duyệt, gửi Apply trùng | Xem trước đúng. Bảo toàn việc đã xong và lịch sử. Lưu một lần hoặc yêu cầu tải lại | AC5 |
| T7 | API/web | Brief mơ hồ, xin khung mẫu, bấm nút tạo nháp, yêu cầu dời lịch do bận một ngày | Hỏi ngắn hoặc nêu giả định đúng trường hợp. Dời slot giữ nguyên task. Mọi thay đổi chờ duyệt | AC5, AC6 |
| T8 | Unit + staging | Lịch trống nhiều ngày, 9:00 là giờ tốt nhất, có giờ tốt hơn, lịch bận hoặc deadline sát | Chọn giờ theo cùng tiêu chí, giữ lịch cố định, giải thích ca giờ lặp và báo việc chưa xếp | AC7 |

## 4. Các bước code

- [ ] **1.** Ghi ca tái hiện và số đo gốc cho 502, token tài liệu và lịch 9:00. Sửa lỗi chung nhà cung cấp rồi thử trên staging web/mobile — T1, T2.
- [ ] **2.** Chốt tiêu chí ưu tiên khung giờ cùng nhóm, bổ sung ca lịch trống và chỉnh planner nếu xác nhận chọn giờ chưa phù hợp — T8.
- [ ] **3.** Chốt schema/API với Backend. Thêm bối cảnh dùng chung theo dự án, cập nhật quyết định và tóm tắt file theo phiên bản — T3, T4.
- [ ] **4.** Nạp dữ liệu Work Profile, lịch rảnh đa dự án và việc tương tự. Thêm cảnh báo quá tải, nhận diện ý định và nháp có giả định — T5, T7.
- [ ] **5.** Thêm bản xem trước và Apply cho cập nhật kế hoạch đang chạy. Kết nối đề xuất dời lịch — T6, T7.
- [ ] **6.** Bàn giao contract FE, bật thử trên staging và chạy lại ba luồng demo **chat mới vẫn nhớ → sửa có duyệt → xếp lịch**, cùng bài test 502 trên web/mobile. So sánh lỗi, token và lịch trước/sau rồi mới bật rộng.

## 5. Nhật ký thay đổi

| Ngày | Thay đổi | Lý do |
|---|---|---|
| 2026-12-13 | Tạo plan nháp cho bảy vấn đề | Tổng hợp góp ý AI System, ca lịch 9:00 và hiện tượng 502 trên web/mobile |
