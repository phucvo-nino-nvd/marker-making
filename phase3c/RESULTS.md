# Kết quả 3C trên Cutting Plan

**Nên dùng `--mode overlap` để thử trên bộ chạy 11 đơn của nhóm.** CPU-05 đứng đầu về U gộp ở cả hai ngân sách, tăng điểm ở cả ba seed và vẫn tăng khi bỏ bất kỳ một đơn nào. Đích thử nghiệm 84,50% ở 15 giây và 85,75% ở 30 giây còn thiếu lần lượt 0,1162 và 0,3897 điểm phần trăm. Chưa nên bật thêm CPU-06 theo mặc định. So với CPU-05 chạy riêng, bật cả hai giảm trung bình 0,1067 và 0,0966 điểm ở hai mốc.

[Hướng dẫn chạy từng đơn và chia 22 vCPU](README.md) · [Đối chiếu 15 giây](evidence/full15/analysis.json) · [Đối chiếu 30 giây](evidence/full30/analysis.json) · [104 kiểm thử](README.md#kiểm-tra-và-đo-lại)

## Kết quả chính

So sánh cùng lần đo với `base3b`, tức cả CPU-01, CPU-03 và CPU-04. Mỗi cấu hình chạy 11 đơn × 3 seed ở từng mốc, xoay tự do. Mỗi lượt có ba phương án phân biệt. U gộp cho một seed bằng 100 × tổng diện tích chi tiết chia tổng diện tích vải của 11 phương án tốt nhất. Bảng lấy trung bình của ba U gộp. Dấu cộng ở cột tiết kiệm nghĩa là dùng ít vải hơn đối chứng. Thắng, hòa, thua đếm theo đơn và seed, dùng ngưỡng 10⁻⁷ điểm U.

| Giây/đơn | Cấu hình | U gộp | Δ điểm % | Vải tiết kiệm trên 11 đơn | Thắng/hòa/thua | Thoát đúng hạn | Thoát lâu nhất |
|---:|---|---:|---:|---:|---:|---:|---:|
| 15 | 3B | 83,5639% | — | — | — | 33/33 | 14,889 s |
| 15 | CPU-05 | 84,3838% | +0,8198 | +70,88 m | 29/1/3 | 33/33 | 14,954 s |
| 15 | CPU-06 | 83,5657% | +0,0018 | +0,13 m | 12/13/8 | 33/33 | 14,770 s |
| 15 | CPU-05 + CPU-06 | 84,2771% | +0,7132 | +61,78 m | 29/1/3 | 33/33 | 14,875 s |
| 30 | 3B | 84,7230% | — | — | — | 33/33 | 29,955 s |
| 30 | CPU-05 | 85,3603% | +0,6373 | +53,46 m | 28/1/4 | 32/33 | 30,065 s |
| 30 | CPU-06 | 84,7845% | +0,0615 | +5,11 m | 18/1/14 | 33/33 | 29,634 s |
| 30 | CPU-05 + CPU-06 | 85,2637% | +0,5407 | +45,57 m | 26/0/7 | 32/33 | 30,232 s |

Đã ghi kịp ba phương án hợp lệ ở 264/264 lượt của đợt chính. Riêng CPU-05 thoát đúng hạn 65/66 lượt. Đơn 228, seed 727, ghi xong ở 29,454 giây rồi thoát ở 30,065 giây. Khi bật cả hai cờ, đơn 9968, seed 223, ghi xong ở 29,066 giây rồi thoát ở 30,232 giây. Khi thời hạn tính tới lúc tiến trình kết thúc, cần tính cả chi phí xuất, ghi nhật ký và thoát Python. Không thể bảo đảm cả lô 11 đơn luôn kết thúc trước 30 giây từ các phép đo này.

### CPU-05 đạt chất lượng của 3B sau bao lâu?

Mỗi dòng dùng U cuối của 3B tại đúng seed và ngân sách đó làm đích. Hai cột cuối lấy lần công bố đầu tiên đạt đích U gộp theo nhật ký của cả 11 đơn. Đây là phép ghép các mốc thời gian tính từ lúc từng tiến trình bắt đầu. Các lượt chạy thật vẫn sử dụng ngân sách đã cấp. Chỉ gói nghiệm tại hạn được kiểm tra hình học lại độc lập.

| Giây/đơn | Seed | Δ điểm % | Vải tiết kiệm | 3B chạm đích (s) | CPU-05 chạm đích (s) |
|---:|---:|---:|---:|---:|---:|
| 15 | 223 | +0,7344 | +62,93 m | 14,28 | 10,48 |
| 15 | 317 | +0,8575 | +74,60 m | 14,31 | 9,49 |
| 15 | 727 | +0,8676 | +75,11 m | 14,16 | 8,84 |
| 30 | 223 | +0,5219 | +44,30 m | 28,83 | 19,10 |
| 30 | 317 | +0,6284 | +52,21 m | 28,87 | 18,64 |
| 30 | 727 | +0,7617 | +63,88 m | 28,96 | 16,03 |

### Mức phụ thuộc vào từng đơn

Tính lại U gộp sau khi lần lượt loại từng đơn. Mọi chênh lệch trong bảng này tính bằng điểm phần trăm trên cùng tập đơn còn lại.

| Giây/đơn | Khoảng Δ U khi bỏ một đơn | Bỏ 232161 | Bỏ dev3 |
|---:|---:|---:|---:|
| 15 | +0,6370 đến +0,9060 | +0,6621 | +0,8239 |
| 30 | +0,4070 đến +0,7054 | +0,4070 | +0,6402 |

| Đơn | CPU-05 tiết kiệm ở 15 s | Thắng/hòa/thua | CPU-05 tiết kiệm ở 30 s | Thắng/hòa/thua |
|---|---:|---:|---:|---:|
| 228 | +8,62 m | 3/0/0 | +7,14 m | 3/0/0 |
| 232161 | +19,43 m | 3/0/0 | +22,82 m | 3/0/0 |
| 282626 | +2,89 m | 3/0/0 | −0,23 m | 2/0/1 |
| 44720 | +21,01 m | 3/0/0 | +7,55 m | 2/0/1 |
| 54304 | +2,09 m | 3/0/0 | +5,56 m | 3/0/0 |
| 9968 | +7,17 m | 3/0/0 | +1,95 m | 2/0/1 |
| IN51 | +0,22 m | 3/0/0 | +4,70 m | 3/0/0 |
| PPJ-QJM-002-100CT | +1,00 m | 2/0/1 | +1,09 m | 3/0/0 |
| V3207-BLUE | +8,24 m | 3/0/0 | +1,33 m | 2/0/1 |
| Z80252 | +0,22 m | 2/0/1 | +1,53 m | 3/0/0 |
| dev3-105-pcs | 0,00 m | 1/1/1 | +0,02 m | 2/1/0 |

Dữ liệu chi tiết nằm trong [CSV 15 giây](evidence/full15/cases.csv) và [CSV 30 giây](evidence/full30/cases.csv). Mức tiết kiệm trên mỗi đơn là trung bình theo ba seed. Số làm tròn có thể làm tổng các dòng chênh vài centimét.

## CPU-05 và chi phí kiểm tra chồng lấn

Checker gốc có sẵn phép thử dịch một đa giác 10⁻⁷ mm theo bốn hướng để xác nhận hai chi tiết có thể tách rời khi cạnh gần như trùng nhau. CPU-05 thử phép dịch sớm hơn, sau kiểm tra hộp bao và trường hợp một hình chứa hình kia. Chỉ dừng khi đa giác được dịch vẫn hợp lệ và khoảng cách lớn hơn biên làm tròn. Nếu thiếu bằng chứng, tiếp tục nhánh tam giác hóa và hiệu Minkowski của checker. Giữ ngưỡng 0,01 mm. Không giữ thêm dữ liệu hình học giữa các đơn.

**Kiểm tra cùng khối lượng công việc.** [Replay trên 198 phương án đã lưu](evidence/replay.json) gồm 11 đơn, 3 seed, hai nhánh 3B và ba phương án mỗi gói. Tất cả điểm khớp checker gốc `7619e3c` tắt cache. Hai bản có cùng 727 lượt trúng và 487 lượt trượt cache. Thời gian CPU của luồng kiểm giảm từ 48,48 xuống 18,46 giây, tương đương 61,92%. Nhanh hơn trên 11/11 đơn. Phép thử sớm thành công 27.515 lần. Bộ dữ liệu hợp lệ này không phải dùng nhánh dự phòng sau phép thử. Các kiểm thử riêng có cả trường hợp phải dùng nhánh dự phòng, đa giác lõm, chứa nhau, tọa độ lớn, lỗi số học và hai phía của ngưỡng 0,01 mm.

**Khi chạy cả solver.** Mỗi ô có mũi tên theo thứ tự 3B → CPU-05. Thời gian overlap nằm bên trong thời gian checker. Tổng số lần kiểm và loại bố cục thay đổi theo quỹ thời gian, nên cần đọc cả thời gian trên mỗi lần kiểm. RSS chỉ tính tiến trình Python chính.

| Giây/đơn | Lần kiểm | ms/lần kiểm | Tổng giây kiểm | Giảm | Giây kiểm chồng lấn | Đỉnh RSS (MiB) |
|---:|---:|---:|---:|---:|---:|---:|
| 15 | 3621 → 4648 | 57,72 → 22,25 | 209,01 → 103,42 | 50,52% | 167,95 → 46,86 | 276,0 → 287,7 |
| 30 | 5314 → 6132 | 61,64 → 24,74 | 327,56 → 151,71 | 53,69% | 252,94 → 63,09 | 281,5 → 337,2 |

Việc dịch chuyển sớm có thể đi qua trường hợp checker gốc gặp lỗi dựng tam giác. Kiểm tra ở đây xác nhận các mẫu thực tế và các ca biên đã thử. Khi dùng dữ liệu mới, nhóm vẫn cần kiểm lại các phương án cuối bằng checker gốc.

## CPU-06 và việc chia thời gian tìm kiếm

Bộ điều phối theo dõi số mm vải giảm mỗi giây từ phương án tốt nhất đã được chấp nhận, có tính số lớp. Mỗi hướng dùng trọng số giảm theo thời gian hoạt động, với hằng số thời gian 4 giây. Duet được giữ tối thiểu 5 giây và 65% thời lượng vòng trước khi có thể nhường cho Focus. Chỉ chuyển khi tốc độ cải thiện của Duet thấp hơn 60% của Focus liên tục ít nhất 1,25 giây, đã có đủ lịch sử Focus và vòng còn hơn 1 giây. Có thêm thời gian dự phòng để xử lý kết quả cuối. Chặn việc bắt đầu tìm theo hàng gần hạn dựa trên chi phí đã quan sát.

Ở mốc 15 giây, vòng `strip` của Duet chưa khởi động. Chênh lệch của CPU-06 ở đây chủ yếu liên quan đến dự phòng thời gian và dao động khi chạy. “Đã cập nhật” nghĩa là chưa có bố cục mới sau lần ghép nguyên gần nhất. “Còn việc” gồm các lần đã tới hạn hoặc chưa hoàn tất ghép. Cột cuối cộng mức giảm chiều dài ngay trong bước ghép cuối qua 33 lượt, không cộng lần nữa vào mức tiết kiệm khi so với 3B.

| Giây/đơn | Chế độ | Nhường Focus/vòng Duet | Đã cập nhật | Ghép cuối xong | Còn việc | Giảm trong lần ghép cuối |
|---:|---|---:|---:|---:|---:|---:|
| 15 | schedule | 0/0 | 24 | 8 | 1 | 0,047 m |
| 15 | both3c | 0/0 | 22 | 8 | 3 | 3,593 m |
| 30 | schedule | 18/31 | 31 | 1 | 1 | 0,000 m |
| 30 | both3c | 20/33 | 31 | 1 | 1 | 0,000 m |

## Kiểm chứng và giới hạn

- Máy Ryzen 7 7735HS, WSL Ubuntu 24.04, Python 3.12.3. Mỗi tiến trình mới được gắn vào hai lõi vật lý riêng. Chạy bốn cấu hình cùng lúc cho cùng đơn và seed, luân phiên cặp lõi. Thứ tự đơn đảo ở seed 317. Cả bốn cấu hình dùng cùng mốc bắt đầu trước khi tạo tiến trình và chừa 0,55 giây cho phần kết thúc. Tải nhiệt và tải hệ điều hành vẫn có thể thay đổi. So sánh trong cùng lần đo, tránh trừ trực tiếp U của hai đợt 3B và 3C cũ.
- [Kiểm toán 15 giây](evidence/full15/audit.json) và [30 giây](evidence/full30/audit.json) có tổng cộng 264 gói chính, **792 phương án** đã qua checker gốc. Còn 88 gói thăm dò, 264 phương án. Tổng 352 gói gồm cả đối chứng, lặp lại trên 11 đơn. Replay 198 phương án của 3B được tính riêng. Kiểm toán đối chiếu SHA-256 mã nguồn, dữ liệu, thư viện và nghiệm, cờ chạy, thời gian, lõi CPU và U gộp.
- [Thăm dò 15 giây](evidence/matrix15/audit.json) có tranh chấp CPU với replay trên lõi 0. Loại toàn bộ đợt này khỏi kết quả chính. [Thăm dò 30 giây](evidence/matrix30/audit.json) dùng một seed, bản kết hợp thoát ở 30,101 giây trên đơn 54304. Bản đo chính bổ sung dự phòng cho tìm bố cục theo hàng và tách trường hợp ghép cuối bị ngắt.
- Mã solver trên nhánh này khớp bản 3C v2 đã đo. Các tệp nghiệm lớn lưu riêng ở máy nghiên cứu. [Chạy lại CLI](evidence/cli.json) trên hai đơn từng trễ hạn với bốn tiến trình. Đơn 228 dùng CPU-05 thoát ở 29,666 giây, đơn 9968 bật cả hai cờ thoát ở 29,596 giây. Cả 12 phương án đều khớp checker gốc, bốn tệp xuất đều là phương án tốt nhất của từng lượt. Lần chạy lại dùng lệnh xuất đơn và không ghi toàn bộ nhật ký đo. Kết quả này không thay thế các lần trễ trong bảng chính.
- Chưa đo 11 tiến trình đồng thời trên 22 vCPU, chưa dùng GPU hoặc dịch vụ chấm của ban tổ chức. Chưa có số đo 3C ở 60, 120 hay 600 giây. Giữ các cờ thử nghiệm mặc định tắt.
