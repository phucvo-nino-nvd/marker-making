# 4D · Đổi vị trí cặp chi tiết khi tìm kiếm bị kẹt

**Khuyến nghị cho nhóm**. Thử `IU_D_ESCAPE=1` trên nền CPU + Rust của [PR 4C](https://github.com/phucvo-nino-nvd/marker-making/pull/2) nếu ưu tiên đạt 87% sớm. Giữ mặc định cũ trong lúc đối chiếu. [Hướng dẫn chạy lại và tắt cờ](README.md).

Trên 11 đơn chạy đồng thời ở hạn 120 giây, cả ba seed của Escape đều vượt 87% trước giây thứ 90, trong khi đối chứng đạt ở một seed. Chất lượng cuối phụ thuộc mạnh vào một đơn. Nếu tách riêng `V3207-BLUE`, mười đơn còn lại giảm trung bình 0,0327 điểm phần trăm so với đối chứng.

## Kết quả 120 giây

| Seed | U cuối 4C | U cuối Escape | Δ điểm % | Tiết kiệm cả bộ (m) | T87 của 4C (s) | T87 của Escape (s) |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 223 | 87,0773% | **87,1824%** | +0,1051 | +8,20 | 104,20 | 78,99 |
| 317 | 87,0801% | **87,2499%** | +0,1699 | +13,57 | 106,92 | 73,15 |
| 727 | **87,1998%** | 87,1295% | −0,0703 | −5,80 | 82,78 | 89,85 |
| Tổng hợp | 87,1190% | **87,1873%** | **+0,0682** | **+5,32** | **104,20** | **78,99** |

[Số liệu gốc và từng mốc thời gian](evidence/combined120.json) · [Đối chiếu đạt cùng U](evidence/quality120.json) · [Phân tích theo đơn](evidence/report120.json)

Hàng tổng hợp dùng trung bình cho U và số mét, trung vị cho thời gian. T87 đo lần đầu U gộp đạt 87%. Chênh lệch tính trước khi làm tròn.

- **Thời gian.** T87 trung vị giảm 25,21 giây, tức 24,2%. Trung vị của ba tỉ số T87 theo cặp là 1,319×. T86 nhanh hơn ở cả ba seed, trung vị giảm từ 19,16 xuống 17,30 giây. Tại giây 90 của lượt 120 giây, U trung bình tăng từ 86,9864% lên 87,0572%. Chưa thử ngân sách dừng hẳn ở 90 giây, vì lịch tìm kiếm sẽ thay đổi theo hạn.
- **Đạt đúng mức cuối của 4C.** Escape cần 97,27 giây ở seed 223 và 78,36 giây ở seed 317. Seed 727 chưa đạt trong 120 giây. Vì vậy, hệ số 1,319× chỉ mô tả ngưỡng 87%. Không có hệ số tăng tốc chung cho mọi mức U.
- **Chất lượng cuối.** Tổng vải trung bình của 11 đơn từ 7.000,00 m còn 6.994,68 m. U tốt nhất một lượt là 87,2499%. Còn cách 90% khoảng 2,75 điểm phần trăm ngay ở lượt tốt nhất. Chưa kiểm tra 180 hay 600 giây ở 4D.

### Mức tăng đến từ đâu?

Trong 33 cặp đơn cùng seed, Escape giảm vải ở 14 cặp, tăng ở 18 cặp và hòa ở một cặp với dung sai so sánh 0,0000001 m. Kết quả toàn bộ tăng vì có một số lượt tiết kiệm nhiều.

| Đơn | Số lần giảm vải | Số mét giảm trung bình | Δ U khi bỏ riêng đơn này (điểm %) |
| --- | ---: | ---: | ---: |
| V3207-BLUE | 2/3 | +7,76 | −0,0327 |
| IN51 | 1/3 | +2,92 | +0,0350 |
| Z80252 | 2/3 | +1,76 | +0,0508 |
| dev3-105-pcs | 0/3 | −0,13 | +0,0703 |
| 228 | 1/3 | −2,02 | +0,1046 |
| PPJ-QJM-002-100CT | 1/3 | −2,75 | +0,1138 |

Với `V3207-BLUE`, chênh lệch lần lượt là +17,85 m, +9,50 m và −4,06 m. Mức tăng của cả bộ rất nhạy với đơn này. Nếu chỉ tách dev3, chênh lệch vẫn dương. Các phép tách đơn chỉ dùng để đánh giá độ nhạy, không dùng để chọn kết quả nộp.

**Câu hỏi nghiên cứu tiếp theo** là khi nào nên đổi cặp. Đề xuất đo theo hình học và mức chững của sơ đồ rồi thử trên seed mới. Tránh quy tắc dựa trên tên đơn. So với cả bản luôn tắt và bản luôn bật, dùng lại giờ công bố, U gộp và số đơn bị giảm để quyết định.

## Vòng chọn hướng ở 45 giây

Trên mỗi seed, bốn cấu hình lần lượt chạy đủ 11 đơn cùng lúc. Thứ tự đảo ngược ở seed thứ hai. Bảng dùng U gộp của cả 11 đơn, sau đó lấy trung bình hai seed, đơn vị của cột Δ là điểm phần trăm. Dấu dương ở cột tiết kiệm là dùng ít vải hơn 4C.

| Cấu hình | U seed 223 | U seed 317 | U trung bình | Δ | Tiết kiệm (m) | Cặp đơn thắng |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 4C CPU + Rust | 86,6444% | 86,6520% | 86,6482% | — | — | — |
| Region | 86,5806% | 86,8089% | 86,6947% | +0,0465 | +3,52 | 10/22 |
| Escape | 86,6985% | 86,6626% | 86,6806% | +0,0324 | +2,48 | 12/22 |
| Layout | 86,6611% | 86,3702% | 86,5157% | −0,1325 | −10,78 | 9/22 |

[Số tổng hợp](evidence/combined45.json) · [Thời gian đạt U đối chứng](evidence/quality45.json) · [Từng cặp đơn](evidence/report45.json) · [Bộ đếm 223](evidence/d45s223/counters.json) · [Bộ đếm 317](evidence/d45s317/counters.json)

**Chọn Escape cho vòng 120 giây** vì đây là hướng duy nhất có U gộp cao hơn ở cả hai seed, mỗi lần đều đạt U cuối của 4C sớm hơn. Mức tăng 0,0106 điểm ở seed 317 vẫn rất nhỏ. Bỏ lần lượt từng đơn khỏi phép tính có thể đổi dấu kết quả nên vòng này chỉ dùng để sàng lọc.

- **Region** có trung bình cao nhất nhưng dao động mạnh. Cách chọn mới đổi 121 trong 767 quyết định Focus trên cùng trạng thái và cùng lượt rút ngẫu nhiên. Không có lần nào trong 71 quyết định Duet đổi so với hàm xếp hạng gốc trên chính trạng thái đó. Chưa xác định nhánh Duet này có giá trị ở hạn dài hơn.
- **Layout** thử 31 lượt ghép, 19 sơ đồ qua kiểm tra và được nhận. Tổng số mét giảm ngay ở bước cập nhật khoảng 2,65 m cho cả hai seed. Ở hạn cuối seed 317, phương án dùng thêm 22,91 m so với đối chứng. Cải thiện một sơ đồ có thể làm thay đổi đường tìm kiếm phía sau. Giới hạn 0,32 giây là ngân sách cho bước native, còn chi phí chờ, xác minh và công bố phải đo trong toàn đơn.
- **Escape** thay một phép di chuyển trong style 14 lúc chững, không tăng số vòng. Bộ đếm chỉ có trong bản chạy lại có đo đạc. Không suy từ số lần gọi style 14 ra số lần xoay chuyển thành công.

## Điều kiện đọc kết quả

- Cùng một máy ThunderCompute có 24 vCPU và hai A100 80 GB. Solver dùng 22 vCPU, mỗi đơn ghim hai CPU. GPU bị tắt cho cả hai phía. [Môi trường](evidence/versions.txt) và [mã băm cặp native](evidence/pair.json).
- Các thử nghiệm dùng cùng mã 4D, thư viện CPU và Rust AVX. `finish` là đối chứng với ba cờ 4D tắt. Chỉ thay tính năng cần đo trong tiến trình riêng. Chế độ free trong solver dùng góc 0° và 180°. Ngưỡng 0,01 mm. Các lượt dùng lại cùng dữ liệu 11 đơn, có dev3.
- Ở hạn 120 giây, mỗi seed chạy hai cấu hình theo cặp. Seed 223 và 317 đã dùng để chọn hướng ở 45 giây. Seed 727 chỉ xuất hiện ở bước xác nhận 120 giây lần này. Cả ba seed đều đã dùng trong nghiên cứu 4C, chưa có kiểm chứng trên bộ đơn mới. Hiệu ứng thứ tự và nhiễu thời gian vẫn có thể ảnh hưởng kết quả.
- U gộp bằng 100 nhân tổng diện tích chi tiết chia tổng diện tích vải. Một lần chạy chọn phương án tốt nhất trong ba phương án cùng đơn. Không ghép kết quả tốt nhất từ các cấu hình hoặc seed khác nhau. Số mét và U có thể thay đổi khác tỷ lệ do khổ vải khác nhau.
- Thời gian đạt cùng U lấy theo lần công bố đầu tiên mà toàn bộ 11 đơn đã có đủ ba phương án và U đạt mức cuối của đối chứng cùng seed. Ghép theo thời gian tương đối từ lúc khởi chạy từng tiến trình. Checker độc lập chỉ kiểm lại ba phương án cuối. Với seed chưa đạt mục tiêu trong hạn, không lấy trung vị riêng các lượt thành công.

## Đối chiếu kỹ thuật và bàn giao

- [Bộ kiểm thử](evidence/qa.txt) qua 154 kiểm thử Python, gồm cả kiểm thử biên dịch và gọi C++ cùng [9 kiểm thử 4D ban đầu](evidence/unit.txt). [Hai kiểm thử tách cờ](evidence/replay.txt) qua riêng. Chạy CLI trên 228, ba phương án được checker độc lập xác nhận, tệp xuất trùng phương án tốt nhất, ghi xong ở giây 28,78 trong hạn 30 giây.
- [Chạy lại cùng khối lượng](evidence/replay.json) lấy sơ đồ chính từ lựa chọn đầu của 11 snapshot đối chứng seed 223 ở giây 45, cố định 48 vòng và hai seed. Tắt cờ cho cùng mã băm tọa độ và chiều dài với native 4C ở 22/22 mẫu. Bật cờ cho 99 lần đổi cặp trong 18/22 mẫu. Bảy sơ đồ ngắn hơn, năm dài hơn, mười có cùng chiều dài. Kiểm tra này độc lập với thời gian đạt U gộp.
- 88 lượt đơn ở 45 giây và 66 lượt đơn ở 120 giây, tính cả đối chứng, tổng cộng **154/154 lượt đúng hạn và 462/462 phương án cuối hợp lệ**. Tiến trình chậm nhất lần lượt thoát ở giây 44,542 và 118,146. Đơn 228 chạy CLI được tính riêng.
- Cả năm manifest trùng 142 mã băm. Đối chiếu 137 tệp có ở máy bàn giao, 22 khớp từng byte và 115 khớp sau chuẩn hóa CRLF thành LF. Năm mục còn lại gồm binary Rust, hai thư viện C++, metadata và bản sao checker tham chiếu. Tạo lại theo README. Các tệp kiểm tra bổ sung trong `phase4d/checks/` dùng ngoài các lượt đo, không nằm trong danh sách 142 mục.
- Gói nhỏ chứa báo cáo, bảng từng đơn, bản kê nguồn và kết quả kiểm tra. Các snapshot và trace thô lưu riêng ở máy làm việc, đối chiếu theo [danh mục SHA-256](evidence/archives.sha256). Đã xác minh mã băm sau khi tải.
- Một máy ThunderCompute đã được thu hồi, kiểm tra sau thu hồi còn 0 máy. Thời gian 1.459,3 giây từ yêu cầu cấp máy đến khi xác nhận đã thu hồi. Làm tròn thành 25 phút với đơn giá dự phòng 3,17 USD/giờ cho cả máy, gồm 24 vCPU và 100 GB đĩa. Ước tính khoảng **1,32 USD** cho 4D. Số cuối cùng theo hóa đơn nhà cung cấp.
