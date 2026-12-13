# Ưu tiên buổi làm theo loại việc khi xếp lịch cá nhân

Trạng thái: Đã duyệt · Cập nhật: 2026-12-13

## 0. Mục tiêu

- [x] Dùng dữ liệu 90 ngày của Work Profile để ưu tiên khung giờ theo loại việc khi lịch có nhiều lựa chọn hợp lệ.
- [x] Giữ lịch bận, deadline, thứ tự công việc và phân bổ ngày của bộ xếp lịch. Dùng cách xếp hiện tại khi thiếu dữ liệu hoặc cách cá nhân hóa làm giảm phần việc xếp được.
- [x] Hiện lý do theo thói quen làm việc qua phần giải thích slot đang có.

## 1. Bên ngoài

- Dùng API xếp lịch cá nhân hiện có và truy vấn phiên làm việc của Work Profile. Thay đổi nằm trong AI repo.
- Chỉ bật cho các gói được cấu hình dùng giờ hiệu quả học từ lịch sử (mặc định Premium).

## 2. Bên trong

- Chia buổi và tính phiên đạt tiêu chí theo cùng logic Work Profile. Một buổi đủ tối thiểu 5 phiên và hơn một nửa đạt tiêu chí mới được xét. Chọn buổi có tỷ lệ cao nhất duy nhất. Nếu bằng nhau, dùng giờ hiệu quả chung.
- Ưu tiên phần thời lượng của slot nằm trong buổi được học, sau điều kiện lịch bận, deadline và các ưu tiên phân bổ ngày. Dùng cách cũ nếu ưu tiên mới làm giảm số phút xếp được của bất kỳ công việc nào so với kế hoạch cơ sở.

## 3. Test

- Hai loại việc có lịch sử sáng và chiều khác nhau được chọn đúng buổi. Thiếu mẫu, bằng điểm hoặc gói chưa hỗ trợ thì giữ lựa chọn chung.
- Cố định sự kiện, kiểm tra hạn sát, kiểm tra trường hợp lịch theo buổi làm công việc khác thiếu chỗ và đối chiếu lý do.

## 4. Các bước code

- [x] Trích thống kê dùng chung từ Work Profile. Nối dữ liệu vào xếp lịch, thêm lý do và chạy hồi quy.

## 5. Nhật ký thay đổi

| Ngày | Thay đổi |
|---|---|
| 2026-12-13 | Chốt quy tắc ưu tiên buổi làm theo loại việc. |
