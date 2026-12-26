# Tìm hai sơ đồ cắt bổ sung nhau

**Mục tiêu.** Giảm tổng chiều dài vải trên mọi lớp của một đơn. Với cùng nhu cầu và cùng khổ, tiết kiệm một mm trên 80 lớp đáng giá hơn tiết kiệm một mm trên 5 lớp. Khi gộp các đơn phải nhân chiều dài với khổ từng đơn rồi cộng diện tích vải. Đơn có khổ 1.390 mm và đơn có khổ 1.500 mm đóng góp khác nhau.

## Vì sao thử đồng thời hai tổ hợp cỡ

Trong [pricing.py](../solver/cutting/pricing.py), `exact_pairs` chỉ xét bốn mức lớp cao nhất của sơ đồ thứ nhất. `prime` mặc định lấy tối đa bốn tổ hợp cỡ. Sau giai đoạn này, `offer` có xác suất 35% tính cả vải cho phần còn thiếu và cần có chiều dài đã đo của sơ đồ bù. Khi cả hai sơ đồ còn thiếu, bước này chưa so trực tiếp được chi phí của cặp mới với phương án tốt nhất.

Ví dụ cần 36 bộ S và 36 bộ M. Có thể trải 12 lớp sơ đồ (2 S, 1 M) và 12 lớp (1 S, 2 M). Mỗi sơ đồ đứng riêng có thể trải tới 18 lớp. Thử 15–18 lớp theo cả hai thứ tự sẽ bỏ sót cặp này.

## Cách chọn và kiểm tra

1. [Joint](../solver/cutting/joint4.py) dùng các tổ hợp do Pricing cho phép và sơ đồ một bộ. Xét cả đơn và phần còn lại sau khi giữ sơ đồ có tỷ lệ diện tích hữu ích cao nhất trong phương án hiện tại. Nếu sơ đồ này chiếm trên 65% diện tích chi tiết, chỉ giữ một nửa số lớp, làm tròn xuống.
2. Với nhu cầu còn lại `D`, tìm `h·a + g·b = D` với hai số lớp nguyên dương. Ít nhất một vế đóng góp từ nửa tổng số bộ trở lên, nên chỉ cần xét các mức `h` thỏa điều này và không vượt nhu cầu từng cỡ. Với phần dư khác 0, chia các số lượng còn lại cho ước chung lớn nhất `d`. Mọi tổ hợp thứ hai có thể dùng đều là bội của vectơ thu được, với hệ số chia hết `d`. Kiểm tra lại tư cách thành viên của tập cột cho phép. Giới hạn lớp mỗi bàn được xử lý khi tách tổng số lớp thành các bàn trong [master.split](../solver/cutting/master.py).
3. Dùng chiều dài đã kiểm cho cột đã có. Với cột mới, dự đoán tỷ lệ hao hụt từ tối đa chín sơ đồ gần nhất về tỷ lệ cỡ và số bộ, thiên về các mẫu tốt. Trừ chi phí ước tính theo số chi tiết. Chỉ thử khi dự kiến tiết kiệm dương sau khoản này. Cặp thiếu cả hai sơ đồ được ưu tiên nhẹ khi điểm gần nhau.
4. Thử trước sơ đồ đóng góp nhiều diện tích hơn và dành lượt chọn kế tiếp cho sơ đồ bù. Nếu lần đầu không có bố cục hợp lệ thì hủy lượt bù. Khi đã có đủ chiều dài thật, bổ sung phương án vào tập xét và yêu cầu xếp hạng lại nếu có cơ hội vào ba phương án tốt nhất. Mỗi sơ đồ vẫn đi qua [Planner.update](../solver/cutting/planner.py), phương án công bố vẫn đi qua checker. Bộ giải nguyên tiếp tục có thể dùng từng cột đã đo trong tổ hợp khác.

## Đã đo trên dữ liệu nào

Đo riêng phép liệt kê trên [11 đơn](../data/orders) của bản gốc `d1fe6d6`, không thêm giới hạn bàn hay số bộ, Pricing mặc định tối đa 14 bộ. Mỗi đơn nhiều cỡ có 3.059 cột kể cả cột một bộ. Đơn dev3-105-pcs chỉ có cỡ M nên bỏ qua. Chạy trong WSL Ubuntu 24.04, CPU 14, đặt OMP, OpenBLAS và MKL một luồng. Cột thời gian là trung vị năm lần gọi `pairs` cho cả nhu cầu, sau khi đã có danh sách cột.

| Đơn | Cặp cũ | Tất cả cặp | Cả hai cột ngoài tập khởi tạo | Liệt kê (ms) |
|---|---:|---:|---:|---:|
| 228 | 6 | 12 | 5 | 4,825 |
| 232161 | 1 | 2 | 0 | 8,370 |
| 282626 | 15 | 16 | 8 | 5,350 |
| 44720 | 21 | 25 | 15 | 3,951 |
| 54304 | 2 | 5 | 1 | 10,333 |
| 9968 | 100 | 133 | 58 | 6,066 |
| IN51 | 8 | 15 | 6 | 3,853 |
| PPJ-QJM-002-100CT | 8 | 11 | 3 | 6,138 |
| V3207-BLUE | 342 | 537 | 482 | 10,203 |
| Z80252 | 13 | 21 | 6 | 5,860 |
| **Tổng** | **516** | **777** | **584** | **64,949** |

Chỉ đếm kế hoạch có đúng hai cột khác nhau, không phân biệt thứ tự. Đã kiểm từng kế hoạch bằng `master.products` và kiểm tập cặp cũ nằm trong tập mới. Tập khởi tạo gồm `unit_mixes`, `proposed_mixes(order, 12, Random(223))` và `Pricing.prime()`. So sánh tập này giả định các cột khởi tạo đều được dựng thành công. Trong 261 cặp bổ sung có 204 cặp cần hai cột ngoài tập khởi tạo. Riêng V3207-BLUE chiếm 195/261 cặp bổ sung. Đơn 232161 chỉ có hai cặp phủ cả đơn và mỗi cặp đã có ít nhất một cột trong tập khởi tạo. Đây là lý do xét thêm phần dư khi giữ một sơ đồ hiệu quả.

Lệnh `python -B -m unittest phase4a.test_joint` đã qua 8 kiểm thử, gồm đối chiếu vét cạn trên đơn nhỏ, trường hợp lớp nằm sâu bên trong miền nguyên, thành công và thất bại khi đo hai sơ đồ, kiểm chi phí, ngưỡng dừng và hủy lượt.

## Căn cứ và giới hạn

[Gilmore và Gomory (1961)](https://ralphgomory.org/wp-content/uploads/2023/02/10_cutting_stock.pdf) trình bày việc sinh cột theo nhu cầu của bài toán cắt. [Prasad, Panghal và Ali (2022)](https://www.inderscience.com/info/inarticle.php?artid=120314) dùng mô hình nguyên hỗn hợp để lập kế hoạch cắt may theo đơn. Hai công trình cung cấp bối cảnh cho việc chọn sơ đồ theo cả đơn. Quy tắc ước lượng, ngưỡng thời gian và ưu tiên hai sơ đồ mới ở đây là giả thuyết của đợt 4A.

- Với tập cột cố định, phép liệt kê tìm mọi nghiệm đúng hai cột khác nhau nếu không chạm ngưỡng tài nguyên. Bỏ qua khi có trên 4.096 cột, trên 10 triệu sản phẩm, trên 120.000 tổ hợp cột và số lớp phải xét hoặc trên 4.096 nghiệm. Bộ nhớ đệm giữ tối đa bốn vectơ nhu cầu. `joint_limit` ghi số lần vượt giới hạn.
- Mỗi đơn có tối đa `min(8, ceil(seconds/20))` lượt thử cặp. Chờ ít nhất bốn giây và ít nhất năm lần thời gian đã tốn cho hình học của lượt trước. Không bắt đầu đo khi còn dưới hai giây. Ước lượng có thể sai, đặc biệt khi gần hết thời gian hoặc chưa có sơ đồ tương tự. Hiệu quả thực tế còn phụ thuộc số lần vòng lặp quay lại sau giai đoạn khởi tạo.
- Đọc `joint_price_s` và `joint_geometry_s` để tách thời gian chọn cặp với dựng và kiểm hình học. `joint_both_new` đếm số lượt bắt đầu với cả hai cột chưa đo. `joint_complete` đếm lượt có đủ hai chiều dài thật, kể cả lượt chỉ cần đo một cột. `joint_saved_at_entry_mm` là tổng chênh lệch dương so với phương án trước mỗi lượt. Một thay đổi khác xen giữa cũng có thể góp phần vào chênh lệch này.
- Số cặp và chi phí liệt kê chưa đo được thay đổi U. Cần đối chiếu cùng thời gian, seed và phần cứng trên đủ 11 đơn, kiểm độc lập cả ba phương án và tính lại U gộp khi bỏ V3207-BLUE.
