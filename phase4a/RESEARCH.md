# Vì sao tăng số lượt tìm kiếm chưa đủ để đạt 90%

[Thực nghiệm 4A](RESULTS.md) · [Hướng dẫn chạy lại](README.md) · [Số liệu về dư địa](evidence/potential.json)

## Một milimét có giá trị khác nhau ở từng sơ đồ

Trong một đơn, gọi `a[m]` là số bộ từng cỡ S/M/L/XL trên sơ đồ m, `h[m]` là số lớp nguyên, `L[m]` là chiều dài đã kiểm và `W` là khổ vải. Cần đáp ứng chính xác nhu cầu từng cỡ bằng tổng `h[m] × a[m]` và giảm tổng `h[m] × L[m]`. Trên nhiều đơn, phải nhân thêm khổ vải.

`U = 100 × tổng diện tích chi tiết / tổng (W × h[m] × L[m])`.

Ví dụ lượt R0, sơ đồ chủ lực của đơn 9968 có phối cỡ 2/3/3/2, 72 lớp, khổ 1.390 mm. Rút 10 mm trên sơ đồ này và giữ nguyên phối cỡ tiết kiệm 720 mm vải dài, tương ứng 1,0008 m². Cùng bước rút 10 mm trên một lớp khổ 1.500 mm chỉ tiết kiệm 0,015 m². Khi hai kế hoạch thay nhau dẫn đầu, phải đo lại trên toàn đơn. Cộng các lần giảm tạm thời có thể phóng đại lợi ích thật.

[Đề chung kết, tr. 7–8](../docs/Đề%20thi%20Vòng%20Chung%20kết%20IT%20Hackathon%202026.pdf#page=7) và [checker](../solver/cutting/checker.py) giới hạn từng chi tiết ở 0° hoặc 180° trong chế độ `free`. Không có quyền xoay góc bất kỳ. Checker tham chiếu dùng ngưỡng 0,01 mm. Giữ thứ tự đỉnh, định danh bộ, số lượng, số lớp và biên khổ vải. Cả ba phương án phải phân biệt và hợp lệ.

## Cách định lượng khoảng cách

Diện tích vải cần giảm để đạt 90% bằng `F − A / 0,90`, với F là diện tích đã dùng và A là diện tích chi tiết. Đơn đang trên 90% có thể bù một phần thiếu của đơn khác. R0 đạt 86,270801%, thiếu 435,758 m². Ba đơn 9968, V3207-BLUE và 228 chiếm 231,391 m², khoảng 53,1% phần thiếu ròng. Vì vậy chúng phù hợp để sàng lọc, còn quyết định cuối phải dựa trên cả 11 đơn, bao gồm dev3.

Có một đối chứng khác về dư địa của bước phối cỡ. [Báo cáo lịch sử](../docs/results/orders/summary.json) sử dụng kết quả B3 ở 600 giây và B2 ở 3.600 giây, tải song song lần lượt 4 và 11. Cả hai có seed 223. Phối lại các sơ đồ này cho U 88,170844%. Giữ nguyên tập cột và chiều dài đã đo rồi nới số lớp nguyên thành số thực cho U 88,199650%. Phép nới còn cho phép tiết kiệm tối đa 3,361 m² trên **tập cột đó**, trong khi vẫn cần giảm 209,131 m² từ phương án ghép để chạm 90%. Số liệu khớp về khổ vải và diện tích chi tiết từng đơn. Không dùng `file_sha256` trong báo cáo ghép để chứng minh đầu vào trùng byte.

Ở mốc lịch sử, ba đơn khó thiếu ròng khoảng 180,02 m². Nếu cả ba vừa đạt 90% và giữ nguyên các đơn khác thì U gộp mới đạt khoảng 89,74%. Cần nhìn tiếp 232161 và PPJ-QJM-002-100CT. Đây là phân tích độ nhạy. Khác ngân sách và khác nguồn sơ đồ khiến các mốc này không thể dùng để chấm một lượt 180 giây.

## Từ ý tưởng đến phép đo

| Giả thuyết | Thử nghiệm | Điều có thể bác bỏ |
|---|---|---|
| Nghiệm mắc kẹt vì phải di chuyển nhiều chi tiết cùng lúc | [ALNS](ALNS.md) thử ba cách tháo, hai cách lắp và thay xác suất theo kết quả | Các lần lắp rút ngắn cục bộ nhưng U cuối giảm khi trừ thời gian đã dùng |
| Một chi tiết chặn cả chuỗi dọc chiều dài | [Compact](COMPACT.md) thử dời theo y hoặc quay 180°, định giá vị trí mới bằng đường dài nhất trên đồ thị ràng buộc | Số lần nén thành công cao nhưng lợi ích trên lớp chủ lực quá nhỏ hoặc chiếm thời gian khám phá |
| Cặp cỡ mới chỉ có giá trị khi cùng xuất hiện | [Joint](JOINT.md) liệt kê các cặp thỏa đúng nhu cầu theo từng cỡ, đo hai sơ đồ trước khi tính chi phí thật | Không có cặp hoàn chỉnh nào vượt phương án đang giữ, dù điểm của cả lượt có tăng |
| Ước lượng ban đầu thiếu chính xác | [Refine](REFINE.md) cho phép thử lại vế có khả năng bù chi phí của cả cặp | Giá trị của một cột tăng nhưng không lọt vào kế hoạch tốt hơn |
| Một lõi nhàn rỗi khi Compact chạy | [Duo](DUO.md) đưa ALNS sang worker còn lại, cùng thời hạn, xếp hạng theo chiều dài và kiểm lại | ALNS không mang thêm lượt thắng đáng kể hoặc làm chậm nhánh chính |
| Đặt nén quá sớm làm lệch đường tìm kiếm | [Finish](../solver/cutting/search4.py) dùng Duo ở cuối, tối đa 6 giây hoặc 8% thời lượng | Trên cùng nghiệm có dư địa nén nhưng chạy từ đầu không giữ được lợi thế |

Nghiên cứu [lập kế hoạch cắt trong may mặc](https://www.inderscience.com/info/inarticle.php?artid=120314) làm rõ giá trị của lựa chọn cách phối cỡ. [Sparrow, mục 9](https://arxiv.org/pdf/2509.13329) tách khám phá và nén, thử giảm chiều dài rồi quay lại nghiệm tốt khi không khôi phục được tính khả thi. Repo đã dùng tiến trình Rust `strip` trong [Duet](../solver/cutting/cooperate.py). Duet là cơ chế cũ chạy tìm kiếm native cùng Rust. Duo ở 4A là hai phép biến đổi native trên một sơ đồ. Cả hai dùng cùng hạn mức hai lõi và chạy ở các khoảng thời gian khác nhau.

Từ [quy trình autoresearch của Sankalp](https://sankalp.bearblog.dev/autoresearch/) và [phân tích QR của Mike](https://ml-mike.com/writing/qr_v2/), nhóm áp dụng cách kiểm đúng độc lập với đo tốc độ và theo dõi thao tác cụ thể. QR và xếp đa giác có cấu trúc tính toán khác nhau. Không chuyển hệ số tăng tốc hay mốc thời gian GPU của QR sang bài toán này. Các phép đo 4A chỉ sử dụng CPU.

## Cách đọc số đo

1. Đếm phương án hợp lệ và xác minh ba phương án phân biệt. So hash checkpoint với bảng audit.
2. Xem m² tiết kiệm và U gộp theo seed. Mét dài giúp tính vật tư, còn khổ vải khác nhau làm cho thay đổi số mét và U đôi khi đi ngược dấu.
3. So tại cùng thời điểm, sau đó tại hạn ngoài. Không cộng thời gian hai worker chạy đồng thời. Bộ đếm `extra_*_mm` ghi khi xuất bản, có thể bao gồm thay đổi chờ từ lần trước. Không cộng với `duo_saved_mm` hay `compact4_layer_mm`.
4. Kiểm tra từng đơn, bỏ lần lượt một đơn, dùng seed độc lập và theo dõi thời điểm đạt ngưỡng. Ba seed chỉ là phép kiểm độ ổn định ban đầu. Chúng không đủ để kết luận xác suất thắng trên máy khác.
5. Báo riêng lần công bố trong hạn, lần ghi cuối và lúc thoát. Mức dự phòng 2,7 giây ở 180 giây của 4A giảm thời lượng tìm kiếm so với 0,55 giây của CPU-05. So ở mốc 177,3 giây để biết phần chênh cuối kỳ. Nhịp quyết định đã phụ thuộc vào thời gian còn lại trong suốt lượt chạy, nên so tại mốc chung vẫn không cô lập hoàn toàn tác động này.

## Câu hỏi chưa đóng

- [Profile native](../solver/cutting/native/profile.hpp) có thể gộp các vùng cấm thành một khoảng. [Phần xử lý đường bao của Rust](../solver/src/bin/strip/outline.rs) giữ được nhiều khoảng. Để kiểm tra chi phí bỏ qua hốc lõm, chỉ lấy cặp đang cản đường nén trên sơ đồ chủ lực. Nếu không có khe chứa được chi tiết và giảm được chiều dài đã kiểm, dừng trước khi thay cấu trúc dữ liệu.
- [Compact](../solver/cutting/native/compact4.hpp) dùng lưới và một số mức y ứng viên. Có thể so cùng số phép dò giữa lưới và các giao điểm hai biên cấm trên năm chi tiết quyết định chiều dài. Đánh giá theo mm đã kiểm nhân số lớp mỗi giây. Đây là giả thuyết chưa đo.
- [Bộ giải nguyên](../solver/cutting/master.py) có thể dùng để ước lượng mức hòa vốn nguyên của cột mới m. Với mỗi số lớp h, lấy chi phí hiện tại trừ chi phí giải phần nhu cầu còn lại bằng cột cũ, rồi chia cho h. Trước tiên giấu một cột đã đo để xem phương pháp có đưa nó trở lại nhóm ứng viên tốt thường xuyên hơn giá LP trong cùng thời gian hay không. Nếu không, giữ cách tính giá cũ.
