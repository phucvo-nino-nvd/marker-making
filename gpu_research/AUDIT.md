# Kiểm toán A100 · solver e0903e7

## Quyết định

Giữ `cache` ở dạng tùy chọn thử nghiệm. Bản này rút ngắn thời gian xếp chỗ trên A100 và giữ nguyên dữ liệu đầu ra của các mẫu thử. Tỷ trọng của tác vụ này trong toàn solver rất nhỏ. Mức chênh giữa các lần tìm kiếm chưa cho thấy có thể tăng số bộ một cách ổn định. Chưa thay đổi code mặc định. [Số đo theo từng phép thử](benchmarks/a100.json).

[Đánh giá Cutting Plan trên CPU](CUTTING_PLAN.md) dùng 11 đơn hàng. Kết quả A100 dưới đây chỉ áp dụng cho bài toán giác sơ đồ trên tấm vải có chiều dài cố định.

## Nguồn và điều kiện

- Bản gốc là `e0903e76c64096dc297d9a75606a34c185b51f82`. Worktree nghiên cứu riêng. Giữ nguyên scheduler, luồng CPU, hàm mục tiêu, góc xoay, quy tắc khóa và điều kiện dừng. Bản lấy mẫu thêm dấu thời gian và ghi dữ liệu. Bản đối chứng và bản cache không dùng công cụ ghi mẫu.
- Thunder Compute cấp một A100-SXM4-80GB, 81.920 MiB, SM80, 16 vCPU, RAM cấp 128 GB. CUDA Toolkit 12.8, Rust 1.99.1, g++ 11.4, Python 3.12.13, Torch 2.11.0+cu128 và Triton 3.6.0. Không ngoại suy sang 64 solver hay phần cứng Colab.
- Bản chuẩn và bản thử chỉ khác mã `slots.cu` ở cấp nguồn solver. Khi trích fatbin của hai binary và so với bản replay, mỗi cặp khác 5 byte. Kết quả `cuobjdump --dump-sass` chỉ khác dòng tùy chọn in thông tin `ptxasOptions = -v`.
- Biến thể được tạo trên bản sao solver. Khởi tạo xác minh một GPU nhìn thấy, UUID, dung lượng trống và gate. Luồng dùng chung có 8 solver, mỗi solver 2 luồng, gắn vào hai CPU không giao nhau. Dùng seed 223, thời hạn 290 giây và timeout 300 giây. Đảo A/B, B/A rồi A/B theo đợt. Chỉ có một seed và một lần mỗi cặp. Số ca chỉ phù hợp thử nghiệm ban đầu.
- Nsight Compute báo ERR_NVGPUCTRPERM. Nsight Systems không trả dữ liệu đủ để tính tỷ trọng kernel. Đo theo CUDA Events trong replay và log thời gian ở solver. Không có kết luận từ hardware counters, băng thông HBM, occupancy hay đồng hồ SM.

## Đo từng phép toán

Chọn batch đầu tiên có thật của từng ca đã chỉ định. Phần xếp chỗ chạy hết số object, nén chạy cố định 256 bước ở vòng đầu và 2.048 bước ở vòng xác nhận. Nén một bước chỉ kiểm tra số học, không dùng kết luận về tốc độ. Chạy một lần làm nóng, hai khối thứ tự đảo chiều, mỗi khối 5 lần trên mỗi đầu vào cho từng bản. Tính tỷ số trung vị thời gian A chia B trong từng khối, lấy trung vị giữa khối rồi giữa đầu vào. `total_ms` là khoảng từ kernel đầu đến kernel cuối trong một context đã giữ sẵn, bao gồm khoảng nghỉ trong chuỗi. Đo từng kernel bằng lượt riêng.

| Thay đổi | Vòng đầu | Xác nhận | Quyết định |
|---|---:|---:|---|
| Giảm khóa 64-bit bằng hai phép min 32-bit | 1,0070× | 0,9995× | Không giữ |
| Shuffle chỉ số mẫu thắng va chạm | 0,9815× | 0,9902× | Chậm hơn |
| Giảm trong warp cuối của update | 0,9985× | 1,0021× | Chưa thấy lợi ích |
| Kết hợp các thay đổi nén | 0,9782× | 0,9880× | Không giữ |
| Chỉ lưu số khoảng trống mỗi hàng | 0,9804× | 0,9695× | Chậm hơn |
| Lưu thêm khoảng cuối và biên trước nó | **1,0737×** | **1,0666×** | Đưa vào solver thử |
| Bỏ phép giảm khi cả warp không có hiệu chỉnh | 1,0379× | 1,0333× | Chỉ chẩn đoán, chuỗi nén không đạt so sánh số học |

### Điều gì làm cache nhanh hơn

Mỗi khối đặt các chi tiết của một sơ đồ theo thứ tự. Với từng hàng, bản gốc cần đọc số khoảng trống, từ đó tính địa chỉ khoảng cuối, rồi có thể cần thêm biên của khoảng trước. Bản thử lưu cả ba giá trị trong shared memory của khối, cập nhật sau thao tác cắt khoảng và dựng lại khi vào kernel. Bản chỉ lưu số khoảng lại chậm hơn. Kết quả này ủng hộ việc rút ngắn chuỗi đọc phụ thuộc địa chỉ. Compiler báo 48 thanh ghi mỗi luồng ở cả hai bản, bộ nhớ dùng chung tăng từ 72 lên 24.648 byte mỗi khối. Không có spill theo ptxas. Mỗi hàng có một luồng ghi tại bước cập nhật do launch.cpp kiểm tra tính duy nhất của dy. Các hàng được đồng bộ trước lượt đọc sau.

**Kiểm tra dữ liệu lặp.** Tên thư mục holdout là tên thực nghiệm. Khi kiểm SHA-256, mẫu 000002 chạy đơn có cùng nội dung với mẫu chạy song song, ở cả slots và compress. Vì thế 90 so sánh slots của cache khớp từng byte trên **8** đầu vào riêng biệt. Tỷ số 1,0666× tính trên bốn mẫu xác nhận, tức thời gian giảm 6,24%. Nếu chỉ xét ba đầu vào chưa dùng ở vòng đầu, các tỷ số là 1,0448×, 1,0897× và 1,0884×. Nén chỉ có thêm một đầu vào mới. Không diễn giải lần lặp thành dữ liệu độc lập.

### Tại sao chưa dùng Triton hoặc bản nén khác

- Trường khoảng cách FP32 của Triton qua kiểm tra cả 6 trường hợp. Sai khác tuyệt đối tối đa 0,00001526 mm. Hai đa giác nhỏ nhanh 1,21× và 1,18×, một đa giác nhỏ chậm 0,87×. Ba lô nhiều đa giác chỉ đạt 0,83×. Ở 2.048 bước, field chiếm dưới 0,1% tổng thời gian các kernel nén trong lượt profile, collisions khoảng 91,8%. Thay field bằng Triton không đáng để tích hợp.
- So sánh nén ở 1 bước đều đạt. Sau nhiều bước, chính bản gốc chạy lặp lại cũng sai khác so với lần số 0 trên cùng đầu vào. Trong mỗi nhóm 30 lượt A/A ở 256 bước chỉ 6 lượt khớp và ở 2.048 bước chỉ 4/20 lượt khớp. Những lượt khớp là lần số 0 tự so với nó. Các cặp A/B nén dài đều vượt ngưỡng `1e-5 + 1e-5 × |A|`. Thứ tự cộng FP32 bằng atomicAdd là một nguyên nhân khả dĩ. Chưa chứng minh đó là nguyên nhân duy nhất. Không nới ngưỡng và không đưa biến thể nén vào binary thử.
- Đo riêng nạp driver với 4 tiến trình tuần tự, mỗi tiến trình 8 vòng. Bỏ lần đầu mỗi tiến trình, trung vị setup với tạo và hủy context riêng khoảng 222,5 ms, với RTLD_NODELETE khoảng 211,6 ms. cuInit và tạo context vẫn tốn phần lớn thời gian. Số này đến từ phép thử riêng. Chưa giữ context qua gate hay thay kiến trúc CPU.

## Chất lượng tại cùng ngân sách

| Chế độ | Số cặp | Tổng A | Tổng B | Tăng / bằng / giảm |
|---|---:|---:|---:|---|
| 8 solver | 24 | 477 | 479 | 3 / 20 / 1 |
| 1 solver | 3 | 67 | 65 | 0 / 1 / 2 |

Chạy đơn cho 29 so với 29 bộ ở 000002, 18 so với 17 ở 000003, 20 so với 19 ở 000290. Ca 000003 đổi dấu khi thay tải. Ca 000290 giảm ở cả hai chế độ. Vì ba ca chạy đơn đã có trong tập chạy song song, cần giữ hai bảng kết quả tách biệt. Trong ba lượt chạy đơn của bản gốc chỉ có một dòng log xác nhận lưu nghiệm nén. Bản cache không có dòng nào. Đây là số liệu quan sát, chưa đủ để suy ra quan hệ nhân quả.

Tất cả 54 lượt A/B qua kiểm tra, đều có công việc GPU hoàn thành, không gặp timeout, watchdog, slot lỗi hay fallback được ghi log. Các lượt đều dùng gần hết ngân sách, nên số bộ là chỉ tiêu chính. Thử nghiệm không đo thời gian đạt cùng một nghiệm cố định.

Ở 8 solver, B tăng một bộ tại 000002, 000003, 000066 và giảm một bộ ở 000290. Trên 16 ca chưa dùng để lấy mẫu chỉ 000066 thay đổi. Tổng diện tích thừa WA từ checker giảm từ 29.886.605 xuống 29.039.829 mm². Không lấy kết quả này làm hiệu suất vải của đề chung kết.

Trong 24 lượt A, GPU có 160 lần gọi slots và 25 lần nén hoàn thành, ở B là 174 và 18. Trung vị tỷ số phần sau setup ở 83 nhóm có cùng kích thước là 1,0771×. Cùng kích thước không chứng minh cùng hình học. Bản ghi replay ở trên mới có cùng dữ liệu. Lời gọi GPU chiếm 1,028% tổng giây của các tiến trình A và 1,031% của B. Đây là tổng thời gian chờ và thực thi ở host, gồm cả setup. Không phải % GPU busy. Riêng slots sau setup chiếm 0,395% bên A. Với số việc giữ nguyên, tiết kiệm 6,24% ở phần đó tương ứng khoảng 0,025% tổng thời gian, trước các tác động gián tiếp lên tìm kiếm và cạnh tranh khóa.

Đợt lấy mẫu riêng trên 8 tiến trình ghi 67 lần lấy gate thành công và 6 lần khóa thất bại. Tổng thời gian giữ khóa có log là 28,56 giây trên cửa sổ khoảng 289 giây. Đây là phép đo có cả I/O capture và có thể bỏ sót nhánh thoát sớm. Khi không lấy được gate, solver bỏ qua lượt GPU. Không đánh đồng với fallback do kernel lỗi. Chưa có log xác nhận nghiệm nén được lưu trong 48 lượt đối chứng song song.

## Kiểm tra và tái lập

- Mỗi binary baseline và cache qua 77 kiểm thử thông thường và 8 kiểm thử CUDA. 5 kiểm thử generator cũng đạt. Cả 12 lệnh theo lô kết thúc với mã 0. Riêng mã 0 của lệnh profiler không chứng minh thu được counter.
- Sau khi tải về, cả hai tệp bằng chứng khớp SHA-256 từ máy thuê. Kiểm tra hash của 5 binary, đối chiếu 840 bản ghi so sánh với dữ liệu nhị phân và chạy lại checker cho 9 kết quả capture cùng 54 kết quả A/B. 840 là số phép so sánh đã kiểm toán, bao gồm các chuỗi nén có sai khác.

## Cách đọc hồ sơ

[Số liệu đã lọc](benchmarks/a100.json) giữ các tỷ số, thời gian, số lượng so sánh, số bộ và số liệu theo từng nhóm A/B. Mỗi giá trị speedup là thời gian A chia thời gian B. Tổng thời gian host là tổng trên các tiến trình và có thể lớn hơn thời gian đồng hồ của một đợt chạy song song. Tên screen chỉ vòng sàng lọc, holdout chỉ vòng xác nhận.

Các bản ghi thô, tệp nhị phân, thông tin cấp máy và môi trường chỉ lưu tại nơi đo. Theo [hướng dẫn chạy](README.md), có thể tạo lại bộ dữ liệu đo mới rồi chạy audit.py. Không thể suy ra từng lần phát kernel từ tệp tổng hợp. Mã có kiểm tra số lượng, tên tệp và chặn sai lệch slots. Kiểm toán phân biệt các lượt nén một bước bằng block -2. Chín lượt lấy mẫu ban đầu thiếu stdout, còn toàn bộ lượt A/B đều có log stdout và watchdog.

[Prompt cho thành viên tiếp tục tối ưu](HANDOFF.md) nêu thứ tự kiểm tra khi main thay đổi.
