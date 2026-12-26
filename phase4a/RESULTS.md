# Phase 4A · Kết quả trên ThunderCompute

**Khuyến nghị thử `--mode finish` ở ngân sách 180 giây.** Trên 11 đơn, trung bình hai vòng × ba seed, Finish đạt **87,2367%**, cao hơn CPU-05 **0,1181 điểm phần trăm**. Lượng vải giảm trung bình **9,40 m**, tương ứng **14,11 m²** trên mỗi lô 11 đơn. Cả 198 phương án của Finish đều được checker gốc chấp nhận. Lượt thoát muộn nhất là 177,580 giây. Còn thiếu khoảng 319,33 m² để chạm 90%.

[Hướng dẫn chạy và nhắc lại phép đo](README.md) · [Số liệu gộp](evidence/study.json) · [Cơ sở thuật toán](RESEARCH.md) · [Các thử nghiệm đã loại](SCREENING.md) · [Kiểm thử](evidence/qa.txt) · [Đối chiếu ngân sách 600 giây](LONG.md)

## Kết quả trên cùng đầu vào, cấu hình và thời hạn

Mỗi ô U là trung bình của các tỷ lệ gộp theo diện tích của một lượt đủ 11 đơn. Mỗi lượt chạy từ đầu với ba phương án khác nhau và lấy phương án hợp lệ tốt nhất. Các mốc giữa phiên dựa trên luồng dữ liệu đã công bố. So sánh từng cặp cùng seed, cùng VM và cùng đợt. Không chọn seed tốt nhất từng đơn.

| Vòng | Cấu hình | U gộp | Δ so với CPU-05 | Vải tiết kiệm mỗi lô | Thắng / hòa / thua | Thoát đúng hạn |
|---|---|---:|---:|---:|---:|---:|
| [1](evidence/full.json) | CPU-05 | 87,1556% | — | — | — | 33/33 |
| 1 | Reserve | 87,1846% | +0,0289 | +2,22 m | 15 / 1 / 17 | 33/33 |
| 1 | Refine | 87,2147% | +0,0591 | +4,69 m | 17 / 2 / 14 | 33/33 |
| 1 | Finish | **87,2268%** | **+0,0712** | **+5,71 m** | 18 / 3 / 12 | 33/33 |
| [2](evidence/late.json) | CPU-05 | 87,0817% | — | — | — | 33/33 |
| 2 | Finish | **87,2466%** | **+0,1649** | **+13,08 m** | 22 / 2 / 9 | 33/33 |
| 2 | Pulse | 87,0102% | −0,0715 | −5,73 m | 12 / 1 / 20 | 33/33 |

Ở vòng 1 có 396/396 phương án hợp lệ, vòng 2 có 297/297. Cả **231/231** lượt chạy 180 giây đều thoát trong hạn. Trên từng đơn và seed, Finish thắng 40, hòa 5 và thua 21 so với CPU-05 trong hai vòng. Ngưỡng hòa là 10⁻⁷ điểm phần trăm.

| Seed | ΔU vòng 1 | ΔU vòng 2 | ΔU trung bình |
|---|---:|---:|---:|
| 223, dùng sàng lọc | −0,0403 | +0,2787 | +0,1192 |
| 317, đối chiếu | +0,0513 | +0,0439 | +0,0476 |
| 727, đối chiếu | +0,2024 | +0,1722 | +0,1873 |

Tăng ở năm trong sáu cặp đo đủ bộ. Bỏ lần lượt bất kỳ một đơn nào rồi tính lại, chênh lệch trung bình thấp nhất là +0,0930 điểm. Refine ở vòng 1 có trường hợp âm khi bỏ một đơn. Pulse được thử để kiểm tra giả thuyết nên nén ngay khi bị kẹt. Kết quả hiện tại ủng hộ giữ đoạn tìm kiếm chính và nén ở cuối.

## Tốc độ và độ ổn định

| Mốc từ khi tạo tiến trình | CPU-05 | Finish |
|---|---:|---:|
| 10 giây | 85,0981% | 85,1226% |
| 30 giây | 86,1302% | 86,2101% |
| 60 giây | 86,5479% | 86,6370% |
| 90 giây | 86,7583% | 86,8966% |
| 120 giây | 86,8865% | 87,0524% |
| 150 giây | 87,0205% | 87,1665% |
| 180 giây | 87,1187% | 87,2367% |

Tại mốc 86%, thời gian chạm ngưỡng trung bình lần lượt là **26,58 và 22,78 giây**, giảm 14,3% trong mẫu này. Với 87%, Finish chạm ngưỡng 6/6 lượt, trung bình 107,79 giây. CPU-05 chỉ đạt 5/6 nên không tính tỷ lệ tăng tốc ở ngưỡng đó. Các mốc là thời điểm hợp nhất các đường tiến bộ của từng đơn từ lúc yêu cầu riêng của chúng bắt đầu. Chúng không đo thời gian thực để xử lý cả hàng đợi.

Đặc biệt, Finish chỉ can thiệp vào đoạn cuối và có thể rút ngắn vòng Duet cuối trước khi nén. Khoảng cách từ đầu phiên chịu ảnh hưởng của biến thiên thời gian trên VM và lịch quyết định của solver. Không quy phần tăng ở giây 10–90 cho phép nén cuối. Kết quả sơ bộ 1,57 lần trên sáu đơn chạy máy cá nhân không đại diện cho 11 đơn. Cũng chưa thể kết luận chạy với `--seconds 120` sẽ đạt đúng mốc của lượt 180 giây.

Thời gian trung bình ở Duet giảm từ 99,22 xuống 93,77 giây/đơn. Kiểm tra trong solver chiếm khoảng 5,60 và 5,63 giây/đơn. Thời gian thoát tối đa là 179,671 và 177,580 giây. RSS đỉnh ghi nhận ở tiến trình chính khoảng 465,2 và 456,1 MiB. Đây không phải tổng RAM của tất cả tiến trình con.

## Đơn nào cải thiện

Trung bình sáu lượt trên mỗi đơn. Cột cuối tính diện tích còn phải giảm trên riêng đơn đó nếu muốn đạt 90%. Số âm cho thấy đơn vượt ngưỡng và có thể bù một phần cho đơn khác.

| Đơn | CPU-05 % | Finish % | Δ điểm | Tiết kiệm m² | Còn thiếu m² |
|---|---:|---:|---:|---:|---:|
| 228 | 84,720 | 84,859 | +0,139 | 1,76 | 60,55 |
| 232161 | 86,621 | 86,818 | +0,197 | 2,36 | 36,60 |
| 282626 | 89,762 | 89,897 | +0,135 | 1,51 | 1,15 |
| 44720 | 89,051 | 89,274 | +0,223 | 2,55 | 8,17 |
| 54304 | 88,271 | 88,625 | +0,354 | 4,06 | 15,48 |
| 9968 | 83,675 | 83,660 | −0,015 | −0,20 | 76,50 |
| IN51 | 87,910 | 87,642 | −0,268 | −3,15 | 27,10 |
| PPJ-QJM-002-100CT | 87,727 | 87,815 | +0,088 | 1,00 | 24,84 |
| V3207-BLUE | 83,845 | 83,991 | +0,145 | 1,86 | 71,63 |
| Z80252 | 89,733 | 89,942 | +0,209 | 2,34 | 0,65 |
| dev3-105-pcs | 95,101 | 95,111 | +0,010 | 0,01 | −3,36 |

IN51 và 9968 là hai trường hợp cần theo dõi khi đổi phần cứng. Không thêm bảng gán thuật toán theo tên đơn. Ba đơn 9968, V3207-BLUE và 228 chiếm khoảng 65% khoảng thiếu ròng. Không có bằng chứng xác nhận tin đồn 90% của đội khác hoặc chứng minh đây là giới hạn toán học của bài toán.

## Tại sao chọn Finish

Mỗi lần gọi Duo chạy Compact và một phép sửa ALNS trên cùng sơ đồ bằng hai worker có sẵn. Nó chọn ứng viên ngắn nhất rồi kiểm tra, thử dự phòng khi đủ thời gian. Finish dành tối đa 6 giây cuối cho việc này. Trong 817 lần thử, có 589 lần cải thiện được chấp nhận, 478 từ Compact và 111 từ ALNS. Lượng giảm ghi nhận trong cửa sổ nén trung bình khoảng 2,46 m mỗi lô. Phần chênh 9,40 m cuối phiên bao gồm cả đường tìm kiếm trước đó. Việc đổi phân bổ thời gian, thứ tự công bố và biến thiên máy đều có thể ảnh hưởng đến kết quả.

Pulse dùng lại lượt native tối đa 0,17 giây trong Duet để thử Compact sau 0,65 giây không giảm được 0,01 mm. Giữ các lượt kernel 12, cách hai lần nén ít nhất 1,25 giây, tối đa ba lần trước khi có tiến triển. Phép này cạnh tranh trực tiếp với tìm kiếm hiện tại, nên dù rút được một số sơ đồ vẫn có thể làm giảm kết quả cả đơn.

## Phạm vi kiểm chứng

- Ba VM ThunderCompute, mỗi VM 24 vCPU và 192 GB RAM. Mỗi tiến trình được cấp hai vCPU riêng trong topology máy khách. Mỗi seed gắn với một VM. So cặp trong mỗi VM giúp giảm chênh phần cứng, nhưng không tách hoàn toàn ảnh hưởng của seed và máy. Hai vòng lặp lại ba seed, không phải sáu seed độc lập.
- Mỗi vòng có 12 cặp CPU khả dụng. Vòng 1 chạy ba đơn × bốn cấu hình đồng thời. Vòng 2 chạy bốn đơn × ba cấu hình. Khác với hạ tầng 22 vCPU chạy 11 đơn một cấu hình cùng lúc. GPU đi kèm máy ảo không được sử dụng cho solver.
- Lượt R3 trên máy cá nhân đã dừng khi đủ 10/11 đơn, theo yêu cầu chuyển server. Không gộp kết quả dở dang vào bảng. R0–R2b chỉ dùng để [sàng lọc](SCREENING.md).
- [154 kiểm thử](evidence/tests.txt) và [đối chiếu lệnh xuất tệp](evidence/qa.txt) chạy trên bản vá áp vào mã nền sạch. Build lại cho khớp toàn bộ 105 hash trong manifest vòng hai. Chạy đơn 228 trong 30 giây, ba phương án hợp lệ, đáp án xuất ra khớp phương án tốt nhất. Các dòng `invalid snapshots` trong log thuộc test cố tình đưa dữ liệu sai cho bộ kiểm tra.
- Để kiểm tra bản vá trước khi thu hồi máy, bước build và test của seed 223 dùng hai vCPU còn trống ở đợt cuối vòng 2. Chúng không trùng cặp CPU đang giải. Tài nguyên bộ nhớ và bộ nhớ đệm cấp máy vẫn dùng chung.

## Kiểm toán tài nguyên

Từ yêu cầu tạo đến khi xác nhận thu hồi, ba máy tồn tại lần lượt 2.126,6, 2.115,2 và 2.092,3 giây. Đã đối chiếu định danh và xác nhận cả ba đều được thu hồi. Nhật ký cấp máy, checkpoint và trace đầy đủ được giữ cục bộ. [Chín SHA-256](evidence/archive-hashes.txt) đều khớp sau khi tải.

Giá API lúc cấp máy là 2,18 USD/giờ cho hai A100 80 GB, 0,04 USD/vCPU bổ sung mỗi giờ và 0,0003 USD/GB đĩa mỗi giờ. Ước tính bảo thủ tính cả 24 vCPU và 100 GB đĩa, kể cả phần đã bao gồm trong [giá ThunderCompute](https://www.thundercompute.com/pricing). Như vậy 3,17 USD/giờ × 107 phút máy sau khi làm tròn lên tương đương khoảng **5,66 USD** cho riêng 4A. API không trả số dư hay hóa đơn thực tế. Chi phí không gồm các lượt nghiên cứu trước 4A hoặc tài nguyên khác trên tài khoản.
