# Chọn ứng viên 4A

[Kết quả trên đủ 11 đơn](RESULTS.md) · [Cơ sở thuật toán](RESEARCH.md)

## R0 · Mốc xuất phát

Giữ nguyên CPU-05 ở `d1fe6d6` và chạy riêng seed 223 trên [11 đơn](evidence/r0/cases.csv) với thời gian ngoài 180 giây mỗi đơn. Ba phương án mỗi đơn đều qua kiểm tra. U gộp 86,270801%, dài 7.068,547 m, thiếu 435,758 m² để đạt 90%. Có đủ ba phương án trong hạn trên 11/11 đơn, nhưng chỉ 3/11 tiến trình thoát trong hạn. Lần ghi cuối muộn nhất 181,124 giây, thoát muộn nhất 182,375 giây. Không dùng R0 như một lượt đảm bảo toàn bộ tiến trình kết thúc dưới 180 giây.

| Mốc trên cùng đường chạy | 15 s | 30 s | 60 s | 90 s | 120 s | 150 s | 180 s |
|---|---:|---:|---:|---:|---:|---:|---:|
| U gộp | 83,8861% | 84,6620% | 85,4975% | 85,7632% | 86,1578% | 86,2323% | 86,2708% |

[Mốc công bố trung gian](evidence/r0/diagnostics.json) dùng đồng hồ của lượt 180 giây, không thay thế các lượt có ngân sách ngắn hơn. Ba đơn thiếu nhiều diện tích nhất là 9968, V3207-BLUE và 228. Chúng chiếm 53,1% khoảng thiếu ròng. Từ R1 trở đi, 4A dành tối đa 3 giây cho ghi và thoát tiến trình theo công thức trong [Session](../solver/cutting/solver.py). Đối chứng `overlap` giữ nguyên dự phòng 3C.

## R1 và R2 · Ba đơn khó, seed 223

Mỗi hàng so với `overlap` trong chính vòng đó. Bốn tiến trình cùng chạy một đơn, mỗi tiến trình gắn hai lõi vật lý, đổi cặp lõi qua các lượt. Tất cả 144 phương án trong bốn vòng đều qua checker độc lập. Dấu dương ở cột vải biểu thị tiết kiệm. Đơn vị của ΔU là điểm phần trăm.

| Vòng | Giây | Ứng viên | U gộp | ΔU | Tiết kiệm m² | Tiết kiệm m | Thắng/thua |
|---|---:|---|---:|---:|---:|---:|---:|
| [R1](evidence/r1/audit.json) | 60 | overlap | 82,4869% | — | — | — | — |
| R1 | 60 | alns | 82,5091% | +0,0222 | +0,884 | +0,65 | 2/1 |
| R1 | 60 | compact | 82,9468% | +0,4599 | +18,206 | +12,19 | 3/0 |
| R1 | 60 | joint | 82,8276% | +0,3408 | +13,509 | +9,05 | 3/0 |
| [R2](evidence/r2/audit.json) | 180 | overlap | 83,6691% | — | — | — | — |
| R2 | 180 | compact | 83,3544% | −0,3147 | −12,222 | −8,62 | 1/2 |
| R2 | 180 | joint | 83,2207% | −0,4484 | −17,443 | −12,15 | 0/3 |
| R2 | 180 | cj | 83,6212% | −0,0479 | −1,856 | −1,50 | 2/1 |
| [R1b](evidence/r1b/audit.json) | 60 | overlap | 82,7459% | — | — | — | — |
| R1b | 60 | compact | 82,6646% | −0,0813 | −3,218 | −2,31 | 1/2 |
| R1b | 60 | duo | 83,0604% | +0,3146 | +12,397 | +8,05 | 2/1 |
| R1b | 60 | refine | 83,2821% | +0,5362 | +21,076 | +14,31 | 3/0 |
| [R2b](evidence/r2b/audit.json) | 180 | overlap | 83,6306% | — | — | — | — |
| R2b | 180 | duo | 83,4770% | −0,1535 | −5,957 | −3,66 | 1/2 |
| R2b | 180 | refine | 83,8591% | +0,2285 | +8,824 | +6,22 | 2/1 |
| R2b | 180 | finish | 83,8642% | +0,2336 | +9,021 | +6,17 | 3/0 |

Ở R2, 2/3 tiến trình đối chứng thoát muộn, tối đa 180,400 giây. Các tiến trình khác ở bốn vòng đều thoát đúng hạn. [So tại 177,3 giây](evidence/r2/diagnostics.json), `cj` tăng 0,0056 điểm rồi giảm 0,0479 điểm ở hạn ngoài. Kết quả nhạy với mốc so sánh.

### Những giả thuyết đã loại hoặc giữ

- **ALNS độc lập** tạo 92 đề xuất, 26 đề xuất ngắn hơn, 21 cải thiện được chấp nhận. Trong các lần cập nhật ghi nhận 12,245 m nhưng so cuối lượt chỉ còn 0,65 m. Dùng lại phần đề xuất ở luồng thứ hai của Duo.
- **Compact độc lập** rút ngắn 41/42 lần gọi ở R1. Đến R2 đạt 74/114 lần, tốn 42,944 giây cộng dồn trên ba đơn, trong khi toàn đơn lại dùng nhiều hơn đối chứng 8,62 m. R1b cùng ngân sách 60 giây còn đảo dấu so với R1.
- **Joint và Refine** thay đổi lịch thử các cột. R2b Refine hoàn thành 7 cặp, đo lại 4 lần, một cột mới từng vào kế hoạch tạm dẫn đầu. Không ghi nhận mức giảm trực tiếp trên nghiệm tốt nhất trong các lượt này. Không quy toàn bộ mức tăng 0,2285 điểm cho chất lượng của cột mới.
- **Duo** ở R1b thắng bằng Compact 32 lần, bằng ALNS 7 lần. Ở R2b con số là 61 và 18. Dù có 79 lượt cải thiện ở R2b, U cuối vẫn giảm 0,1535 điểm. Thử chuyển hai worker về cuối phiên.
- **Finish** thắng cả ba đơn ở R2b. Ghi nhận 44,2 mm trong các lượt chạy cuối, rất nhỏ so với 6,17 m chênh lệch cả đơn. Trên 9968, chỉ riêng `overlap` đã dao động 0,676 điểm giữa R2 và R2b. Đây là lý do đưa cả `reserve`, `refine` và `finish` vào R3, dùng cùng binary và đối chứng trong mỗi lượt.

## Thử trên đúng cùng một nghiệm gốc

[Thí nghiệm cố định phối cỡ](evidence/potential.json) dựng lại phương án tốt nhất của từng đơn R0, kiểm hash và điểm, sau đó chạy tối đa 6 giây thêm cho từng đơn. Mỗi cách đều qua kiểm lại 33/33 phương án. Thời gian nạp, dựng dữ liệu và kiểm toán bên ngoài được tách riêng.

| Cách thử | Tiết kiệm sau 1 s | Sau 3 s | Sau 6 s | Đơn cải thiện | U sau khi chạy thêm |
|---|---:|---:|---:|---:|---:|
| [Compact](evidence/probe-compact.jsonl) | 1,444 m² | 2,737 m² | 4,780 m² | 10/11 | 86,310034% |
| [Duo](evidence/probe-duo.jsonl) | 1,706 m² | 4,924 m² | 7,814 m² | 10/11 | 86,334951% |

R0 tự giảm 0,096 m² trong khoảng 174–180 giây. Nếu xét đúng khoảng dự kiến cho Finish là 171,3–177,3 giây thì R0 tự giảm 0,279 m², sau đó giảm thêm 0,042 m² tới hạn ngoài. Không trừ hai con số này khỏi kết quả chạy thêm để báo lợi ích ròng. Các nghiệm ban đầu khác nhau và số giây thực tế của Finish có thể ít hơn 6 giây.

Lần đầu dựng lại chỉ có cột của nghiệm tốt nhất, thiếu các cột khởi tạo theo cỡ đơn khiến `refresh` không công bố cải thiện. Đã loại lượt chẩn đoán đó, bỏ điều kiện chờ cột khởi tạo riêng trong công cụ dựng lại sau khi xác minh kế hoạch đủ toàn bộ nhu cầu và chạy lại cả hai nhánh. Mã solver chạy từ đầu không phụ thuộc vào công cụ này.

### Ghép biên hai sơ đồ

[Thử nghiệm ghép biên](evidence/seams.json) giữ cố định bản trái của sơ đồ dùng nhiều vải nhất, dịch bản phải theo x theo hai hướng 0° hoặc 180°, giữ nguyên y. Dừng ngay trước tiếp xúc đầu tiên. Ghép từng cặp lớp và giữ lại lớp lẻ. Kiểm phương án thay thế cùng hai phương án gốc bằng checker tham chiếu, tổng 33/33 hợp lệ.

Trên 11 đơn, 9 đơn giảm được chiều dài, tiết kiệm 1,445 m, tương đương 2,161 m² hay **0,0177 điểm**. Hai đơn 54304 và Z80252 đóng góp 1,521 m². Riêng 9968 và V3207-BLUE cộng lại chỉ giảm khoảng 0,085 m². Mức này không đạt ngưỡng nghiên cứu +0,10 điểm cho việc ghép cứng riêng. Không đưa phép ghép vào solver. Kết luận chỉ áp dụng cho hai hướng và một sơ đồ chủ lực của mỗi đơn R0.
