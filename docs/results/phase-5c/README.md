# 5C · Nên tối ưu số lớp hay tìm thêm sơ đồ?

**Ưu tiên thử cách tạo và trao đổi sơ đồ mới. Giữ nguyên cấu hình mặc định.** Trên 12 đơn mô phỏng, chọn lại số lớp trong kho sơ đồ hiện có chỉ tiết kiệm thêm **0,851 m**. Khi tận dụng kết quả từ ba lượt tìm kiếm, con số ước tính tăng lên **74,996 m**. Cần thử lại trong cùng ngân sách thời gian trước khi kết luận hướng này tốt hơn.

[Xem báo cáo HTML](report.html) · [80 lượt chạy](scores.csv) · [Các bước tính lại](replay.csv) · [Chiều dài theo phối cỡ](mixes.csv) · [Nhu cầu và thời gian từng đơn](orders.csv)

Tải `report.html` về và mở bằng trình duyệt để xem từng cặp so sánh. Báo cáo hoạt động ngoại tuyến.

## 1. Tách ảnh hưởng của số lớp và chất lượng sơ đồ

Mỗi **phối cỡ** cho biết một lớp vải có bao nhiêu bộ S, M, L, XL. Giả sử một sơ đồ gồm hai bộ S và một bộ M, trải 40 lớp. Nếu xếp gọn hơn 10 mm mỗi lớp, cả đơn tiết kiệm 400 mm mà vẫn đủ 80 bộ S và 40 bộ M. Một cách khác là chọn các phối cỡ và số lớp khác để đáp ứng đúng nhu cầu.

Phép phân tích dưới đây giữ từng đơn riêng biệt. Mốc `base` là bản có ghi nhật ký chi tiết. Bản gốc `stock` dùng để so sánh trực tiếp ở phần 2.

| Bước | Thay đổi so với bước trước | U gộp | Tăng so với `base` (điểm %) | Vải tiết kiệm so với `base` |
|---|---|---:|---:|---:|
| `incumbent` | Phương án cuối của `base` | 82,69418% | 0 | 0 m |
| `own` | Chọn lại số lớp trên mọi phối cỡ mà `base` đã đo | 82,70129% | **+0,00712** | 0,851 m |
| `fixed` | Giữ số lớp của `own`, thay bằng sơ đồ ngắn nhất đã đo cho từng phối cỡ | 82,81709% | +0,12292 | 14,673 m |
| `same` | Chọn lại số lớp với các chiều dài tốt hơn, vẫn giới hạn ở phối cỡ của `base` | 83,03538% | +0,34120 | 40,623 m |
| `pool` | Cho phép cả phối cỡ mới từ `lns` và `contact` | 83,32628% | **+0,63210** | 74,996 m |

**Hai mức tăng cùng so với `base`.** Sau khi đã chọn lại số lớp ở bước `own`, việc khai thác cả ba lượt đóng góp thêm **0,62499 điểm phần trăm**. Trong đó, 0,33408 điểm đến từ sơ đồ ngắn hơn cho các phối cỡ cũ và việc phân bổ lại số lớp. Cho phép thêm phối cỡ đóng góp 0,29090 điểm còn lại. Nếu `own` có nhiều nghiệm đồng hạng, kết quả trung gian `fixed` có thể thay đổi.

Trong 1.292 cặp đơn và phối cỡ mà `base` đã đo, **579** cặp có sơ đồ ngắn hơn ở lượt khác. Hai lượt kia còn bổ sung **447** cặp mới, nâng tổng số lên 1.739. Đây là lý do nên thử giữ cả những sơ đồ chưa xuất hiện trong phương án cuối của mỗi lượt.

**Giới hạn của kết quả 83,32628%.** Mỗi đơn dùng dữ liệu từ ba lượt riêng, mỗi lượt có 120 giây tìm kiếm. Con số này chỉ ước tính từ chiều dài đã đo. Chưa dựng và kiểm tra hình học cho phương án ghép cuối. Thời gian tìm kiếm tăng và chiến lược thay đổi đồng thời nên chưa thể tách riêng tác dụng của đa dạng hóa. File đầu ra gốc và chứng nhận tối ưu từng đơn của lần giải lại không còn. [Bảng tổng hợp](replay.csv) lưu các mốc từ đầu ra máy chủ đã ghi nhận. PR này không chạy lại bộ giải.

### Cách kiểm tra phép tính

1. Trong [mixes.csv](mixes.csv), mỗi dòng là một phối cỡ của một đơn. Các cột `base_mm`, `lns_mm`, `contact_mm` là chiều dài tốt nhất đã đo của một lớp. Ô trống nghĩa là lượt đó chưa đo phối cỡ này. `base_layers` là số lớp dùng trong phương án cuối của `base`.
2. Với từng đơn, đặt số lớp của mỗi phối cỡ là số nguyên không âm. Tổng số bộ của từng cỡ phải đúng bằng nhu cầu trong [orders.csv](orders.csv). Tối thiểu hóa tổng của chiều dài từng sơ đồ nhân số lớp. Với `own`, chỉ dùng hàng có `base_mm`. Với `same`, giữ các hàng này và lấy chiều dài nhỏ nhất trên ba cột có số. Với `pool`, mở rộng sang mọi hàng của đơn.
3. Tính **U gộp = 100 × tổng diện tích chi tiết / tổng diện tích vải**. Mỗi đơn chỉ đóng góp một lần vào từng mốc. Cả 12 đơn đều có khổ 1.500 mm. Không lấy trung bình các phần trăm từng đơn. Các số trong bảng được làm tròn sau khi tính chênh lệch.

Các CSV đủ để lập lại bài toán số lớp hữu hạn. Chúng không chứa tọa độ đa giác để kiểm tra lại va chạm.

## 2. So sánh trong cùng ngân sách 120 giây mỗi đơn

Mốc đối chứng là [main tại 8bf0e9c](https://github.com/phucvo-nino-nvd/marker-making/tree/8bf0e9ca8d179c7ca00627f615f42d62ac7d146e), chạy Cutting Plan với `--device gpu`, xoay 0° hoặc 180°, seed 223. Mỗi cấu hình dưới đây có 12/12 đơn hợp lệ và 36/36 phương án được [checker](../../../solver/cutting/checker.py) chấp nhận khi chạy, dung sai 0,01 mm. U dùng phương án tốt nhất của từng đơn.

| Cấu hình | U gộp | Chênh với `stock` (điểm %) | Thắng / hòa / thua | Đơn có CUDA |
|---|---:|---:|---:|---:|
| `stock` · Bản gốc | **82,90558%** | — | — | 9/12 |
| `lns` · Dời mảnh ở mép và chèn lại các mảnh cản | 82,89996% | −0,00562 | 6 / 0 / 6 | 8/12 |
| `joint` · Đề xuất phối cỡ theo nhu cầu còn lại | 82,80471% | −0,10087 | 3 / 0 / 9 | 10/12 |
| `base` · Bản nghiên cứu bật ghi nhật ký | 82,69418% | −0,21140 | 6 / 0 / 6 | 11/12 |
| `contact` · Thử thêm vị trí tiếp xúc | 82,65790% | −0,24768 | 1 / 0 / 11 | 11/12 |
| `focus` · Điều chỉnh thời gian theo mức tiết kiệm gần đây | 82,61372% | −0,29186 | 4 / 0 / 8 | 10/12 |

LNS rút ngắn bố cục trong 563/3.951 lần thử cục bộ. Tính toàn bộ 12 đơn, LNS vẫn dùng nhiều hơn `stock` **0,668 m** trên 9.861,051 m. Khoảng tin cậy 95% của chênh lệch U là **[−0,299, +0,292] điểm phần trăm**. Báo cáo lấy mẫu lại 4.000 lần theo họ rập trong từng tầng, ghép cặp cùng đơn và seed. Khoảng này chỉ phản ánh biến thiên giữa các họ đã lấy mẫu. Chưa đo biến thiên qua nhiều seed hay điều chỉnh cho việc thử nhiều cấu hình.

### Phần nào chiếm thời gian?

- **CPU.** Trên 12 lượt `base`, bước `duet` chiếm trung bình **72,78 giây**. Trong đó, phần phối hợp C++ và Rust trong [Duet.play](../../../solver/cutting/cooperate.py) chiếm **63,54 giây**. Bước lớn hơn còn gồm thử các hàng và cập nhật kế hoạch. Hai số này lồng nhau. Nhật ký đo thời gian trôi qua, không đo tổng giây CPU.
- **GPU.** Hai máy đều có 16 vCPU, 128 GB RAM và một A100 SXM4 80 GB. Mỗi đơn được ghim hai vCPU. Tối đa tám tiến trình chia sẻ một GPU qua [khóa cấp quyền](../../../solver/cutting/device.py). Có 66/80 lượt ghi nhận bố cục do CUDA xử lý. Việc bật GPU chưa cho biết GPU tiết kiệm được bao nhiêu vải. Với [điều kiện hiện tại](../../../solver/cutting/periodic/__init__.py), nhánh GPU bỏ qua tìm kiếm dải lặp.
- **Thời gian thực.** Trung bình 80 lượt mất 121,07 giây cho tiến trình giải, cộng 7,63 giây kiểm tra độc lập. Hai con số được ghi riêng trong `wall_s` và `check_s`. Cấu hình có ghi nhật ký, lịch thực thi và mức chia sẻ GPU có thể cùng tác động đến kết quả.

## 3. Phạm vi bằng chứng

- **80 lượt trên 12 đơn.** Có 72 lượt của sáu cấu hình đủ mẫu và tám lượt của `pattern` và `islands`, mỗi cấu hình sau chỉ còn điểm của bốn đơn. [scores.csv](scores.csv) giữ cả 80 dòng. `cuda` đếm bố cục CUDA của quần thể tìm kiếm. `full_report` cho biết còn báo cáo bố cục gốc trong kho lưu cục bộ. `source_sha` nhận diện đầu vào bằng SHA-256.
- **240 phương án đã qua kiểm tra lúc chạy.** Sau khi máy chủ ngắt kết nối, còn 43/80 báo cáo bố cục. Thiếu năm báo cáo LNS từ `dev-007` đến `dev-011` và 32 báo cáo của `joint`, `focus`, `pattern`, `islands`. Cả 36 nhật ký chiều dài của `base`, `lns`, `contact` vẫn còn. Các cấu hình thử nghiệm chỉ được mô tả trong tài liệu này.
- **Khả năng tổng quát hóa còn bỏ ngỏ.** Họ hình học được tách trước khi sinh biến thể nhiều cỡ từ [rập huấn luyện](../../../data/README.md), seed dữ liệu 20261227. Tập phát triển gồm 4 đơn thường, 2 phức tạp, 2 chênh kích thước, 2 nhu cầu khó và 2 tải cao. Chưa đo 28 đơn xác nhận, 60 đơn giữ kín, 22 đơn đổi nhu cầu và 11 đơn mẫu của ban tổ chức trong 5C.
- **Mốc lịch sử 90,780606%** thuộc [11 đơn mẫu](../orders/periodic.json). Nhóm chọn kết quả tốt nhất từng đơn từ bảy R5, hai R6, một R3 và một Ten06. Các lượt có ngân sách khác nhau và tái sử dụng kết quả trước. Không có thời gian chung để gán cho mốc này hoặc so trực tiếp với 12 đơn mô phỏng.

## 4. Đề bài cho người tiếp tục nghiên cứu

> Hãy kiểm tra xem hai lượt tìm kiếm B3 độc lập có tiết kiệm vải hơn một lượt dài khi cả hai bên cùng có 120 giây mỗi đơn hay không. Bắt đầu từ cùng phiên bản, cùng đầu vào, cùng lịch chia GPU và hai vCPU mỗi đơn. Giữ một nhánh đối chứng chạy một lần. Nhánh thử chia thời gian cho hai seed khác nhau, gom cả sơ đồ hợp lệ chưa được chọn, giữ chiều dài ngắn nhất theo phối cỡ rồi giải lại số lớp. Tính cả khởi tạo, ghép và kiểm tra đầu ra trong cùng hạn thời gian. Trả phương án hợp lệ gần nhất nếu không kịp ghép.
>
> Chạy nhiều cặp seed trên tập phát triển. Lưu ngay đầu vào, ba phương án, mã băm, thời gian, số lần CUDA thực chạy và số sơ đồ còn đóng góp vào nghiệm cuối sau mỗi đợt. Báo U gộp, mét vải, thắng/hòa/thua, tính hợp lệ và số lần vượt hạn. Chỉ chuyển sang tập xác nhận nếu có tín hiệu ổn định. Khóa cấu hình trước khi mở tập giữ kín một lần. Phân tích riêng đơn đổi nhu cầu và đơn của ban tổ chức.
>
> Nếu phối lại có ích, thử từng thay đổi riêng. Tìm cụm chi tiết lặp được, ưu tiên vị trí để lại khe có thể lấp, hoặc dùng GPU đánh giá nhiều vị trí rồi kiểm tra bằng đa giác gốc. So từng hướng với đối chứng cùng ngân sách theo mức tiết kiệm vải cuối đơn.
