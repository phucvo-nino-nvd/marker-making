# 4E · Tăng thông lượng tìm kiếm với PGO

**Khuyến nghị chạy thử `escape+pgo` thay cho `escape` khi dùng 4D.** Giữ mặc định của repo. Bản có PGO thắng 4D ở cả sáu seed nhưng lợi thế so với 4C chưa ổn định khi bỏ từng đơn. [Cách dựng và chạy](README.md) có lệnh thử một đơn và lặp lại đối chứng.

## Sáu seed mới, 120 giây mỗi đơn

[Thiết kế khóa trước khi chạy](evidence/design.json) · [Số liệu chi tiết](evidence/summary.json) · [Tính lại từ CSV](evidence/readout.json) · [Thời gian đạt U của 4C](evidence/quality.json)

Máy ThunderCompute có 24 vCPU, RAM 192 GB, hai A100 SXM4 80 GB. Mỗi lượt chạy đồng thời 11 tiến trình mới với hai CPU cố định cho mỗi đơn, tổng cộng 22 CPU. Kiểm tra topology theo thông tin máy ảo cung cấp. Mỗi cấu hình được chạy trước và sau từng cấu hình khác đúng ba lần. Không chọn kết quả tốt nhất giữa các seed hoặc trộn các cấu hình theo đơn. Hai GPU dùng cho sàng lọc và replay riêng. Bốn cấu hình xác nhận đều dùng CPU.

| Cấu hình | U trung bình | Vải (m) | Lượt chạm 87% | T87 giới hạn (s) | Số lần đánh giá native (triệu) |
|---|---:|---:|---:|---:|---:|
| 4C · `finish` | 87,022118% | 7.007,836 | 4/6 | 107,18 | 27,69 |
| 4D · `escape` | 86,923721% | 7.015,900 | 2/6 | 114,72 | 28,48 |
| 4C + PGO · `pgo` | 86,984810% | 7.010,770 | 3/6 | 106,47 | 33,25 |
| **4D + PGO · `escape+pgo`** | **87,046077%** | **7.006,076** | **4/6** | **104,30** | **34,00** |

U của một seed bằng tổng diện tích chi tiết chia tổng diện tích vải trên 11 đơn. Bảng lấy trung bình sáu U gộp. Vải là tổng chiều dài cho 11 đơn, sau đó lấy trung bình. T87 tính từ thời điểm gọi từng tiến trình đến khi U gộp đạt 87% và cả 11 đơn đã có ba phương án. Lượt không chạm mốc đóng góp 120 giây vào trung bình giới hạn. Hai lượt hụt của 4D + PGO là 1879 và 2029. Mức giảm 10,41 giây so với 4D áp dụng cho chỉ số này. Các lần giải vẫn sử dụng gần hết ngân sách.

| Seed | 4C | 4D | 4C + PGO | 4D + PGO | Chênh 4D + PGO so với 4D (điểm %) |
|---:|---:|---:|---:|---:|---:|
| 1061 | 87,021631 | 86,872829 | 87,185791 | 87,086515 | +0,213686 |
| 1303 | 87,248332 | 86,977378 | 86,791832 | 87,093815 | +0,116436 |
| 1487 | 86,891823 | 87,046386 | 87,019948 | 87,050724 | +0,004338 |
| 1607 | 87,176246 | 87,091306 | 87,186967 | 87,261907 | +0,170601 |
| 1879 | 86,783911 | 86,786265 | 86,834886 | 86,867562 | +0,081297 |
| 2029 | 87,010763 | 86,768162 | 86,889432 | 86,915939 | +0,147778 |

### Mức cải thiện và giới hạn

- **So với 4D**, `escape+pgo` thực hiện thêm 19,36% lượt đánh giá native trong cùng thời gian, tăng U trung bình 0,122356 điểm phần trăm, tiết kiệm 9,824 m vải trên 11 đơn. Xét riêng 66 cặp đơn và seed, có 40 thắng, 1 hòa, 25 thua. U trung bình tăng ở 8/11 đơn, giảm ở 228, 232161 và 54304. Bỏ từng đơn rồi tính lại U gộp vẫn tăng 0,098788 đến 0,149028 điểm phần trăm. Bỏ V3207-BLUE vẫn tăng 0,104522 điểm.
- **So với 4C**, `escape+pgo` thắng 4/6 seed nhưng chỉ tăng 0,023959 điểm phần trăm và tiết kiệm 1,760 m. Bỏ IN51 làm chênh lệch thành −0,015920 điểm, bỏ 232161 làm chênh lệch thành −0,007125 điểm. Chỉ riêng PGO trên 4C tăng thông lượng nhưng U trung bình giảm 0,037308 điểm. Vì vậy chưa đưa cấu hình mới vào mặc định.
- Ở giây 60, U gộp trung bình của 4D + PGO là 86,669281%, so với 86,627181% của 4D và 86,624524% của 4C. Mục tiêu U 87,5%, T87 trong 60 giây và mốc 90% đều chưa đạt trên phép đo này. Không suy rộng sang 600 giây, máy khác hay bộ đề khác.
- 4D gốc thấp hơn 4C ở sáu seed mới. Kết quả ba seed cũ không thay thế được đối chứng cùng máy, cùng lịch. Đây là phép thử ngẫu nhiên theo giới hạn thời gian trên một máy. Chạy lại có thể đổi thứ tự công việc và kết quả dù giữ seed.

## Sàng lọc ở 45 giây

[Ba lượt sàng lọc](evidence/screens.json) gồm 34 lượt chạy đủ bộ, 374 lần giải đơn, 1.122 phương án qua checker và 374/374 lần thoát đúng hạn. Nhóm sàng lọc dùng seed 223, 317 và 727. Số seed khác nhau vì có hướng bị loại sau lượt đầu hoặc được thêm sau khi có kết quả profiling. Chỉ so với đối chứng trên đúng các seed của mỗi dòng.

| Cấu hình | Số seed | U gộp trung bình | Chênh so với 4D, điểm phần trăm |
|---|---:|---:|---:|
| 4D | 3 | 86,380509% | 0 |
| 4D + PGO | 2 | 86,468122% | +0,137091 |
| 4C + PGO | 2 | 86,452888% | +0,121857 |
| 4D + PACK | 3 | 86,459018% | +0,078510 |
| 4D + phân bổ thích nghi | 3 | 86,396251% | +0,015742 |
| 4D + ba sơ đồ phụ | 3 | 86,374621% | −0,005888 |
| 4D + ba tối ưu native | 3 | 86,337355% | −0,043154 |
| Lọc pivot theo tải | 1 | 86,470366% | −0,009099 |
| Mở pivot đến 640 chi tiết | 1 | 86,284600% | −0,194865 |

Kho sơ đồ phụ được dùng lại 388 lần với 10 lượt cải thiện được ghi nhận. Bộ phân bổ đổi 772 trong 5.392 lượt. Giới hạn mới cho pivot chỉ có một lần sàng lọc, chưa đủ để kết luận trên đơn lớn nói chung. Chọn hai bản PGO để kiểm tra trên seed mới nhờ bằng chứng về tốc độ cố định lẫn U ở 45 giây. Giữ chiến lược tìm kiếm của hai đối chứng để tách tác động của trình biên dịch và pivot.

### Hai A100 phục vụ 11 đơn cùng lúc

| Đường CUDA yêu cầu | Đơn chạy đủ đường | U gộp | Chênh so với PACK cùng cờ, điểm phần trăm |
|---|---:|---:|---:|
| CPU PACK | 33/33 trên CPU | 86,459018% | 0 |
| Giải mã quần thể | 33/33 | 86,395553% | −0,063466 |
| Đặt chi tiết | 33/33 | 86,398204% | −0,060815 |
| Cả hai | 23/33 | 86,403116% | −0,055902 |

Mỗi tiến trình được gán một trong hai GPU và xin khóa cho từng lượt xử lý. Nếu GPU đang bận, CPU tiếp tục tìm kiếm. Bảng giữ cả 10 lượt không chạy đủ hai đường. Không có lỗi CUDA được ghi nhận. Chỉ số thực thi cho biết có công việc CUDA hoàn tất, chưa cho biết phương án thắng được tạo trên GPU. Tất cả seed đều lẻ nên cách phân công theo thứ tự đơn giữ nguyên nhóm GPU giữa các lượt. Kết luận giới hạn ở cách chia hai GPU này.

## Vì sao chọn PGO

Một lần gọi `Native.search` kiểu 14 nhận bố cục hiện tại, thử thu ngắn dải vải và làm cho các chi tiết hết chồng lấn. [Phép đo theo thao tác](evidence/cpuBase.json) dùng 11 sơ đồ, hai seed, 48 vòng, một lượt làm nóng và ba lượt đo. Đối chiếu với mã 4D gốc bằng tọa độ, trạng thái bộ sinh số ngẫu nhiên và bốn bộ đếm. Có 22/22 trường hợp khớp ở mỗi bản dựng thành công. Bản thêm đồng hồ làm tăng thời gian khoảng 3,6% so với bản không ghi thời gian. VM không cung cấp hai bộ đếm phần cứng `cycles` và `instructions`.

| Thao tác trong style 14 | Tỷ trọng thời gian riêng |
|---|---:|
| Đánh giá năng lượng chồng lấn và gradient | 41,73% |
| Chọn vị trí chèn | 18,53% |
| Điều khiển tối ưu năng lượng | 12,37% |
| Di chuyển chi tiết | 9,97% |
| Nén dải | 7,66% |
| Dựng lại danh sách lân cận | 5,57% |
| Tính tải khi thử, khôi phục và đặt lại | 2,80% |

Các phần trăm trên chỉ áp dụng cho style 14. Ví dụ, [lọc cặp bằng AVX2](evidence/langBase.json) trong C++ nhanh gấp 2,58 lần bản vô hướng của cùng bộ lọc, tính cả chi phí đóng gói. C và C++ dùng chung nguồn. C AVX2 đạt 0,989 lần tốc độ C++ AVX2 và Rust AVX2 đạt 0,937 lần. Rust vô hướng nhanh hơn C++ vô hướng khoảng 14%. Việc đổi ngôn ngữ cho toàn bộ solver chưa có căn cứ. Riêng tối ưu lọc AVX2 chỉ đạt 1,005 lần so với cùng cờ AVX2 trên toàn lượt tìm kiếm.

[Đo GCC và các biến thể](evidence/cpuBase.json) cho thấy LTO đạt 1,028 lần, cấu hình `native` đạt 1,024 lần, tổ hợp ba thay đổi C++ đạt 1,024 lần. [Clang chạy riêng](evidence/clangBase.json) trên hai CPU còn trống, dùng đối chứng GCC trong chính lượt đó. Kết quả này có thể bị nhiễu bởi tải đồng thời.

[Ghi nhớ phép chiếu và cận hình học](evidence/energyBase.json) đạt 1,060 lần so với bản không bật hai thay đổi trong cùng replay. Bản kiểm chứng cũng thực hiện lại từng phép chiếu gốc. Khi kết hợp với PGO, hai thay đổi lại làm chậm bản PGO thuần trong cả 22 cặp của lượt đo không có chiến dịch chạy đồng thời.

### Xác nhận trên thư viện được triển khai

GCC ghi tần suất chạy trên ba sơ đồ 4D có sẵn thuộc đơn 228, IN51 và Z80252, với seed 941. Dựng lại `libcutting.so` bằng hồ sơ này, dùng đúng bản `libpopulation.so` của CPU. Bản kiểm tra chạy riêng PGO và bản kết hợp hình học lần đầu trên hai CPU dự phòng trong lúc sàng lọc. Vì thời gian có dao động, [lượt đo tách riêng cả ba thư viện](evidence/quiet.json) dùng cùng 11 lõi, sau khi dừng sàng lọc và trước khi khởi động seed tiếp theo.

| Tổng trung vị cho từng cặp, giây | CPU 4D | PGO | PGO và hình học |
|---|---:|---:|---:|
| 22 cặp đơn và seed | 7,978 | 6,675 | 7,180 |
| 16 cặp trên tám đơn ngoài tập huấn luyện | 5,489 | 4,600 | 4,938 |

Bản PGO thuần mất ít hơn khoảng 16,3% thời gian tìm kiếm cho cùng lượng công việc, tương đương thông lượng gấp 1,195 lần. Thư viện phát hành không xuất trạng thái bộ sinh số ngẫu nhiên. Phép kiểm tra này dùng mã băm tọa độ, tính hợp lệ và bốn bộ đếm. Bản có ghi trạng thái ngẫu nhiên trong phép đo đầu dùng cách huấn luyện rộng hơn, cần đọc riêng. Tất cả các đơn ngoài tập huấn luyện vẫn thuộc cùng bộ đề công khai.

## Đường CUDA

[Nsight Systems trên đơn 228](evidence/timeline.json) ghi 3.126 lần khởi chạy kernel trong lượt chẩn đoán 35 giây có cả hai đường GPU. Có 1.559 lần đặt chi tiết, 1.559 lần đếm cặp và 8 lần khôi phục quần thể. Thời gian kernel cộng dồn là 0,287 giây. Khoảng thời gian có kernel hoặc bản sao bộ nhớ chạy là 0,448 giây. Tổng thời gian phía host trong `cudaLaunchKernel` là 2,326 giây, trong `cudaStreamSynchronize` là 1,075 giây. Không cộng thời gian CPU và GPU để suy ra thời gian toàn đơn. Profiler có thể làm tăng chi phí gọi hàm.

Thử [gom bộ đếm vào cuối lượt tìm kiếm](launch/README.md) với giới hạn 32 MiB cho lịch sử. Phép đo buộc tọa độ và bộ đếm khớp CPU PACK, so trạng thái ngẫu nhiên của hai nhân CUDA và từ chối lỗi cấp phát hoặc thực thi.

| Phạm vi | Số lần gọi kernel đếm trước và sau | Tỷ số tốc độ lần đầu | Tỷ số tốc độ khi lặp |
|---|---:|---:|---:|
| [228 và IN51](evidence/launch.json), seed 223 | 206 → 16 | 1,078 | 1,102 |
| [Đủ 11 đơn](evidence/launch-all.json), seed 317 | 913 → 50 | 1,022 | 0,974 |

Kết quả 11 đơn dùng [GPU thứ nhất](evidence/launch-0.json) và [GPU thứ hai](evidence/launch-1.json) cho hai nhóm riêng. Tỷ số là tổng trung vị thời gian bản gốc chia cho tổng trung vị thời gian bản gom, có thời gian mở và giải phóng tài nguyên. Đây là replay cố định, mỗi lần một luồng gọi trên một GPU, với CPU 22 và 23 trong khi nhóm CPU khác đang sàng lọc. Mẫu và seed thay đổi cùng lúc nên chưa xác định riêng ảnh hưởng của từng yếu tố. Bản gom chưa được tích hợp vào luồng chấm đơn.

## Phần hiệu suất có thể lấy thêm bằng cách ghép lại

[Thí nghiệm ngoại tuyến](evidence/master.json) dùng 66 tệp kết quả từ hai cấu hình, ba seed và 11 đơn của đợt 4D. Mỗi tệp có ba phương án. Cho phép dùng thông tin từ nhiều lượt nên không đưa các số sau vào bảng thi theo thời gian.

| Phạm vi dần mở rộng | U gộp | Vải (m) |
|---|---:|---:|
| Lấy phương án tốt nhất theo từng đơn trong kho | 87,562813% | 6.964,684 |
| Thay sơ đồ ngắn hơn cùng tổ hợp, giữ cấu trúc sẵn có | 87,617055% | 6.960,391 |
| Tối ưu nguyên các tổ hợp và số lớp | 87,777920% | 6.947,736 |
| Cận từ bài toán tuyến tính trên đúng tập cột này | 87,809142% | 6.945,273 |

HiGHS báo tối ưu ở cả 11 bài toán nguyên giới hạn. Đổi cách phối tổ hợp và số lớp tiết kiệm thêm 12,655 m so với chỉ thay sơ đồ cùng tổ hợp. Trong phạm vi kho này, ngay cả cận tuyến tính vẫn cách 90% khoảng 2,19 điểm phần trăm. Để vượt cận cần tạo được sơ đồ ngắn hơn hoặc tổ hợp mới. Kết quả không đặt cận cho các cách xếp chưa từng sinh ra.

## Kiểm tra và cách đọc chứng cứ

[Xem nhật ký kiểm tra](evidence/qa.txt) và [mã băm kho kết quả gốc](evidence/archives.sha256).

- 154 kiểm thử hồi quy Python và 51 kiểm thử về 4E và cặp thư viện. Rust có 14 kiểm thử chạy mặc định và hai kiểm thử AVX chạy riêng, cả hai đều qua. Hai lượt xuất một đơn 228 bằng CLI đã được chấm lại cả ba phương án và so với tệp phương án tốt nhất.
- Chấm độc lập ba phương án cuối của từng đơn bằng checker từ `7619e3c`, tắt cache, ngưỡng 0,01 mm. Tổng cộng 638 lần giải đơn có tính điểm trong 58 lượt chạy đủ bộ, với 1.914 phương án hợp lệ. Vòng xác nhận đóng góp 264 lần giải và 792 phương án. Lần thoát muộn nhất trong sáu seed xác nhận là 118,320 giây.
- Thử khởi động 22 giây với hai đơn có sáu phương án hợp lệ nhưng chưa kích hoạt Duet, bị loại trước sàng lọc. Các lượt đo bằng profiler, replay, kiểm tra CLI và ghép sơ đồ không tính vào 638 lần giải. Các điểm trung gian theo thời gian lấy từ trace công bố của solver. Chỉ ba phương án cuối của mỗi đơn được chấm độc lập trong chiến dịch.
- Ba lượt sàng lọc bổ sung dần các trình chạy và kiểm thử nên manifest của chúng khác nhau. Chỉ so các cặp trong cùng lượt sàng lọc. Sáu lượt xác nhận có cùng mã băm nguồn, thư viện, dữ liệu, CPU và môi trường. So khớp lại toàn bộ CSV và manifest của vòng xác nhận bằng lệnh dưới đây, không cần GPU hay thư viện native.

```bash
python -m phase4e.readout phase4e/evidence
```

Để tiếp tục nghiên cứu, ưu tiên tạo thêm sơ đồ có tổ hợp kích cỡ khác cho những đơn chiếm diện tích lớn và đo khả năng tìm thấy chúng trong 60–120 giây. Đối chứng cần giữ cả 4C lẫn 4D + PGO. Việc giảm số lần gọi CUDA đơn thuần chưa cho thấy lợi ích ổn định trên 11 đơn.
