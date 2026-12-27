# Benchmark solver Rust cho đơn hàng và tấm cố định

**Chạy mọi lệnh dưới đây từ gốc repo.** Cả hai chế độ dùng chung mã nguồn trong `solver/`. Kết quả được ghi vào thư mục chỉ định bằng `--output`. Dùng Linux x86-64, Python 3.12, Rust hỗ trợ edition 2024, trình biên dịch C++17 và `taskset`.

Mốc đối chiếu cho 11 đơn là [`old@f410bd8`](https://github.com/phucvo-nino-nvd/marker-making/tree/f410bd849e0d6d27b724a7fa2826785ad994336e). Tập train giữ khe của [`08cb3c7`](https://github.com/phucvo-nino-nvd/marker-making/tree/08cb3c713e7f51e33fb2ea04f993a7329181cb2d).

| Lệnh | Khe | Cách biên dịch | Thư mục build và profile |
|---|---:|---|---|
| `orders` | 0 mm | Mặc định, biên tìm kiếm 0,03 mm | `orders-gap0/` |
| `train` | 1 mm | Cargo feature `train-gap-1mm` | `train-gap1/` |

`build` và `fit` trên CPU mặc định chọn 11 đơn. Thêm `--train` cho tấm cố định. Các chế độ CUDA luôn thuộc luồng train. Mỗi lần chạy, trình điều phối hỏi binary bằng `--print-gap-mm` trước khi tính giờ và từ chối nếu khe không khớp. Không dùng lại binary hoặc profile từ bản trước khi tách hai cấu hình.

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -B bench.py --verify-archive
```

Lệnh cuối chỉ kiểm tra hai bộ nghiệm đã lưu ở khe 0 mm và 1 mm. Git cần giữ LF cho `data/orders/*.json` vì mã băm tính trên từng byte. Mỗi lệnh giải bên dưới cần đường dẫn đầu ra mới. Build diễn ra trước khi tính giờ. Mặc định Cargo dùng thư mục con của `solver/target/perf`. Có thể đặt `IU_PERF_DIR` thành một thư mục riêng trên ổ Linux. Tránh dùng chung thư mục build giữa các worktree.

## 11 đơn theo cỡ

Khi chạy trực tiếp `bench.py`, 11 đơn dùng `solver/target/release/nest` hoặc đường dẫn tuyệt đối trong `IU_NEST_BIN`. Lệnh `bench.py train` và `solve.py` dùng `solver/target-train/release/nest` hoặc `IU_TRAIN_BIN`. Trình chạy `perf.speedup` tự chọn bản dựng riêng cho từng cấu hình.

Xem [hướng dẫn đối chiếu Rust](../docs/rustification.md) để so sánh `cpu` với `cpu-rot` trên 11 đơn, hoặc `hybrid` với `hybrid-rust` trên 100 mẫu train cố định.

`bench.py` giữ 16 lõi vật lý, một luồng cho mỗi tiến trình Rust, seed 223, góc 0°/180° và 90 giây cho từng đơn. CUDA luôn tắt ở luồng này. Chạy tuần tự trong cùng điều kiện, đổi thứ tự các cấu hình ở lần lặp tiếp theo.

```bash
python -m perf.speedup orders baseline --output runs/base-01
python -m perf.speedup orders avx      --output runs/avx-01
python -m perf.speedup orders cpu      --output runs/cpu-01
python -B bench.py --audit --output runs/cpu-01
```

| Cấu hình | Thay đổi so với dòng trước |
|---|---|
| `baseline` | Tắt các tối ưu mới trong cùng bản dựng CPU. Muốn đối chứng cả chi phí của nhánh rẽ mới, build thêm commit gốc trong worktree riêng. |
| `avx` | Bật `IU_C_RUST=1` cho Sparrow. Máy thiếu AVX dùng công thức cũ. |
| `cpu` | Bật thêm `IU_FAST_CHECK=1` cho sơ đồ ứng viên. Xác minh nghiệm cuối bằng checker gốc, cache tắt. |
| `pgo` | Như `cpu`, thêm tối ưu khi biên dịch dựa trên profile Rust. |
| `cpu-rot` | Như `cpu`, lưu tối đa hai tổ hợp góc xoay và phản chiếu đầu tiên cho mỗi bộ đánh giá khi góc xoay rời rạc. |

Xem `verified.json`, `verified.csv` và `speedup.json` trong mỗi thư mục. Xét số đơn hợp lệ trước, sau đó đối chiếu U gộp, mét vải, số ứng viên và thời gian từng đơn. Số ứng viên là số phối cỡ còn lại sau lọc. Một lượt tìm kiếm có giới hạn giây có thể dừng ở bước khác dù hai bản tương đương với cùng số bước.

## PGO

Nếu đã tạo profile trước lần gộp solver, hãy chạy lại `fit` cho từng cấu hình cần dùng. Mã nguồn tạo profile đã thay đổi nên bộ đếm cũ sẽ bị từ chối.

```bash
rustup component add llvm-tools-preview
python -m perf.speedup fit pgo
python -m perf.speedup orders pgo --output runs/pgo-01
```

`fit` build hai lần. Nếu dùng LLVM cài riêng, đặt `LLVM_PROFDATA` trỏ tới `llvm-profdata` khớp phiên bản LLVM của `rustc -vV`. Mỗi profile dùng seed 941, tối đa 2 giây mỗi mẫu, một luồng CPU, kể cả khi biên dịch kèm CUDA. Không dùng nghiệm lưu sẵn hoặc 11 đơn BTC để tạo profile.

- `fit pgo` dùng 8 đơn tổng hợp một cỡ, khe 0 mm, `--blocks 1 --rot-step 180`, xác nhận bằng `checker.py`.
- `fit pgo --train` và `fit all` dùng 8 tệp từ `data/train`, chọn cố định theo SHA-256 của tên tệp, khe 1 mm, xác nhận bằng hàm nội bộ trong `solver/_sheet.py`. Một nửa số tệp dùng `--blocks 1 --rot-step 180`.

Các lệnh `build`, `orders` và `train` kiểm tra lại profile, mã nguồn, phiên bản rustc và đầu vào. Nếu thay đổi, chạy `fit` lại. Giữ nguyên cùng file `merged.profdata` trong một vòng so sánh. `training.json` ghi các mã băm. Việc thu profile có giới hạn thời gian nên hai lần tạo có thể cho kết quả khác nhau.

## Tấm vải cố định và GPU

Mọi lệnh `train` của trình chạy này loại cùng 8 tệp dùng cho PGO, còn 992 tệp trong bộ hiện tại. Cách chọn mẫu sau đó giữ theo `bench.py`. Đây là tách theo tệp, vẫn có thể có họ rập tương tự ở cả hai phần. Không gộp U của tấm cố định với U của đơn hàng theo cỡ.

```bash
python -m perf.speedup train baseline --count 100 --threads 2 --seconds 290 --output runs/train-base
python -m perf.speedup train avx      --count 100 --threads 2 --seconds 290 --output runs/train-avx
```

GPU cần CUDA toolkit và thiết bị tương thích fatbin SM80. Chọn đúng thiết bị đã được cấp bằng `GPU_INDEX`. Dùng chung một file khóa cho mọi worker chia sẻ GPU. Giữ nguyên số CPU khả dụng, số luồng, thời gian và seed cho từng cặp.

```bash
export CUDA_HOME=/usr/local/cuda
export GPU_INDEX=0
export IU_CUDA_UUID="$(nvidia-smi -i "$GPU_INDEX" --query-gpu=uuid --format=csv,noheader)"
export CUDA_VISIBLE_DEVICES="$IU_CUDA_UUID"
export IU_CUDA_GATES="$PWD/runs/gpu-gates"
mkdir -p "$IU_CUDA_GATES"
touch "$IU_CUDA_GATES/0"

python -m perf.speedup train gpu-base --count 100 --threads 2 --seconds 290 --output runs/gpu-base
python -m perf.speedup train gpu-avx  --count 100 --threads 2 --seconds 290 --output runs/gpu-avx
python -m perf.speedup train hybrid   --count 100 --threads 2 --seconds 290 --output runs/hybrid
python -m perf.speedup fit all
python -m perf.speedup train all      --count 100 --threads 2 --seconds 290 --output runs/all
```

| Cặp so sánh | Thành phần cần đo |
|---|---|
| `baseline` → `gpu-base` | CUDA gốc |
| `gpu-base` → `gpu-avx` | Rust AVX khi cho phép CUDA |
| `gpu-avx` → `hybrid` | Cache của kernel slots |
| `hybrid` → `all` | Rust PGO khi có CUDA |

`speedup.json` lưu cấu hình, mã băm binary, profile và thống kê lấy từ log. `gpu.cases_with_success` đếm tệp có ít nhất một lời gọi GPU thành công. `gpu.slot_calls` phải dương ở cả hai bên khi so cache. Gate bận có thể khiến solver chạy CPU mà không báo lỗi. `reported_errors` chỉ đếm lỗi hiện trong log. Nếu cần đánh giá cả 1.000 mẫu theo cách cũ, xem [README gốc](../README.md) và tách riêng 8 mẫu thu profile trước khi kết luận về PGO.

## Phạm vi chuyển mã

| Nguồn | Cách áp dụng vào `nest` |
|---|---|
| [PR #1](https://github.com/phucvo-nino-nvd/marker-making/pull/1) | `IU_CUDA=1 IU_CUDA_CACHE=1` khi build. Lưu số khoảng trống và biên cuối mỗi hàng trong bộ nhớ dùng chung. Giữ đường CUDA gốc khi tắt. Bổ sung khai báo driver cho CUDA 13. |
| [3C](https://github.com/phucvo-nino-nvd/marker-making/commit/d1fe6d6) | Thử dịch chuyển rất nhỏ để chứng minh tách được hai chi tiết, sau các phép kiểm tra bao chứa. Nếu chưa kết luận được thì gọi checker gốc. Cache tối đa 160 mục, 1 MiB mỗi khóa, tổng khóa 32 MiB. |
| [PR #2](https://github.com/phucvo-nino-nvd/marker-making/pull/2) | Chuyển phép biến đổi đỉnh và tính hộp bao của Sparrow. Giữ thứ tự toán học, phần đuôi scalar và xử lý dấu của 0. SCAN, PROJ, PACK và CUDA của 4C phụ thuộc cấu trúc C++ `Profile` và `Tables` nằm ngoài `nest`. |
| [PR #3](https://github.com/phucvo-nino-nvd/marker-making/pull/3) | Loại Escape, Region, Layout khỏi phép đo tốc độ vì chúng đổi đường tìm kiếm. |
| [PR #4](https://github.com/phucvo-nino-nvd/marker-making/pull/4) | Áp dụng quy trình PGO hai giai đoạn vào Rust/LLVM. Bộ đếm GCC và thư viện C++ đời sau không tương thích với `nest`. |
| [PR #5](https://github.com/phucvo-nino-nvd/marker-making/pull/5) | Dùng làm căn cứ để đánh giá. Không ghép nghiệm từ nhiều lượt chạy. |

## Kiểm tra nhanh

```bash
cargo test --locked --release --manifest-path solver/Cargo.toml
python -m perf.speedup build cpu
python -m perf.speedup build cpu --train
export IU_ORDER_NEST_BIN="${IU_PERF_DIR:-$PWD/solver/target/perf}/orders-gap0/cpu/release/nest"
export IU_TRAIN_BIN="${IU_PERF_DIR:-$PWD/solver/target/perf}/train-gap1/cpu/release/nest"
PYTHONPATH=.:test python -B -m unittest -v test_fast_checker test_speedup test_order_pipeline
PYTHONPATH=. python -B test/test_checker.py
PYTHONPATH=. python -B test/test_v27.py
unset IU_TRAIN_BIN IU_ORDER_NEST_BIN
```

Kiểm thử worker dùng rập tổng hợp và tiến trình riêng cho từng cờ. Kiểm tra thứ tự di chuyển qua replay, tọa độ, loss, số lượt đánh giá và trạng thái RNG từng vòng. Bài kiểm tra pipeline chạy một tiến trình `nest` cho mỗi chế độ, qua MILP rồi checker độc lập trên đơn tổng hợp. Để kiểm tra CUDA trên một GPU đang trống, đặt UUID và gate như trên rồi chạy thêm hai lệnh sau.

```bash
IU_CUDA=1 IU_CUDA_CACHE=1 cargo test --locked --release --manifest-path solver/Cargo.toml
IU_CUDA=1 IU_CUDA_CACHE=1 cargo test --locked --release --manifest-path solver/Cargo.toml -- --ignored --test-threads=1
```

[Kiểm tra trực tiếp hai kernel](cuda/slots_diff.cpp) so sánh từng byte ở 5, 257 và 2.048 hàng. Kết quả đúng trên một thiết bị chưa xác nhận mức tăng tốc hoặc khả năng tổng quát hóa trên họ rập mới.

## Kiểm tra lịch sử tại `e1e4976`, trước khi đồng bộ khe 0 mm

Các số sau thuộc bản dùng khe 1 mm trên Ubuntu 24.04 qua WSL, Rust 1.99.1, Python 3.12, CUDA 13.0 và RTX 4050 Laptop. Bản đồng bộ `f410bd8` mới được rà logic, chưa build, chạy test hoặc benchmark lại. Chưa đo hiệu năng trên A100.

| Phép kiểm | Kết quả |
|---|---|
| Cargo release CPU | 64/64, gồm ba test AVX và một test quỹ đạo worker |
| Cargo release CUDA có cache | 70 test thường và 8 test trên GPU đều qua |
| Hai kernel slots | 696/696 bản ghi khớp từng byte |
| Python | 13/13 test qua, hai script gốc `test_checker.py` và `test_v27.py` cũng qua |
| 11 nghiệm lưu sẵn | Tất cả khớp với checker gốc khi cache trống và khi dùng lại, U gộp lưu trữ 86,162576% |
| Thử lệnh `train` trên một tệp, hạn 3 giây | `baseline`, `pgo`, `all` cho nghiệm hợp lệ. Lượt `all` không ghi nhận lời gọi CUDA thành công. |

Đây là kiểm tra tính đúng và đường chạy. Nhóm cần benchmark lại để đo tốc độ, U và khả năng tổng quát hóa.
