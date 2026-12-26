# 4A · Duo

**Câu hỏi thử nghiệm.** Khi Compact nén một sơ đồ, worker còn lại có tìm ra cách xếp ngắn hơn đủ thường xuyên để tăng hiệu suất cuối đơn hàng hay không?

## So sánh với Compact

- Dùng cùng đơn, seed, giới hạn thời gian, cặp lõi CPU và nhịp gọi. Mỗi lượt có chung 0,48 giây cho cả hai worker, gồm dự phòng một lần kiểm tra và công bố. Chỉ bắt đầu sau ba phương án hợp lệ. Hai worker sẵn có của `Portfolio` dùng cache native riêng. Không tạo thêm luồng.
- [Compact](COMPACT.md) chọn một sơ đồ đang dùng có 2–256 chi tiết, không khóa vị trí, tối đa ba lần cho cùng chiều dài. Cả hai worker nhận đúng danh sách chi tiết và vị trí đầu vào đó. Giữ giới hạn này cả khi [ALNS](ALNS.md) có thể xử lý tới 640 chi tiết.
- Worker chính chạy style 18 với 9 lượt và cùng chuỗi seed như Compact. Worker còn lại chạy style 17 với một trong sáu phép tháo và điền, dùng bộ sinh riêng và nửa trên miền seed uint64. Thử đủ sáu phép trước khi lấy mẫu theo trọng số. Chỉ thưởng phép ALNS khi bản của nó được checker nhận làm bản thắng.
- Chờ worker thứ hai trong `finally`. Kiểm tra bản ngắn nhất trước, luân phiên ưu tiên khi bằng nhau. Nếu bản đầu bị từ chối, kiểm tra bản kế tiếp khi lát thời gian và phần cuối phiên cho phép. Mọi bản nhận đều qua `Planner.update` và checker 0,01 mm. Bản chưa kịp `refresh` vẫn nằm trong danh sách sơ đồ đã đổi của planner.

## Đọc kết quả

| Chỉ số | Ý nghĩa |
| --- | --- |
| `duo_calls`, `duo_skipped`, `duo_exhausted` | Số lượt khởi động, số lượt không có sơ đồ 2–256 chi tiết, số lượt có đúng cỡ nhưng bị loại do khóa, hết lần thử hoặc đã sát cận. |
| `duo_compact_trials`, `duo_alns_trials` | Số lần từng worker thực sự chạy. Hậu tố `_shorter` đếm bản native ngắn hơn trước checker. |
| `duo_both`, `duo_ties`, `duo_fallback` | Hai bản cùng ngắn hơn, hai bản có chiều dài bằng nhau, số lần kiểm tra bản dự phòng. |
| `duo_won_compact`, `duo_won_alns`, `duo_tiny` | Số lần mỗi phía thắng sau checker, gồm lượt bằng nhau đã phân xử. `duo_tiny` đếm mức giảm dương dưới 0,01 mm trên sơ đồ trước khi nhân số lớp. |
| `duo_layer_mm`, `duo_saved_mm` | Mức giảm trên sơ đồ nhân số lớp ban đầu và mức giảm thực tế của phương án tốt nhất lúc công bố. Các biến `duo_compact_saved_mm`, `duo_alns_saved_mm` chia mức giảm thứ hai theo bên thắng. |
| `duo_s`, `duo_clipped`, `duo_pending` | Thời gian thực của các lượt khởi động, số lượt bị chặn trước khi kiểm tra, số lần đã nhận sơ đồ nhưng hoãn công bố. |

Hai worker cùng chạy nên thời gian của từng worker có thể chồng nhau. ALNS có thể dùng hết lát dù Compact hoàn thành sớm, làm giảm thời gian cho các bước tiếp theo. Hiệu quả phải đối chiếu bằng chênh lệch điểm phần trăm cuối đơn và thời gian toàn phiên trên các cặp chạy tương ứng. Các lần thắng tại chỗ không đủ để kết luận.

Chạy `python -m unittest -v phase4a.test_duo` với thư viện native 4A đã build để kiểm tra cả luồng `Portfolio`.
