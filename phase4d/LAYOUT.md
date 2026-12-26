# 4D · Ghép sơ đồ theo số lớp chung

Bật `IU_D_LAYOUT=1` trên luồng CPU `search4=finish`. Để chạy đối chứng, bỏ biến này hoặc đặt bằng `0`. Giữ nguyên seed, hạn từng đơn, hai luồng CPU, phiên bản native và Rust.

## Vì sao thử ghép

[Phép đo ngoại tuyến 4A](../phase4a/evidence/seams.json) ghép cứng hai bản sao của sơ đồ chính trên nghiệm đã lưu. Kết quả của phép đo đó không dự báo được mức tăng khi cùng chịu hạn chạy. 4D cho phép ghép hai sơ đồ khác nhau và dùng hai bộ tìm kiếm native để ép sát cả vùng tiếp giáp lẫn phần bên trong.

Ví dụ, với A có 5 lớp và B có 3 lớp, ghép thành 3 lớp A+B và giữ lại 2 lớp A. Nếu ghép A với chính nó, 5 lớp trở thành 2 lớp 2A và 1 lớp A. Cộng dồn khi sơ đồ đích đã có trong phương án. `master.split` tiếp tục chia lớp theo giới hạn từng bàn trải.

## Lịch và điều kiện

- Chỉ thử sau khi có đủ ba phương án. Từ 32% ngân sách, xét một lần ghép hai sơ đồ khác nhau với tổng cộng tối đa 256 chi tiết để Duo vẫn có thể nén tiếp. Khi còn tối đa 1,65 giây cộng phần dự phòng của Planner, thử thêm một lần với tối đa 640 chi tiết, cho phép lặp một sơ đồ. Nếu lần đầu đã vào khoảng cuối thì chỉ thử một lượt.
- Giữ nguyên giới hạn số bộ, chiều dài và hướng xoay. Bỏ qua cặp nếu tổng chiều dài trước khi nén vượt bàn cắt. Quy tắc này bỏ sót một số cặp có thể vừa sau khi nén. Ưu tiên nhiều lớp chung, ước lượng phần có thể giảm tối đa 4% khổ vải ở mỗi mối nối khi xếp hạng. Đây là tham số chọn cặp, không phải cam kết mức tiết kiệm.
- Hai luồng có chung hạn tối đa 0,32 giây cho phần native. Luồng đầu dùng style 10 với hướng ban đầu. Luồng sau dùng style 11 và xoay cả sơ đồ thứ hai 180° hoặc đảo thứ tự ghép khi cấm xoay. Toàn bộ chi tiết trong một bộ cùng đổi hướng nếu xoay.
- Chỉ thử ứng viên ngắn hơn cả tổng chiều dài cũ và sơ đồ đích đã biết. Xét từ ngắn nhất, qua `Planner.update`, sau đó thêm phương án đủ đơn và gọi `Planner.refresh` khi còn thời gian. Chi phí kiểm và công bố tính vào hạn chung. Sơ đồ lớn có thể tăng chi phí kiểm hoặc làm giảm thời gian tối ưu các sơ đồ khác.

## Kiểm tra và đo

Chạy `python -B -m unittest phase4d.test_layout` từ thư mục gốc. Bộ kiểm thử dùng checker thật, mô phỏng hai luồng native. Cần chạy chiến dịch riêng để đo thời gian, mức sử dụng vải và kiểm lại ba phương án cuối từng đơn bằng checker độc lập.

Các bộ đếm có tiền tố `layout4d_`. Đối chiếu `enabled`, `no_pair`, `clipped`, `calls`, `cross`, `double`, `returned`, `shorter`, `rejected` và `accepted`. `accepted` đếm sơ đồ qua kiểm tra. `saved_mm` đo mức giảm chiều dài phương án tốt nhất ngay lúc cập nhật. `s` gồm dựng sơ đồ, tìm kiếm, kiểm tra và cập nhật khi có gọi native. Đánh giá cuối cùng dùng U gộp, số mét, hạn hoàn tất và tính hợp lệ theo cặp đối chứng cùng seed.
