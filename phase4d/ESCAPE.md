# 4D · Đổi điểm tiếp xúc của hai chi tiết khi style 14 bị kẹt

Đặt `IU_D_ESCAPE=1` **trước khi khởi động tiến trình** dùng thư viện mới.
Thư viện đọc cờ một lần khi chạy style 14 lần đầu. Mọi giá trị khác đều tắt.
Để quay về cách tìm kiếm cũ, bỏ cờ rồi khởi động lại tiến trình. Style 12
và các style khác giữ nguyên cách chọn phép di chuyển.

## Giả thuyết

Hai chi tiết đang ép nhau theo chiều dài có thể nằm gọn hơn nếu chúng
tiếp xúc ở độ cao khác. Chỉ dịch một chi tiết có thể làm nó đè lên chi
tiết kia trước khi bộ tối ưu liên tục tìm được cách dịch cả hai. Vì thế
phép này chọn đồng thời hai vị trí mới. Nó giữ nguyên danh tính, góc
xoay và nhóm, bỏ qua các chi tiết bị khóa và không tháo rồi xếp lại mảng.

## Cách thực hiện

1. Khi `stall == 4` và có từ 2 đến 256 chi tiết, dùng lại chi tiết mà
   `Neighborhood::choose` vừa chọn theo mức vi phạm. Tìm hàng xóm có
   hình chiếu theo chiều rộng chồng nhau và gần nhất theo khoảng cách
   Manhattan chuẩn hóa bằng kích thước hai hộp bao.
2. Thử sáu độ lệch theo chiều rộng, bằng ±35%, ±70% và ±100% độ lệch
   tối đa để hai hộp còn chạm hoặc chồng hình chiếu trong khổ vải.
   Lấy hai đầu khoảng cấm của `Band` làm điểm tiếp xúc theo chiều dài.
   Nếu hai hộp xếp chồng vừa khổ thì thử thẳng hàng ở độ lệch cực đại.
   Dịch cả cặp đến gần trung điểm cũ nhất trong giới hạn đang tìm.
3. Xếp hạng theo tổng bình phương độ xuyên vào các chi tiết còn lại
   từ `Projection`, cộng 0,001 lần bình phương độ lệch dọc và 0,00001
   lần tổng bình phương quãng dịch chuyển. Các trọng số là giả định thử
   nghiệm. Khi không có ứng viên, dùng phép chọn ban đầu.
4. Ứng viên thắng thay cho một lần di chuyển thông thường. Giữ nguyên
   lượt `Energy` và điều kiện lưu nghiệm của `Neighborhood::record`.
   Bố trí tạm có thể chồng lấn. Chỉ nghiệm ngắn hơn và qua
   `Search::feasible` mới thay được nghiệm tốt nhất.

Mỗi lần thử có tối đa 12 ứng viên và 24 × (n − 2) lượt kiểm tra cặp
ngoài. Chi phí mỗi lượt phụ thuộc hình học và bộ nhớ đệm. Có kiểm tra
thời hạn trước và trong bước thử cũng như sau lượt `Energy`. Phép tính
hình học đang chạy và các vòng bên trong `Energy` vẫn có độ trễ trước
khi kiểm tra lại đồng hồ. Không tăng số vòng tối ưu hoặc cấp thêm giờ.

## Kiểm tra

Từ thư mục gốc với Python và trình biên dịch C++17, chạy
`python -m unittest -v phase4d.test_escape`. Bài kiểm tra tự biên dịch
trong thư mục tạm với `IU_D_ESCAPE_TRACE`. Bộ đếm chỉ có ở bản kiểm tra,
không đổi ABI hoặc các trường thống kê của thư viện.

- Ba seed 17, 42, 101 chạy 32 vòng trên ba hình chữ nhật. Cần quan sát
  ít nhất một lần đổi tiếp xúc ở style 14 khi bật và 0 lần khi tắt.
- So sánh tọa độ, mã hình, số lần đánh giá và mẫu RNG tiếp theo khi bỏ
  cờ, đặt `0` hoặc `10`. Kiểm tra tính lặp lại khi bật và đối chiếu
  style 12 giữa hai chế độ.
- Kiểm tra riêng tiếp xúc cạnh nghiêng, nhóm xoay, chi tiết khóa, hết
  giờ và tính hợp lệ của nghiệm trả về.

Đây là kiểm tra cơ chế. Để kết luận về điểm số cần so sánh hai tiến trình
cùng đầu vào, seed và ngân sách thời gian, rồi chạy checker trên đầu ra.
