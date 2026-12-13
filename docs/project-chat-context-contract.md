# Ngữ cảnh dùng chung cho Chat AI dự án

Bản triển khai trong AI repo · 2026-12-13

## Dùng trong bản hiện tại

| Thao tác trong chat dự án cá nhân | Kết quả |
|---|---|
| `Chốt: Thanh toán = bỏ thanh toán online` | Lưu quyết định theo chủ đề. Mở chat khác trong cùng dự án để dùng lại. |
| `Chốt: Thanh toán = thêm thanh toán qua QR` | Cập nhật quyết định của cùng chủ đề. |
| Đính kèm một file từ máy và gửi `Dùng file này cho cả dự án` | Tạo bản tóm tắt dùng chung. Nếu tên và nội dung đưa vào bước tóm tắt vẫn giống lần chia sẻ hiện tại, dùng lại bản đã lưu. |
| `Ngừng chia sẻ file: brief.txt` | Ngừng đưa bản tóm tắt dùng chung vào prompt. Tệp gốc vẫn thuộc lịch sử chat đã đính kèm. |

Các thao tác trên dùng API và giao diện chat hiện có. Dữ liệu xác nhận từ lệnh chat nằm trong `ChatMessage.ProposalJson` với phiên bản `project_chat_command_v1`, nên bản này không cần migration. Mỗi lượt nạp tối đa 12 mục đang có hiệu lực gần nhất. Khi chia sẻ file dài, bản tóm tắt có thể chỉ dựa trên phần trích giới hạn và chat có thông báo. Tệp từ thư viện tiếp tục dùng luồng quyền và truy xuất hiện có.

### Bản nháp dùng lịch và dữ liệu cá nhân

- AI Chat đọc giờ làm, giờ hiệu quả và thời gian bận đã lưu ở các dự án cá nhân, nhóm và lịch đồng bộ. Các khoảng bận chồng nhau được gộp trước khi tính giờ rảnh.
- AI nhận tối đa ba ví dụ đã hoàn thành khớp từ khóa. Mỗi ví dụ gửi nhóm công việc, thời lượng ước tính và thực tế. Các tiêu đề công việc cũ và tên sự kiện lịch không được gửi trong phần dữ liệu mới này.
- Bản nháp vẫn giữ thời lượng gốc. Code áp dụng K theo loại việc để tính số giờ dự kiến và cảnh báo khi vượt quỹ giờ rảnh. Khi có deadline, phạm vi đọc lịch tối đa 90 ngày. Nếu không có deadline, mặc định dùng cửa sổ đề xuất lịch hiện tại. Bản nháp chỉ dùng số đã đo để so với hạn khi lịch được đọc đến hạn đó.
- Web hiển thị cảnh báo qua trường `draft.warnings` hiện có. Người dùng chỉ thấy đề xuất lịch cụ thể khi chạy bước xếp lịch.

### Điều khiển bằng câu chat

| Tin nhắn | Kết quả |
|---|---|
| `Bạn có thể lên kế hoạch giúp tui không?` | Tạo bản nháp hoặc hỏi thêm nếu thiếu dữ liệu thiết yếu. |
| `Cập nhật bản nháp giúp mình` | Tạo phiên bản nháp mới để duyệt. |
| `Cứ lên khung mẫu trước giúp tui` | Cho xem khung sơ bộ có ghi giả định. Nếu dự án chưa có hạn, các mốc để trống hạn. Lưu hạn dự án trước khi áp dụng. |
| `Giúp tui xếp lịch cho dự án` | Hướng dẫn tạo nháp, duyệt nháp hoặc mở Auto-schedule, tùy dữ liệu hiện có. |
| `Xếp lịch như thế nào?` | Giữ chế độ bàn bạc. |

API trả bản nháp bằng cấu trúc hiện có. Riêng khung sơ bộ chưa có hạn, `milestone.deadline` trả `null`. Apply kiểm tra lại hạn trước khi ghi công việc.

### Xem trước thay đổi cho dự án đang chạy

| Tin nhắn | Kết quả |
|---|---|
| `Ngày 22/12 mình bận cả ngày` | Xem giờ cũ và giờ mới của các slot linh hoạt có thể dời trong dự án này. Nếu thiếu chỗ trước hạn, chat hiện số slot chưa xếp được. |
| `Xem trước bỏ việc: Dựng trang` | Kiểm tra trạng thái việc và số slot tương lai. Chat hướng dẫn dùng Skipped để giữ lịch sử. |
| `Xem trước đổi hạn: Dựng trang = 2026-12-30` | Xem hạn cũ, hạn mới và số slot có thể nằm sau hạn mới. |

Xem trước dùng dữ liệu lịch hiện có và lưu phản hồi trong chat. Việc đã xong, lịch cố định, lịch nhóm và lịch dự án khác không thuộc phạm vi đổi. Người dùng áp dụng từng thay đổi trên trang công việc hoặc lịch. Việc tạo mới vẫn dùng bản nháp và nút Apply hiện có.

## Thiết kế mở rộng

Phần dưới ghi lại đề xuất ban đầu cho trường hợp nhóm cần màn hình quản lý riêng và chia sẻ tài liệu thư viện. Các bảng và API mới mô tả bên dưới chưa được đưa vào bản hiện tại.

## Hiện trạng

- Mỗi lượt chat đọc lại thông tin dự án hiện tại, gồm mô tả và deadline. Web đã có thao tác duyệt đề xuất sửa thông tin dự án qua API Backend. Nếu một yêu cầu đã được lưu vào mô tả dự án, chat mới đã có thể đọc mô tả đó.
- Lịch sử, bản nháp, ghi chú bàn bạc và tài liệu chat hiện được truy xuất theo từng cuộc trò chuyện. Checklist do AI tạo cũng chưa có trạng thái được người dùng xác nhận theo từng mục.
- Chat hiện có giới hạn văn bản gửi vào prompt. Tài liệu từ thư viện còn được kiểm tra quyền AI của dự án và bỏ qua khi liên kết tài liệu đã mất. Các kiểm tra này vẫn áp dụng cho nội dung tóm tắt.

## Dữ liệu đề xuất

| Dữ liệu | Nơi lưu | Cách dùng |
|---|---|---|
| Mô tả, deadline, mốc và việc hiện tại | Bảng dự án và công việc hiện có | Đọc lại mỗi lượt. Dùng dữ liệu hiện tại để biết việc nào đã tồn tại và trạng thái của nó. |
| Quyết định đã xác nhận | Bảng mới theo dự án, tên đề xuất `ProjectChatDecision` | Lưu từng mục đã chấp nhận hoặc bác bỏ. Chat mới trong cùng dự án đọc trạng thái hiện hành. |
| Tóm tắt tài liệu | Bảng mới theo file và nội dung, tên đề xuất `ProjectChatDocumentDigest` | Tái sử dụng bản tóm tắt theo phiên bản. Kiểm tra nguồn và quyền trước khi gửi vào AI. |
| Tin nhắn và bản nháp | Các bảng chat hiện có | Đọc các lượt gần nhất theo cuộc trò chuyện. Bản nháp chưa duyệt vẫn thuộc cuộc trò chuyện đó. |

### Quyết định dự án

- Mỗi bản ghi có ID, `ProjectId`, tên mục, nội dung ngắn, trạng thái `Accepted` hoặc `Rejected`, phiên bản, thời điểm cập nhật và ID tin nhắn nguồn nếu có. Dùng ID ổn định để sửa đúng mục khi người dùng đổi ý. Trả về xung đột nếu request gửi phiên bản cũ.
- AI có thể đề xuất mục cần ghi nhớ. Người dùng bấm xác nhận hoặc bác bỏ trên UI để lưu. Khi người dùng bỏ một task khỏi bản nháp, mặc định chỉ bỏ khỏi bản nháp đó. Người dùng có thể chọn ghi nhớ riêng nếu muốn bỏ hẳn yêu cầu.
- Đọc và ghi theo chủ dự án, cùng phạm vi chat dự án cá nhân hiện có. Nếu một quyết định mâu thuẫn với dữ liệu dự án đã lưu, AI hiển thị khác biệt để người dùng xử lý trước khi sửa kế hoạch.

### Tóm tắt tài liệu

- Cache theo dự án, loại nguồn, tham chiếu tài liệu hoặc tệp chat, dấu vân tay nội dung và phiên bản cách tóm tắt. Lưu bản tóm tắt ngắn theo cấu trúc mục tiêu, đầu ra, ràng buộc và mốc thời gian. Giữ thông tin nguồn để mở lại khi cần.
- Tài liệu chọn từ thư viện được dùng trong chat mới nếu nguồn vẫn tồn tại, đúng phiên bản và dự án còn quyền cho AI đọc. Nếu Backend chưa có dấu phiên bản đáng tin cậy, lấy dấu vân tay từ nội dung nguồn trước khi dùng lại.
- Tệp tải trực tiếp giữ phạm vi cuộc trò chuyện mặc định. Web có thể cho người dùng chọn dùng bản tóm tắt của tệp cho mọi chat trong dự án. Khi bỏ chia sẻ hoặc xóa nguồn, ngừng lấy bản tóm tắt cho prompt.
- File ngắn dùng phần văn bản trong giới hạn prompt. Nếu tóm tắt file dài lỗi, lượt hiện tại có thể dùng phần trích ngắn trong giới hạn và thông báo nếu thiếu nội dung. Lượt sau thử tạo lại bản tóm tắt có kiểm soát. Tạo tóm tắt ngoài transaction và dùng khóa duy nhất khi lưu để xử lý hai request cùng file.
- Che dữ liệu liên hệ bằng cơ chế hiện có trước các lời gọi LLM, gồm lời gọi tạo tóm tắt. Giới hạn phần context đưa vào và không trả văn bản trích xuất qua API.

## Hợp đồng API đề xuất

| API | Vai trò |
|---|---|
| `POST /chat/conversations/{id}/messages` và `/messages/files` | Giữ request/response hiện có. AI tự nạp thông tin dự án và các quyết định có hiệu lực. Có thể bổ sung danh sách đề xuất lưu quyết định dưới dạng trường tùy chọn. |
| `GET /chat/projects/{id}/context` | Trả danh sách quyết định hiện hành và thông tin tài liệu dùng chung cho Web. Payload gồm metadata và trạng thái để điều khiển UI. |
| `POST /chat/projects/{id}/context/decisions` | Tạo quyết định mới hoặc cập nhật một mục đã có bằng ID và phiên bản. Kiểm tra quyền theo dự án và kiểm tra tin nhắn nguồn thuộc cùng dự án nếu có. |
| `PATCH /chat/projects/{id}/context/attachments/{attachment_id}` | Bật hoặc tắt chia sẻ bản tóm tắt tệp chat trong dự án. Xác minh tệp nguồn thuộc đúng dự án và quyền của người gọi. |

Các endpoint mới là tên đề xuất. Chưa có client nào phụ thuộc vào chúng.

## Bàn giao và test

1. Backend và AI chốt repo sở hữu migration, quyền ghi của AI service, quy tắc xóa liên kết và cách nhận biết phiên bản tài liệu thư viện. Chạy migration trên DB test trước khi bật API.
2. AI bổ sung repository và luồng ghi quyết định có xác nhận. Test mở chat khác, đổi ý, truy cập khác dự án, phiên bản cũ và dữ liệu chat đã có trước khi nâng cấp.
3. AI tích hợp tóm tắt và đo lượng token trên cùng file qua nhiều lượt chat. Tính cả chi phí lượt tạo tóm tắt đầu tiên. Test lại khi file bị thay, xóa, tắt quyền hoặc bỏ chia sẻ.
4. Web gắn thao tác xác nhận quyết định và chia sẻ tệp theo API. Chạy thử một brief có file, chốt một yêu cầu, đổi ý rồi mở chat khác để kiểm tra phản hồi bám vào quyết định mới nhất.
