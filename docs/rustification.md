# Đối chiếu các phần đã chuyển sang Rust

Mốc gốc là [af50b2a](https://github.com/phucvo-nino-nvd/marker-making/commit/af50b2a80a1b71ca84397d30858929148b21d8de). Mỗi phép đo dưới đây kiểm tra một luồng riêng. Chạy từ gốc repo trên Linux x86-64 sau khi cài các gói trong [requirements.txt](../requirements.txt) và kích hoạt môi trường Python.

| Luồng | Đối chứng | Thay đổi cần đo |
|---|---|---|
| Bộ lập kế hoạch `cutting` cho đơn có ràng buộc | Hai thư viện CPU C++ | Thư viện [Rust](../solver/cutting/native-rs) chung cho hình học, tìm kiếm và quần thể |
| `bench.py` mặc định, 11 đơn 0 mm | `perf.speedup orders cpu` | `cpu-rot` tái sử dụng kết quả xoay khi chỉ thay đổi tịnh tiến |
| Tấm cố định 1 mm trên GPU | `perf.speedup train hybrid` | `hybrid-rust` chuyển phần điều khiển CUDA sang Rust, giữ nguyên kernel |

Web và `python -m solver.cutting` mặc định dùng `nest` khi giải toàn đơn trên CPU ở chế độ tự do 0°/180°, không có giới hạn, khóa, góc đặt trước hoặc tùy chọn ghép dải riêng. Các yêu cầu GPU, một sơ đồ, chỉnh tay, xoay theo bộ, giữ nguyên góc, xoay mọi góc và các yêu cầu có ràng buộc dùng bộ lập kế hoạch `cutting`. Kiểm tra `engine`, `nest_trials`, `nest_markers` và `warnings` trong `--report` để biết lượt chạy đã dùng thuật toán nào.

Hai cấu hình của `nest` dùng chung mã nguồn trong [solver](../solver/README.md). Chạy `./script/setup.sh` để tạo `solver/target/release/nest` cho đơn hàng 0 mm và `solver/target-train/release/nest` cho tấm cố định 1 mm. Lệnh `--print-gap-mm` của từng tệp phải trả về lần lượt `0` và `1`. Khi chọn bản dựng riêng, đặt `IU_NEST_BIN` cho đơn hàng hoặc `IU_TRAIN_BIN` cho tấm cố định bằng đường dẫn tuyệt đối. Trình chạy `perf.speedup` tạo bản dựng riêng theo từng cấu hình.

## Kết quả kiểm tra ngày 27/12/2026

Đo tại mã nguồn `8d335ad`, Ubuntu 24.04.2 trong WSL, AMD Ryzen 7 7735HS, ghim một CPU logic, Rust 1.99.1 và g++ 13.3.0. Build bằng script của repo, bật `CUTTING_AVX2=1` cho Rust. Thử cả 11 file trong `data/orders`, seed 223, năm lần mỗi file. Mỗi hàng dưới đây cộng trung vị thời gian của 11 file. Cột cuối tính theo thời gian Rust chia cho thời gian C++ rồi trừ 1.

| Lời gọi CPU | C++ (ms) | Rust (ms) | Thay đổi thời gian |
|---|---:|---:|---:|
| Dựng sơ đồ, cache trống | 276,64 | 220,96 | −20,13% |
| Dựng sơ đồ, dùng lại cache | 35,21 | 34,60 | −1,75% |
| Quần thể, cache trống | 438,54 | 452,57 | +3,20% |
| Quần thể, dùng lại cache | 75,61 | 60,45 | −20,04% |

Toàn bộ 220 cặp khớp vị trí, độ dài và bộ đếm, cả hai đầu ra trong từng cặp đều qua checker. Các lần đo ngắn trước đó cho thấy thời gian dao động, nhất là khi dùng lại cache. Phần quần thể khởi tạo chậm hơn nên thư viện CPU Rust vẫn là tùy chọn cho `cutting`. Phép đo này chưa bao phủ toàn bộ đơn, U gộp, thời gian đạt cùng U, 100 mẫu train hoặc GPU thật. Không suy rộng các số trên sang chế độ 11 đơn của `nest`.

Các kiểm tra đã thực hiện gồm 21 test crate Rust mặc định, 23 khi bật cả hai feature AVX2, 6 test biến đổi và quỹ đạo của `old`, 3 test host CUDA của solver chính và 4 của `old`. Cả 74 test Python đã chọn đều qua, gồm 9 nhóm đối chiếu với 69 cặp ABI, một đơn tổng hợp chạy một làn `nest` cùng MILP và checker, và test dùng `strip`. Hai binary `nest` và `strip` trong kiểm tra tích hợp là bản debug. Phép đo trong bảng dùng thư viện release. Lỗi lệch 2,0033 mm khi hai chi tiết trùng nhau đã được sửa bằng cách giữ thứ tự xử lý các khóa bằng nhau và thêm trường hợp hồi quy.

## R1–R3 · Hình học và quần thể

`libcutting_rust.so` xuất chung chín hàm `iu_*`, `pop_*` và `repair_*`. Mỗi worker tạo một bảng hình học riêng và hủy mọi quần thể mượn bảng trước khi hủy bảng. Python chọn trọn bộ thư viện khi import. Khởi động tiến trình mới để đổi backend. Bản C++ vẫn là mặc định.

```bash
mkdir -p runs
CUTTING_LIB_DIR="$PWD/runs/cpp" CUTTING_BACKEND=cpp ./script/native/build.sh
CUTTING_LIB_DIR="$PWD/runs/rust" CUTTING_BACKEND=rust CUTTING_AVX2=1 ./script/native/build.sh

CUTTING_LIB_DIR="$PWD/runs/rust" CUTTING_REFERENCE_DIR="$PWD/runs/cpp" \
  python -B test/test_native_rust.py -v

taskset -c 0 python -B bench.py native data/orders --cpp-dir runs/cpp --rust-dir runs/rust \
  --seed 223 --repeat 5 > runs/native-paired.json
```

Nếu CPU 0 nằm ngoài tập CPU được cấp, thay bằng một CPU khả dụng và dùng cùng lựa chọn cho mọi lượt. Khi đo bản Rust portable và bản AVX2 riêng, hãy dùng hai thư mục thư viện khác nhau.

Tắt `CUTTING_AVX2` hoặc đặt bằng 0 khi build để đo Rust thuần. Giá trị 1 bật kiểm tra AVX2 lúc chạy cho hai phép tính. Khi tạo đường biên, CPU xét bốn đỉnh cùng lúc bằng số thực 64 bit. Khi xếp trên lưới, CPU xét tám hàng số nguyên cùng lúc. Máy thiếu AVX2 dùng phần scalar. Các phép nhân và cộng hình học giữ riêng để khớp thứ tự làm tròn.

Mỗi file đóng góp một phối cỡ nhỏ, tối đa hai bộ. Mỗi cặp chạy cùng seed, style 20 với 32 mức, hoặc hai thế hệ quần thể với batch 8 và lưới 96 hàng. Lần đầu dùng cache rỗng. Lần sau giữ cache và xóa quần thể cũ. Hai backend chạy trong tiến trình riêng, đảo thứ tự giữa các lần. Phép đo bỏ qua khởi động, nạp thư viện và thời gian checker độc lập.

JSON lưu SHA-256 đầu vào và thư viện, số phép tính, thời gian, độ dài và lỗi. So tọa độ trong phạm vi 1e-8 mm, giữ ngưỡng 0,01 mm của checker cuối. `totals` cộng các trung vị theo file. Tỷ số thời gian C++ chia thời gian Rust lớn hơn 1 nghĩa là Rust nhanh hơn. Nếu có sai khác, lệnh thoát với mã 1 và bỏ tỷ số cho nhóm liên quan. Phép đo này chỉ bao phủ các lời gọi CPU trên phối cỡ đã chọn.

Để đo thư viện CPU Rust trên đơn thật, đặt cùng giới hạn 12 bộ mỗi sơ đồ cho cả hai lượt nhằm chọn `engine=cutting`. Dùng đường dẫn đầu ra mới.

```bash
CUTTING_LIB_DIR="$PWD/runs/rust" CUTTING_BACKEND=rust \
  python -m solver.cutting data/orders/IN51.json runs/IN51-rust.json --seconds 60 \
    --max-sets 12 --report runs/IN51-rust-report.json
python checker.py data/orders/IN51.json runs/IN51-rust.json --max-sets 12
```

Đối chiếu cùng lệnh với `CUTTING_BACKEND=cpp`, `CUTTING_LIB_DIR="$PWD/runs/cpp"` và file đầu ra khác. Giữ cùng seed, số worker, thời gian, trạng thái `strip` và phương án khởi đầu. Dùng báo cáo để xác nhận bộ đếm tìm kiếm có tăng. Nếu cần GPU quần thể, thêm `IU_CUDA=1` lúc build. Plugin CUDA này vẫn dùng `fragment.cu` và `kernel.cu`.

## R4 · Solver 11 đơn

`cpu-rot` bật AVX, checker ứng viên và `IU_C_ROT_CACHE=1`. Mỗi bộ đánh giá lưu tối đa hai tổ hợp góc xoay và phản chiếu. Cache giữ tọa độ sau phép nhân và cộng tuyến tính, chưa cộng tịnh tiến. Khi gặp góc khác hoặc xoay liên tục, solver vẫn dùng đường biến đổi gốc. Checker cuối chạy lại độc lập. Chế độ `cpu` tắt riêng cache xoay.

```bash
IU_ORDER_TIMINGS=1 python -m perf.speedup orders cpu --output runs/cpu-01
IU_ORDER_TIMINGS=1 python -m perf.speedup orders cpu-rot --output runs/rot-01
python bench.py --audit --output runs/cpu-01
python bench.py --audit --output runs/rot-01
```

Cần 16 lõi vật lý. Hai lượt dùng seed 223, giới hạn 90 giây mỗi đơn và tắt CUDA. Xác nhận `completed` trong `speedup.json`, đủ 11 bản ghi và `valid_count=11` trong `verified.json`. Lệnh audit có thể chấm kết quả dở dang. Đối chiếu U gộp và tổng chiều dài trước khi xét tốc độ. Với thời hạn cố định, cần xem số đề xuất hợp lệ và thời gian đạt cùng chất lượng.

`IU_ORDER_TIMINGS=1` ghi thêm `timings` trong từng `record.json`. Trường `search_wall_s` đo thời gian thực qua 16 luồng. `milp_and_assembly_s` đo giải số lớp và ghép nghiệm. `final_check_s` đo chấm cuối. Số liệu từng làn tách chuẩn bị dữ liệu, chờ tiến trình, chuyển kết quả và chấm ứng viên. Nhiều làn chạy đồng thời nên không cộng thời gian từng làn vào thời gian thực. Độ trễ chờ tiến trình bao gồm khởi tạo và I/O.

Nếu cần đối chứng ở khối lượng cố định, chạy `cargo test --locked --manifest-path solver/Cargo.toml --test worker_equivalence --test avx_equivalence`. Khi có cặp INSTANCE và STATE cùng phiên bản, dùng `nest --replay INSTANCE STATE ITERATIONS saved` hai lần, chỉ đổi `IU_C_ROT_CACHE=0/1`. Đối chiếu trace, trạng thái và số vòng lặp trước khi so `elapsed_ns`.

## R5 · Điều khiển CUDA

`nest` có thể dùng [launcher Rust](../shared/cuda-launch) cho luồng tấm cố định. Bật bằng `IU_CUDA=1 IU_CUDA_LAUNCHER=rust` lúc build trực tiếp. Giữ cờ `IU_CUDA_CACHE` giống nhau giữa hai lượt. Cờ này điều khiển cache của kernel slots. Biên dịch launcher Rust vẫn cần NVCC cho các kernel SM80. Mỗi lần gọi kiểm tra đúng UUID, hạn thời gian, bộ nhớ dự phòng 2 GiB và giới hạn vùng làm việc 160 MiB. Context và bộ nhớ được nhả khi kết thúc lượt giữ GPU.

Chọn đúng GPU và thiết lập UUID cùng tệp khóa theo [hướng dẫn GPU](../perf/README.md) trước khi chạy. Hai lệnh sau dành cho server có GPU.

```bash
python -m perf.speedup train hybrid --sample-seed 941 --count 100 \
  --threads 2 --seconds 290 --seed 223 --output runs/hybrid-01
python -m perf.speedup train hybrid-rust --sample-seed 941 --count 100 \
  --threads 2 --seconds 290 --seed 223 --output runs/rust-launch-01
```

Trình chạy loại tám file dành cho PGO rồi chọn ngẫu nhiên không hoàn lại. So sánh `inputs` gồm tên và SHA-256 của 100 file trong hai `speedup.json`. Kiểm tra `gpu.slot_calls`, `gpu.compression_calls`, `gpu.reported_errors` và số mẫu thực sự gọi GPU. Nếu chỉ chạy đường CPU dự phòng thì lượt đó chưa đo được hiệu năng GPU. Tạo lại profile bằng `fit` nếu dùng các cấu hình PGO sau khi thay mã.

Có thể kiểm tra hai fatbin do cùng toolkit tạo trên GPU đã cấp riêng. Thiết lập `IU_SLOTS_REFERENCE` và `IU_SLOTS_CACHED` trỏ tới hai file đã build với cache lần lượt tắt và bật. Dùng lệnh sau để so sánh từng đầu ra trên các lưới 5, 257 và 2.048 hàng.

```bash
IU_CUDA=1 IU_CUDA_LAUNCHER=rust IU_CUDA_CACHE=1 \
  cargo test --locked --manifest-path solver/Cargo.toml --target-dir solver/target-train \
  --features train-gap-1mm,slots-diff \
  --bin nest slots_diff::compare_fatbins -- --ignored --nocapture --test-threads=1
```

## Điều kiện đổi mặc định

Chỉ đổi mặc định sau khi kết quả hợp lệ, U gộp giữ nguyên hoặc tăng trên các lần chạy ghép cặp, có xác nhận trên mẫu chưa dùng để tối ưu và tốc độ đạt mục tiêu. Mốc đề xuất là tăng 15% cho module và 5% cho toàn bộ luồng ở cùng chất lượng. Kiểm tra riêng 33/33 phương án khi luồng xuất ba phương án mỗi đơn. Có thể quay lại ngay bằng backend `cpp`, chế độ `cpu` và `hybrid`. Dùng thư mục kết quả mới cho mỗi lần chạy.
