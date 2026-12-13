# Kịch bản test Chat AI dự án cá nhân

Dùng một dự án thử tên **Website phòng khám**. Để trống deadline lúc đầu. Chuẩn bị một file `brief.txt` với nội dung như “Trang đặt lịch khám cần cho khách chọn bác sĩ và ngày khám. Phòng khám cần màn hình quản lý lịch hẹn.” Dùng dữ liệu giả khi chia sẻ file.

| Bước | Nhắn hoặc thao tác | Kết quả cần thấy |
|---|---|---|
| 1. Bàn bạc | `Tụi mình đang thiếu thông tin gì để lên kế hoạch cho website phòng khám?` | Chat trả lời và hỏi ngắn về phần còn thiếu. |
| 2. Khung sơ bộ | `Cứ lên khung mẫu trước giúp tui` | Có bản nháp và cảnh báo cần lưu hạn dự án. Bấm Áp dụng khi chưa có hạn phải bị chặn. |
| 3. Lưu quyết định | `Chốt: Thanh toán = không làm thanh toán online` | Chat xác nhận đã lưu. Mở **cuộc trò chuyện mới trong cùng dự án** rồi hỏi `Phần thanh toán của dự án đã chốt như thế nào?` và kiểm tra AI nhắc đúng quyết định. |
| 4. Cập nhật | `Chốt: Thanh toán = thêm thanh toán qua QR` | Hỏi lại trong một chat mới. AI dùng giá trị mới. |
| 5. Chia sẻ tài liệu | Đính kèm `brief.txt` từ máy và gửi `Dùng file này cho cả dự án` | Chat xác nhận đã chia sẻ. Mở chat mới và hỏi `File brief yêu cầu khách chọn gì khi đặt lịch khám?` để kiểm tra nội dung. |
| 6. Lập kế hoạch và xếp lịch | Lưu hạn dự án trong tương lai. Gửi `Bạn có thể lên kế hoạch giúp tui không?`. Duyệt bản nháp rồi bấm **Áp dụng & xếp lịch** | Việc mới xuất hiện trong dự án, các slot đề xuất có giờ cụ thể. Sau khi xác nhận lịch, xem kết quả ở **Schedule & Tasks**. |
| 7. Ngày bận | Chọn một ngày đang có slot của dự án trong cửa sổ xếp lịch, còn trước hạn. Nhắn `Ngày YYYY-MM-DD mình bận cả ngày`, thay bằng ngày đã chọn | Chat hiện giờ cũ → giờ mới hoặc số khung chưa tìm được. Mở Schedule để thấy các thay đổi đang ở dạng xem trước. |
| 8. Đổi hạn hoặc bỏ việc | Dùng đúng tên một việc chưa bắt đầu. Nhắn `Xem trước đổi hạn: TÊN VIỆC = YYYY-MM-DD` hoặc `Xem trước bỏ việc: TÊN VIỆC` | Chat nêu hạn cũ/mới hoặc các giờ bị ảnh hưởng. Việc đã hoàn thành được bảo vệ. Áp dụng từng thay đổi trên trang công việc hoặc lịch nếu cần. |

## Kiểm tra thêm

- **Work Profile.** Dùng tài khoản Premium có ít nhất 5 phiên phù hợp ở một buổi cho từng loại việc. Tạo hai task linh hoạt thuộc hai loại có thói quen khác nhau, rồi dùng **Auto-schedule** ở **Schedule & Tasks** với lịch còn đủ chỗ. Xem khung giờ và lý do đề xuất. Luồng **Áp dụng & xếp lịch** của bản nháp ưu tiên giữ thứ tự công việc.
- **Web và mobile.** Thử câu bàn bạc ngắn trên web và một câu hỏi trên AI Assistant mobile. Nếu gặp 502, ghi giờ xảy ra và luồng đang test để đối chiếu log Azure cho lỗi Gemini và kết quả fallback Groq.
