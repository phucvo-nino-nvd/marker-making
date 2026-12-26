# 4E · Giá trị của việc ghép lại các sơ đồ 4D

Câu hỏi đặt ra là với **những sơ đồ đã xuất hiện trong kết quả 4D**,
đổi số lớp và phối hợp lại các sơ đồ có thể tiết kiệm thêm bao nhiêu vải.
Đây là phép đo ngoại tuyến, dùng kết quả của nhiều lượt đã kết thúc.
Không cộng mức tăng này vào chất lượng của một lượt 120 giây.

## Cách chạy

Từ gốc repo, với các thư viện trong `requirements.txt`, bản checker LF tại
`original/checker.py` giống 4D và tệp `trace.json` cùng thư mục với từng kết quả.
Giữ dấu nháy đơn để chương trình tự mở rộng mẫu đường dẫn.

```bash
python -m unittest phase4e.master.test_study
python -m phase4e.master.study 'runs/d120*/{escape,finish}/*/finish/*/120.json' --output study.json
```

Chương trình từ chối ghi đè. Có thể truyền nhiều mẫu rời, mỗi kết quả chỉ
được xuất hiện một lần cho mỗi bộ (đơn, nhánh, seed). Mọi đơn phải có cùng
tập nhánh và seed. Đối chiếu `summary.orders`, `summary.snapshots` và
`summary.runs` với phạm vi dự kiến. Cả bộ 4D có 11 đơn, 2 nhánh, 3 seed,
66 tệp kết quả và 198 phương án. Cùng một tập con thiếu hẳn ở mọi đơn vẫn
có thể tạo thành ma trận đầy đủ nhỏ hơn.

## Các mốc so sánh

| Mốc | Phép tính trên từng đơn |
| --- | --- |
| `runs` | Kết quả gốc của từng nhánh và seed. |
| `best` | Chọn nguyên phương án ngắn nhất trong các lượt của đơn này. |
| `fixed` | Với từng phương án cũ, giữ tổng số lớp của từng phối cỡ, thay bằng sơ đồ ngắn nhất cùng phối cỡ trong kho. Lấy phương án ngắn nhất sau thay thế. |
| `integer` | Tối ưu lại tổng số lớp nguyên trên tất cả phối cỡ trong kho, khởi đầu từ `fixed`. |
| `lp_bound` | Cận dưới cho chiều dài trên cùng kho, cho phép số lớp lẻ. U tương ứng là cận trên. |

Đọc `replace_pp` cho chênh lệch từ best đến fixed, `remix_pp` và
`remix_saved_m` cho chênh lệch từ fixed đến integer. `remix_upper_pp` là mức
tăng tối đa từ fixed theo cận LP. Mức tăng U tính bằng điểm phần trăm.
U gộp bằng 100 lần tổng diện tích chi tiết chia tổng diện tích vải, có tính
khổ riêng từng đơn. Không cộng các mức tăng U của từng đơn với nhau.
Trong `orders`, xem `fixed_template`, `fixed_sources`, `integer_sources`
và `columns` để truy về nhánh, seed, chỉ số phương án từ 0 và mã sơ đồ gốc.

## Điều kiện và cận

- Tính lại từng phương án bằng checker gốc có SHA-256 ghim trong
  `phase3b.review`, tắt cache, góc xoay free, không đặt thêm giới hạn.
  Đối chiếu hash đầu vào, seed và điểm của kết quả với trace ở giây 120.
  Tái dựng cả hai phương án fixed và integer từ các đỉnh gốc, đánh lại mã
  sơ đồ và chạy checker trước khi ghi kết quả. Dùng chung lần kiểm tra nếu
  hai phương án trùng nhau.
- Với mỗi phối cỡ m theo thứ tự S, M, L, XL, chỉ cần giữ chiều dài ngắn
  nhất Lₘ. Hình học độc lập giữa các sơ đồ. Không có chi phí mở bàn và
  không hạn chế số bàn. Tìm hₘ nguyên không âm để giảm tổng Lₘ hₘ với
  tổng m hₘ bằng đúng nhu cầu từng cỡ. Mỗi sơ đồ được dựng lại trên một
  bàn trải hₘ lớp. Không trộn sơ đồ giữa các đơn.
- HiGHS chạy một luồng, đặt `time_limit` theo `--seconds` (mặc định 2),
  cả hai ngưỡng sai số mục tiêu MIP bằng 0. Thời gian đọc tệp và kiểm tra
  hình học nằm ngoài giới hạn này. `optimal` đếm số đơn HiGHS báo tối ưu
  theo dung sai số học. Nếu hết giờ, vẫn giữ nghiệm nguyên khả thi tốt
  nhất đã xác nhận. Đừng coi một lần hết giờ là bằng chứng tối ưu.
- Cận LP lấy từ giá đối ngẫu. Nếu cột nào vi phạm, hạ đồng đều các giá
  theo mức vi phạm tối đa trên mỗi bộ. Kiểm tra lại bằng phân số chính
  xác với các chiều dài dạng float từ checker. Với mọi m, giá trị m nhân
  vector giá không vượt Lₘ. Nhân giá với nhu cầu cho cận dưới chiều dài.
  Không có đối ngẫu dùng được thì trả cận 0 và bỏ mức tăng U theo cận.
- Các cột nội bộ chưa xuất hiện ở ba phương án lúc chụp và mọi cách giác
  mới đều nằm ngoài tập này. Không suy ra cận cho toàn bộ bài toán,
  hiệu quả của một thuật toán trực tuyến hay thời gian đạt ngưỡng U.
