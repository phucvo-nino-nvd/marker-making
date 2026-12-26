# 4D · Chọn sơ đồ theo mức giảm chiều dài thực đo

Bật `IU_D_REGION=1` trước khi tạo Planner. Bỏ cờ và tạo phiên mới để trở về 4C.
Dùng cùng cặp thư viện, chế độ `finish`, seed, ngân sách và hai vCPU ở hai phía.

Lịch 4B trộn trọng số theo phần vải vượt cận diện tích vào Focus. U gộp
120 giây giảm ở cả hai seed. 4D bỏ tín hiệu này. Giả thuyết mới là các sơ đồ
có mức tiết kiệm gần đây tương đương nhưng mất thời gian khác nhau nên được
phân lượt khác nhau, kể cả trong các vòng Duet dài.

- Sau khi có ba phương án, `Focus.active` dùng chiều dài nhân số lớp của sơ đồ
  đang dùng, lũy thừa 0,91, nhân hệ số từ lịch sử `Planner.geometry`.
  `Duet.candidate` nhân điểm 4C với hệ số riêng từ các vòng Duet đã chạy.
  Giữ nguyên tập ứng viên, hàng đợi, lịch gọi, số lần rút ngẫu nhiên và Duo cuối phiên.
- Mỗi sơ đồ lưu trung bình trượt của tỷ lệ chiều dài giảm qua kiểm tra và
  số giây mỗi lượt, trọng số lượt mới 0,3. Giá trị khởi đầu của Focus là
  0,1% trong 0,15 s, của Duet là 0,3% trong 12 s. Đây là giả định thử nghiệm.
  Chặn tỷ lệ mỗi lượt và tốc độ tương đối ở bốn lần giá trị khởi đầu.
  Hệ số bằng căn bậc hai của `(0,5 + tốc độ tương đối) / (1 + phạt)`.
  Mức phạt tăng một đơn vị sau mỗi bốn khoảng thời gian khởi đầu liên tiếp
  chưa giảm được 0,01 mm trong một lượt và tối đa là ba.

Kiểm tra bằng `python -m unittest phase4d.test_region`.
Đọc `region_focus_picks`, `region_duet_picks` trong stats để xác nhận có chọn.
Hai trường hậu tố `_changed` thay cho `_picks` đếm lần đổi quyết định so
với 4C trên cùng trạng thái và cùng số ngẫu nhiên. Lượt chọn có thể bị hoãn.
`region_focus_trials`, `region_focus_s`, `region_focus_improved` và
`region_focus_layer_mm` chỉ tính lượt geometry ngay sau lần chọn trực tiếp,
dùng số lớp lúc chọn. Các trường đó không đo số mm cả đơn tiết kiệm được.
Đánh giá bằng U gộp, ba phương án hợp lệ và thời hạn thoát trên cùng bộ đơn.
