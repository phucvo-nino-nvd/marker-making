# 4C · Đo chi phí chuyển lượt quét `free_x` sang CUDA

## Thử trong lượt tìm kiếm Native đầy đủ

Tạo thư viện thử nghiệm ở đường dẫn mới. Chỉ thực hiện trên máy có CUDA 12.8, A100 và quyền dùng GPU đã cấp cho lượt thử nghiệm.

```bash
python -m phase4c.gpu.build /tmp/4c-checked.so --pack --replay > /tmp/4c-checked-build.json
```

**Khi chạy toàn solver có Population, phải dùng cặp thư viện cùng bản build.** Hàm `pop_create` nhận trực tiếp con trỏ `iu::Tables` do `iu_create` tạo. Hai bản biên dịch khác cách bố trí `Tables` hoặc `Profile` có thể đọc sai bộ nhớ dù tên hàm vẫn khớp. Tạo một thư mục mới rồi dùng đúng thư mục đó làm `CUTTING_LIB_DIR` cho tiến trình thử nghiệm.

```bash
python -m phase4c.gpu.build /tmp/4c-pair/libcutting.so --pack --population > /tmp/4c-pair-build.json
```

### Kiểm tra lượt tìm kiếm và một đơn thật

`FULL` trỏ đến thư mục cha của 11 thư mục có snapshot `90.json` như trong [hướng dẫn chung](../README.md). Cần có cặp CPU `next`, binary `strip`, checker gốc và thư mục `runs/fulldeep/lib` từ bước replay. Dùng đúng UUID A100 được cấp, thư mục khóa chung của máy và các CPU được phép. Ví dụ này dùng CPU 22 và 23. Chỉ chạy replay trên GPU dành riêng cho phép đo.

```bash
export CUDA_VISIBLE_DEVICES="${IU_CUDA_UUID:?Cần UUID A100 đã cấp}"
export IU_CUDA=1
export IU_CUDA_GATES="${IU_CUDA_GATES:?Cần thư mục khóa GPU dùng chung}"
taskset -c 23 python -m phase4c.gpu.replay "$FULL" --cpu-libs runs/fulldeep/lib \
  --gpu-lib /tmp/4c-checked.so --repeats 4 --output gpu-native.json
taskset -c 22,23 python -m phase4c.gpu.cold runs/cold-IN51 \
  --metadata /tmp/4c-pair-build.json --cores 22 23 --order IN51 --seeds 223 317 --seconds 45
```

`cold` giữ khóa GPU của repo suốt hai phía. Chương trình khởi chạy tiến trình mới cho từng seed và từng cấu hình, đảo thứ tự ở seed thứ hai. Cả hai giữ chiến lược CPU và bật Rust AVX. Chỉ bản GPU chuyển một phần style 14 sang CUDA. Thống kê `gpu_layouts` của Population vẫn bằng 0. Xem `dispatch.json` để xác nhận số lần chạy GPU thành công, chuyển về CPU và lỗi. Thời gian thoát gồm khởi tạo CUDA và ghi thống kê, không gồm lấy khóa và kiểm lại bằng checker tham chiếu. Không dùng một UUID để chạy 11 bản CUDA cùng lúc.

`--population` dựng thêm `libpopulation.so` từ `population/repair.cpp`, `kernel.cpp` và `grid.hpp` trong cùng cây mã tạm, dùng đúng header đã chèn, cùng các cờ định nghĩa và thêm `-march=native` như bản Population gốc. Máy build cần `nm` và `readelf`. Liên kết bắt buộc phân giải đủ symbol, chỉ giữ phụ thuộc vào `libcutting.so` khi cần và tìm thư viện cạnh nhau qua `$ORIGIN`. Trước khi xuất, chương trình nạp cả hai thư viện rồi truyền một bảng hình chữ nhật qua `iu_create → pop_create → pop_prepare`. Kết quả phải đủ bốn tổ hợp hướng và không đổi tám bộ đếm GPU. Xem `cutting_linkage`, `population.linkage`, `population.smoke`, lệnh biên dịch và mã băm trong JSON. Kiểm tra nhỏ này chưa xác nhận kết quả của đơn thực. Tùy chọn này không dựng plugin riêng `libpopulation_cuda.so`. Để đo lượt đầu, chạy solver bằng tiến trình mới trên GPU đã được cấp riêng.

`build.py` lấy mã nguồn từ `solver/cutting/native`, kiểm tra từng vị trí chèn rồi tạo bản riêng trong thư mục tạm. C++ phía CPU dùng cờ Native với `IU_C_CPU`, thêm `IU_C_PACK` khi có `--pack`. `nvcc` chỉ biên dịch phần CUDA và liên kết thư viện. ABI `iu_search` và checker giữ nguyên. `--replay` cho phép đọc bốn bộ đếm cả khi layout bị từ chối, giống thư viện đối chứng của `phase3a.energy_replay`. Dùng `phase4c.gpu.replay` với ba thư viện scalar, packed và GPU. Mỗi tiến trình đo cần một lõi CPU và một GPU đã được gán. Không cài thư viện này đè lên thư viện mặc định.

Chỉ style 14 có thể gọi GPU, trong `Insertion::place`. Mặc định marker dưới 96 chi tiết dùng CPU, có thể đặt lại bằng `--min-items`. Đây là ngưỡng thử nghiệm sau khi một marker nhỏ chạy chậm trên GPU. Vật cản rỗng, trên 1.536 vật cản hoặc kích thước không phù hợp cũng dùng CPU. Lỗi cấp phát, hết dung lượng cache, lỗi CUDA hoặc giá trị x bất hợp lệ làm khôi phục bộ đếm, thử lại toàn bộ lần đặt trên CPU và tắt GPU cho đối tượng Native đó. Kết quả CPU dự phòng vẫn phải qua kiểm tra hợp lệ. Để quay lại cấu hình cũ, chọn lại thư viện CPU.

Hai hướng cùng chi tiết dùng chung danh sách vật cản và các y. Mỗi block xử lý một y của một hướng. CPU dùng kết quả quét để xét ứng viên đúng thứ tự và tinh chỉnh từng hướng bằng `free_in` gốc. Giữ nguyên ngưỡng, số vòng và RNG. Cache theo từng `Tables` dùng địa chỉ profile ổn định làm khóa, gán chỉ số tăng dần. 64 mốc tra cứu được dựng lại bằng chỉ số 32-bit từ các đoạn gốc, kể cả mốc vượt 255. Khi bộ đệm GPU còn chỗ chỉ tải phần mới, khi tăng dung lượng tải lại toàn bộ mảng tương ứng. Gói vật cản, dãy y và kết quả dùng bộ nhớ pinned được tái sử dụng. Mỗi lần tạo Native mới có cache riêng. Không dùng chung một Native giữa các luồng.

Theo mặc định, kernel lưu vị trí x sau mỗi cặp được xét. CPU trả lại ngưỡng thực tế của từng y sau khi chọn và tinh chỉnh, đánh dấu các y đã bỏ qua. Kernel thứ hai tìm lần đầu x đạt ngưỡng để tái hiện đúng số cặp CPU xét trước khi dừng. Bộ đếm đó đo công việc logic của CPU. GPU có thể đã nội suy nhiều đoạn hơn. Nếu chỉ cần thử thời gian, có thể build riêng với `--pack --no-pairs` để bỏ bước này. Khi đó `pairs` thiếu toàn bộ phần quét thô trên GPU. Không dùng biến thể này để kết luận bốn bộ đếm trùng khớp. Hai tùy chọn `--no-pairs` và `--replay` loại trừ nhau.

`iu_gpu_stats(void*, uint64_t*)` trả 1 khi đọc được tám giá trị của một đối tượng Native, theo thứ tự `attempts`, `success`, `fallback`, `errors`, `profiles`, `h2d_bytes`, `d2h_bytes`, `gpu_us`. `profiles` là số profile đã đưa vào cache riêng. Các bộ đếm còn lại tích lũy qua mọi lần gọi, gồm cả khởi động. `gpu_us` tính thời gian máy chủ trong phần thử dùng GPU, gồm chuẩn bị gói, cache, truyền, chờ, chọn ứng viên, tinh chỉnh và tính bộ đếm. Để quyết định có nên dùng, so thời gian toàn bộ `iu_search` với CPU packed trên cùng đơn, seed và checkpoint, kiểm tra output, bốn bộ đếm và checker. Báo riêng lượt đầu, trường hợp GPU hoạt động và trường hợp chỉ dùng CPU. Phép đo này chưa thay thế chạy toàn bộ solver theo giới hạn thời gian thực.

## Đo riêng phần quét

Mục tiêu là kiểm tra một quyết định hẹp. Khi `Neighborhood::patch` trong style 14 chèn lại một chi tiết, có đáng gửi cả lưới và các điểm tiếp xúc của một hướng đặt sang A100 hay không? Một chi tiết phụ thuộc vị trí vừa chèn của chi tiết trước. Vì vậy phép so chính dùng **một kernel cho mỗi hướng**, đối chiếu với CPU có cắt sớm.

## Chạy từ thư mục gốc

Cần Python với các phụ thuộc của checker, CUDA 12.8 và `nvcc` trong PATH. Truyền các thư mục tên đơn hàng có `30.json`. Ví dụ dưới đây dùng các thư mục con của lượt 223.

```bash
python -m phase4c.gpu.pilot ~/base/runs/early/223/finish/*/ --seed 223 > /tmp/4c-gpu.jsonl
```

Chương trình biên dịch một lần cho `sm_80` trong thư mục tạm rồi chạy một tiến trình riêng cho mỗi đơn. Mỗi dòng JSON có mã băm đầu vào, checkpoint và năm header gốc. `order_profile.native_replay.marker` kiểm tra checkpoint và chọn marker lớn nhất theo chiều dài nhân số lớp. Bản sao `place.hpp` được gắn điểm ghi nhận trước và sau lượt quét thô, rồi sau tinh chỉnh. Nếu cấu trúc nguồn thay đổi, bước biên dịch dừng khi không tìm được đúng một vị trí cho mỗi thay đổi. Không sửa solver và không ghi checkpoint.

## Đọc kết quả

Mỗi đơn chạy `Neighborhood::run(...,levels,true)` đúng một lần để ghi dữ liệu, mặc định 40 vòng. Dừng ghi ở 512 hướng hoặc trước khi bộ nhớ tạm chứa các khoảng chờ vượt 256 MiB. `truncated=true` báo chỉ đo đoạn đầu. `skipped` báo không có lượt quét đủ điều kiện. Mỗi lượt có cùng tọa độ y và thứ tự vật cản như bản gốc, bao gồm cả y mà CPU có thể bỏ qua khi đã tìm được vị trí tốt. Mỗi đường đo khởi động một lần rồi lấy trung vị 5 lần phát lại cùng dữ liệu. Có thể đổi bằng `--repeats`. Số lượt lặp chỉ phục vụ đo thời gian.

| Trường | Cách hiểu |
|---|---|
| `batches`, `queries`, `adaptive_probes` | Số hướng có vật cản, số y trên lưới và điểm tiếp xúc, số y CPU thực sự phải thử. |
| `cpu_adaptive_ms` | CPU một luồng gọi `Insertion::free_x` gốc với ngưỡng cập nhật theo vị trí tốt nhất và bỏ qua các y không thể thắng. |
| `cpu_full_ms` | CPU tính mọi x với ngưỡng vô cực, cùng lượng truy vấn với GPU, rồi chọn vị trí tốt nhất theo thứ tự gốc. |
| `gpu_orientation_ms` | Đóng gói vật cản và các y, H2D, khởi chạy, D2H, chờ stream và chọn kết quả trên CPU cho từng hướng. Bộ đệm pinned được cấp trước. |
| `gpu_grouped_ms` | Cùng chi phí nhưng gom toàn bộ dữ liệu đã ghi vào một kernel. Đây là kịch bản lạc quan vì đã biết trước các trạng thái phụ thuộc nhau. |
| `grouped_events_ms` | Một lượt chẩn đoán riêng bằng CUDA events đo H2D, kernel và D2H. Các trường thời gian khác dùng `steady_clock` phía máy chủ. |
| `replay_setup_ms`, `cuda_init_ms`, `alloc_ms`, `profile_h2d_ms` | Dựng chỉ mục, đóng gói profile và cấp vùng kết quả tham chiếu, khởi tạo CUDA, cấp bộ đệm, tải profile một lần. Các chi phí này tách khỏi thời gian lặp. |

Điều kiện đầu tiên là `exact=true`. Tính bằng double, tắt gộp phép nhân và cộng. Mỗi luồng xử lý một y, giữ thứ tự cập nhật khoảng chờ như CPU. Cả hai chế độ GPU phải khớp từng giá trị x hữu hạn của CPU với ngưỡng vô cực. Chi phí, x, y và ID hướng thắng của mọi chế độ phải khớp chính xác với kết quả ghi ngay trước bước tinh chỉnh của solver. Sai khác, lỗi CUDA hoặc quá hạn làm chương trình trả mã lỗi. `native_feasible` mô tả layout do lần chạy CPU trả về.

Đánh giá tiềm năng bằng tổng `cpu_adaptive_ms` chia tổng `gpu_orientation_ms` trên cùng các đơn hợp lệ. Nếu tỷ số không vượt 1 thì giữ CPU cho phương án này. Nếu vượt 1, cần tính tiếp chi phí khởi tạo, cập nhật profile phát sinh và tranh chấp GPU giữa các đơn trước khi thử tích hợp. Lượt quét không bao gồm chuẩn bị danh sách gốc, tạo lưới y, tinh chỉnh cục bộ, `Energy::solve`, hoặc phần còn lại của solver. Tỷ số trên chưa chứng minh giảm thời gian toàn đơn hay giữ nguyên U.

## Thử nghiệm ghép hai hướng trên cùng chi tiết

Chạy từ thư mục gốc với các thư mục đơn chứa `90.json`. Tùy chọn `--levels 48` đặt số vòng của style 14 giống đối chứng CPU. Lưới của từng lần `patch` vẫn dùng giá trị 56 do solver chọn.

```bash
python -m phase4c.gpu.pilot --paired --levels 48 --checkpoint 90 --seed 223 /path/to/finish/*/ > /tmp/4c-gpu-v2.jsonl
```

`--paired` giữ các phép đo trên rồi thêm bốn phép đo gồm **quét thô và tinh chỉnh cục bộ**. Hai hướng của một lần gọi `Insertion::place` có cùng vật cản và dãy y. Chỉ profile phụ thuộc hướng, nên GPU có thể tính mọi x thô của cả hai hướng trong một lần. CPU chọn và tinh chỉnh lần lượt, truyền đúng kết quả vừa tính từ hướng thứ nhất sang hướng thứ hai. Không ghép hai chi tiết liên tiếp. Nếu sắp vượt hạn mức ghi, dừng trước khi ghi dở cặp.

| Trường | Phép đo |
|---|---|
| `cpu_place_ms` | CPU với ngưỡng cắt động, tinh chỉnh từng hướng. |
| `gpu_pair_ms` | Kernel cũ ghép các hướng của một chi tiết, CPU tinh chỉnh. |
| `gpu_tiled_orientation_ms` | Kernel mới, một lần gửi và nhận cho mỗi hướng. |
| `gpu_tiled_ms` | Kernel mới, một lần gửi và nhận cho mỗi chi tiết. |

Kernel mới dùng một block 128 luồng cho mỗi y của mỗi hướng. Các luồng đọc song song biên trái và phải trước khi biết điểm dừng, vì vậy có thể phát sinh truy vấn thừa. Luồng đầu duyệt các khoảng theo thứ tự CPU, dùng lại vùng nhớ dùng chung của các vật cản đã xử lý để lưu khoảng chờ. Mỗi vật cản cần 32 byte, giới hạn 48 KiB mỗi block. Hai hướng dùng chung một gói gồm hình học vật cản, chỉ mục profile và dãy y. Gói được tạo lại mỗi lượt, dùng lại bộ đệm pinned. `packet_alloc_ms` đo cấp phát ban đầu. `tiled_pair_h2d_bytes` là dung lượng gói cộng dồn khi ghép hướng, D2H giữ nguyên số byte của phép đo ban đầu.

`placements` đếm số chi tiết được đặt lại, `two_turns` đếm số có hai hướng. Các trường `*_dispatch_ms` đo phần đóng gói, H2D, kernel, D2H và chờ stream, đã nằm trong tổng thời gian. Các số là trung vị riêng, không cộng thêm. `paired_exact=true` yêu cầu khớp cả từng x thô, vị trí thắng trước tinh chỉnh và vị trí, ID hướng, chi phí sau tinh chỉnh với bản gốc. Đối chiếu `cpu_place_ms` với ba phép đo mới trên cùng dữ liệu. Các phép đo vẫn chưa tính khâu `prepare`, tạo lưới, thời gian còn lại của solver và ảnh hưởng khi nhiều đơn cùng dùng GPU.
