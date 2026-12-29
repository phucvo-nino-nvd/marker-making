# Đối chiếu các phần đã chuyển sang Rust

Mốc gốc là [af50b2a](https://github.com/phucvo-nino-nvd/marker-making/commit/af50b2a80a1b71ca84397d30858929148b21d8de). Mỗi phép đo dưới đây kiểm tra một luồng riêng. Chạy từ gốc repo trên Linux x86-64 sau khi cài các gói trong [requirements.txt](../requirements.txt) và kích hoạt môi trường Python.

| Luồng | Đối chứng | Thay đổi cần đo |
|---|---|---|
| Bộ lập kế hoạch `cutting` cho đơn có ràng buộc | Hai thư viện CPU C++ | Thư viện [Rust](../solver/src/native/lib.rs) chung cho hình học, tìm kiếm và quần thể |
| `bench.py` mặc định, 11 đơn 0 mm | `./script/run.sh perf orders cpu` | `cpu-rot` tái sử dụng kết quả xoay khi chỉ thay đổi tịnh tiến |

Web và `./script/run.sh order` giải đơn hàng và tấm cố định trên CPU. Với đơn hàng xoay tự do 0°/180° không có giới hạn hay chỉnh sửa, hai solver có thể chạy song song theo [điều kiện chọn solver](../solver/README.md#cutting-plans). Kiểm tra trường `engine` trong `--report` để biết lượt chạy đã dùng thuật toán nào.

Hai cấu hình của `nest` dùng chung mã nguồn trong [solver](../solver/README.md). Chạy `./script/setup.sh` để tạo `solver/target/release/nest` cho đơn hàng 0 mm và `solver/target-train/release/nest` cho tấm cố định 1 mm. Lệnh `--print-gap-mm` của từng tệp phải trả về lần lượt `0` và `1`. Khi chọn bản dựng riêng, đặt `IU_NEST_BIN` cho đơn hàng hoặc `IU_TRAIN_BIN` cho tấm cố định bằng đường dẫn tuyệt đối. Trình chạy `perf.speedup` tạo bản dựng riêng theo từng cấu hình.

## Kết quả kiểm tra ngày 27/12/2026

Đo tại mã nguồn `8d335ad`, Ubuntu 24.04.2 trong WSL, AMD Ryzen 7 7735HS, ghim một CPU logic, Rust 1.99.1 và g++ 13.3.0. Build bằng script của repo, bật `CUTTING_AVX2=1` cho Rust. Thử cả 11 file trong `data/orders`, seed 223, năm lần mỗi file. Mỗi hàng dưới đây cộng trung vị thời gian của 11 file. Cột cuối tính theo thời gian Rust chia cho thời gian C++ rồi trừ 1.

| Lời gọi CPU | C++ (ms) | Rust (ms) | Thay đổi thời gian |
|---|---:|---:|---:|
| Dựng sơ đồ, cache trống | 276,64 | 220,96 | −20,13% |
| Dựng sơ đồ, dùng lại cache | 35,21 | 34,60 | −1,75% |
| Quần thể, cache trống | 438,54 | 452,57 | +3,20% |
| Quần thể, dùng lại cache | 75,61 | 60,45 | −20,04% |

Toàn bộ 220 cặp khớp vị trí, độ dài và bộ đếm, cả hai đầu ra trong từng cặp đều qua checker. Các lần đo ngắn trước đó cho thấy thời gian dao động, nhất là khi dùng lại cache. Phần quần thể khởi tạo chậm hơn nên thư viện CPU Rust vẫn là tùy chọn cho `cutting`. Phép đo này chưa bao phủ toàn bộ đơn, U gộp, thời gian đạt cùng U, 100 mẫu train. Không suy rộng các số trên sang chế độ 11 đơn của `nest`.

Các kiểm tra đã thực hiện gồm 21 test crate Rust mặc định, 23 khi bật cả hai feature AVX2, 6 test biến đổi và quỹ đạo của `old`. Cả 74 test Python đã chọn đều qua, gồm 9 nhóm đối chiếu với 69 cặp ABI, một đơn tổng hợp chạy một làn `nest` cùng MILP và checker, và test dùng `strip`. Hai binary `nest` và `strip` trong kiểm tra tích hợp là bản debug. Phép đo trong bảng dùng thư viện release. Lỗi lệch 2,0033 mm khi hai chi tiết trùng nhau đã được sửa bằng cách giữ thứ tự xử lý các khóa bằng nhau và thêm trường hợp hồi quy.

## R1–R3 · Hình học và quần thể

`libcutting_rust.so` xuất chung bảy hàm `iu_*`, `pop_*` và `repair_*`. Mỗi worker tạo một bảng hình học riêng và hủy mọi quần thể mượn bảng trước khi hủy bảng. Python chọn trọn bộ thư viện khi import. Khởi động tiến trình mới để đổi backend. Bản C++ vẫn là mặc định.

```bash
mkdir -p perf/runs
CUTTING_LIB_DIR="$PWD/perf/runs/cpp" CUTTING_BACKEND=cpp ./script/setup.sh --native
CUTTING_LIB_DIR="$PWD/perf/runs/rust" CUTTING_BACKEND=rust CUTTING_AVX2=1 ./script/setup.sh --native

CUTTING_LIB_DIR="$PWD/perf/runs/rust" CUTTING_REFERENCE_DIR="$PWD/perf/runs/cpp" \
  ./script/run.sh test test/test_native_rust.py -v

taskset -c 0 ./script/run.sh bench native data/orders --cpp-dir perf/runs/cpp --rust-dir perf/runs/rust \
  --seed 223 --repeat 5 > perf/runs/native-paired.json
```

Nếu CPU 0 nằm ngoài tập CPU được cấp, thay bằng một CPU khả dụng và dùng cùng lựa chọn cho mọi lượt. Khi đo bản Rust portable và bản AVX2 riêng, hãy dùng hai thư mục thư viện khác nhau.

Tắt `CUTTING_AVX2` hoặc đặt bằng 0 khi build để đo Rust thuần. Giá trị 1 bật kiểm tra AVX2 lúc chạy cho hai phép tính. Khi tạo đường biên, CPU xét bốn đỉnh cùng lúc bằng số thực 64 bit. Khi xếp trên lưới, CPU xét tám hàng số nguyên cùng lúc. Máy thiếu AVX2 dùng phần scalar. Các phép nhân và cộng hình học giữ riêng để khớp thứ tự làm tròn.

Mỗi file đóng góp một phối cỡ nhỏ, tối đa hai bộ. Mỗi cặp chạy cùng seed, style 20 với 32 mức, hoặc hai thế hệ quần thể với batch 8 và lưới 96 hàng. Lần đầu dùng cache rỗng. Lần sau giữ cache và xóa quần thể cũ. Hai backend chạy trong tiến trình riêng, đảo thứ tự giữa các lần. Phép đo bỏ qua khởi động, nạp thư viện và thời gian checker độc lập.

JSON lưu SHA-256 đầu vào và thư viện, số phép tính, thời gian, độ dài và lỗi. So tọa độ trong phạm vi 1e-8 mm, giữ ngưỡng 0,01 mm của checker cuối. `totals` cộng các trung vị theo file. Tỷ số thời gian C++ chia thời gian Rust lớn hơn 1 nghĩa là Rust nhanh hơn. Nếu có sai khác, lệnh thoát với mã 1 và bỏ tỷ số cho nhóm liên quan. Phép đo này chỉ bao phủ các lời gọi CPU trên phối cỡ đã chọn.

Để đo thư viện CPU Rust trên đơn thật, đặt cùng giới hạn 12 bộ mỗi sơ đồ cho cả hai lượt nhằm chọn `engine=cutting`. Dùng đường dẫn đầu ra mới.

```bash
CUTTING_LIB_DIR="$PWD/perf/runs/rust" CUTTING_BACKEND=rust \
  ./script/run.sh order data/orders/IN51.json perf/runs/IN51-rust.json --seconds 60 \
    --max-sets 12 --report perf/runs/IN51-rust-report.json
./script/run.sh check data/orders/IN51.json perf/runs/IN51-rust.json --max-sets 12
```

Đối chiếu cùng lệnh với `CUTTING_BACKEND=cpp`, `CUTTING_LIB_DIR="$PWD/perf/runs/cpp"` và file đầu ra khác. Giữ cùng seed, số worker, thời gian, trạng thái `strip` và phương án khởi đầu. Dùng báo cáo để xác nhận bộ đếm tìm kiếm có tăng.

## R4 · Solver 11 đơn

`cpu-rot` bật AVX, checker ứng viên và `IU_C_ROT_CACHE=1`. Mỗi bộ đánh giá lưu tối đa hai tổ hợp góc xoay và phản chiếu. Cache giữ tọa độ sau phép nhân và cộng tuyến tính, chưa cộng tịnh tiến. Khi gặp góc khác hoặc xoay liên tục, solver vẫn dùng đường biến đổi gốc. Checker cuối chạy lại độc lập. Chế độ `cpu` tắt riêng cache xoay.

```bash
IU_ORDER_TIMINGS=1 ./script/run.sh perf orders cpu --output perf/runs/cpu-01
IU_ORDER_TIMINGS=1 ./script/run.sh perf orders cpu-rot --output perf/runs/rot-01
./script/run.sh bench --audit --output perf/runs/cpu-01
./script/run.sh bench --audit --output perf/runs/rot-01
```

Cần 16 lõi vật lý. Hai lượt dùng seed 223, giới hạn 90 giây mỗi đơn. Xác nhận `completed` trong `speedup.json`, đủ 11 bản ghi và `valid_count=11` trong `verified.json`. Lệnh audit có thể chấm kết quả dở dang. Đối chiếu U gộp và tổng chiều dài trước khi xét tốc độ. Với thời hạn cố định, cần xem số đề xuất hợp lệ và thời gian đạt cùng chất lượng.

`IU_ORDER_TIMINGS=1` ghi thêm `timings` trong từng `record.json`. Trường `search_wall_s` đo thời gian thực qua 16 luồng. `milp_and_assembly_s` đo giải số lớp và ghép nghiệm. `final_check_s` đo chấm cuối. Số liệu từng làn tách chuẩn bị dữ liệu, chờ tiến trình, chuyển kết quả và chấm ứng viên. Nhiều làn chạy đồng thời nên không cộng thời gian từng làn vào thời gian thực. Độ trễ chờ tiến trình bao gồm khởi tạo và I/O.

Để đối chứng ở khối lượng cố định, chạy `./script/run.sh test-rust --test worker_equivalence --test avx_equivalence`. Khi đo thời gian bằng chế độ replay, dùng cùng dữ liệu đầu vào, trạng thái và số vòng lặp ở cả hai lượt, chỉ đổi `IU_C_ROT_CACHE=0/1`. Đối chiếu trace và trạng thái trước khi so `elapsed_ns`.

## Điều kiện đổi mặc định

Chỉ đổi mặc định sau khi kết quả hợp lệ, U gộp giữ nguyên hoặc tăng trên các lần chạy ghép cặp, có xác nhận trên mẫu chưa dùng để tối ưu và tốc độ đạt mục tiêu. Mốc đề xuất là tăng 15% cho module và 5% cho toàn bộ luồng ở cùng chất lượng. Kiểm tra riêng 33/33 phương án khi luồng xuất ba phương án mỗi đơn. Có thể quay lại ngay bằng backend `cpp`, chế độ `cpu`. Dùng thư mục kết quả mới cho mỗi lần chạy.
