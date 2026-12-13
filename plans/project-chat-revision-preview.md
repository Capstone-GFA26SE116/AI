# Xem trước thay đổi cho dự án đang chạy

Trạng thái: Triển khai phần xem trước · Cập nhật: 2026-12-13

## 0. Mục tiêu

- [x] Từ chat dự án cá nhân, xem trước việc cần bỏ, đổi hạn hoặc dời slot vì bận.
- [x] Giữ việc đã xong, lịch cố định, lịch nhóm và phiên đang làm. Đề xuất khung mới trong giờ làm và trước hạn. Giữ nguyên bản ghi cho tới khi người dùng áp dụng bằng luồng hiện có.

## 1. Bên ngoài

- Dùng API chat và ô chat hiện có. Trả bản xem trước dạng tin nhắn có tên việc và thời gian cũ/mới.
- Backend hiện có endpoint sửa từng việc hoặc slot. Áp dụng cả bản xem trước từ chat cần hợp đồng kiểm tra phiên bản và kết quả khi một phần không còn hợp lệ. Giai đoạn này dùng thao tác xác nhận hiện có trên trang dự án hoặc lịch.

## 2. Bên trong

- Đọc việc theo dự án đã xác thực và lấy giờ bận của tài khoản qua bộ đề xuất dời lịch hiện có. Thời gian của việc/dự án khác chỉ dùng làm ràng buộc.
- Khi bận một ngày, lọc các slot linh hoạt của đúng dự án, đề xuất giữ nguyên thời lượng và chuyển sau ngày bận. Bỏ qua việc đã xong, slot cố định hoặc phiên đã bắt đầu. Nêu rõ slot chưa tìm được chỗ.
- Từ chối chọn khi một tên khớp nhiều việc. Hiện các slot có thể cần đối chiếu khi đổi hạn hoặc bỏ việc.

## 3. Test

- Phân quyền theo dự án, việc trùng tên, việc đã xong, đổi hạn có slot sau hạn.
- Ngày bận có lịch dự án khác và lịch cố định. Chỉ đề xuất dời slot của dự án hiện tại. Khi hết chỗ trước hạn, hiện cảnh báo. Kiểm tra không có bản ghi việc hoặc slot được ghi từ luồng xem trước.

## 4. Các bước code

- [x] Kết nối truy vấn việc và bộ dời lịch vào chat. Thêm test hồi quy.
