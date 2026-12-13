# Hiểu yêu cầu tạo nháp và xếp lịch trong chat dự án

Trạng thái: Đã duyệt triển khai · Cập nhật: 2026-12-13

## 0. Mục tiêu

- [x] Nhận ra yêu cầu rõ ràng bằng tiếng Việt hoặc tiếng Anh về tạo, cập nhật bản nháp và đề nghị xếp lịch trong ô chat hiện có.
- [x] Khi người dùng xin khung sơ bộ, tạo bản xem trước có giả định và cho phép thiếu deadline. Áp dụng chỉ khi bổ sung được hạn hợp lệ.
- [x] Tin nhắn mơ hồ giữ luồng bàn bạc. Hướng dẫn thao tác phù hợp với công việc hoặc bản nháp đang có khi người dùng xin xếp lịch.

## 1. Bên ngoài

- Giữ API chat và nút Plan hiện có. Tin nhắn bàn bạc có yêu cầu tạo nháp rõ ràng có thể trả bản nháp cùng cấu trúc mà Web đang hỗ trợ.
- Giữ bước xác nhận Apply và xếp lịch hiện tại. Chat chỉ hướng dẫn ở bước yêu cầu xếp lịch, không ghi thay đổi lịch.

## 2. Bên trong

- Kiểm tra từ khóa ở đầu câu và ngữ cảnh cú pháp để nhận yêu cầu rõ ràng. Với phân tích, câu phủ định, trao đổi chung và yêu cầu dời lịch, giữ luồng bàn bạc.
- Chỉ bật chế độ sơ bộ với lời xin khung mẫu rõ ràng. Nếu dự án chưa lưu hạn, để trống hạn trong bản xem trước và báo cách bổ sung. Apply kiểm tra hạn trước mọi thao tác ghi.
- Xử lý yêu cầu xếp lịch rõ ràng bằng cách đọc trạng thái hiện có và gửi hướng dẫn. Bản nháp chưa lưu dẫn tới nút áp dụng và xếp lịch. Công việc đã lưu dẫn tới Schedule & Tasks. Dự án chưa có việc dẫn tới tạo nháp hoặc tạo việc.

## 3. Test

- Luồng bàn bạc, tạo nháp, cập nhật nháp, lời phủ định, xin khung mẫu và xin xếp lịch. Kiểm tra dữ liệu sau lượt chat trước và sau Apply.
- Bản nháp thiếu hạn bị từ chối khi Apply. Khi lưu hạn hợp lệ, có thể áp dụng cùng bản nháp.

## 4. Các bước code

- [x] Thêm nhận diện yêu cầu, bản xem trước sơ bộ và hướng dẫn xếp lịch. Chạy test API và hồi quy.
