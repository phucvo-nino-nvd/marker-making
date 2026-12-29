# Benchmark solver Rust cho đơn hàng và tấm cố định

**Chạy mọi lệnh dưới đây từ gốc repo.** Cả hai chế độ dùng chung mã nguồn trong `solver/`. Kết quả được ghi vào thư mục chỉ định bằng `--output`. Dùng Linux x86-64, Python 3.12, Rust hỗ trợ edition 2024, trình biên dịch C++17 và `taskset`.

Mốc đối chiếu cho 11 đơn là [`old@f410bd8`](https://github.com/phucvo-nino-nvd/marker-making/tree/f410bd849e0d6d27b724a7fa2826785ad994336e). Tập train giữ khe của [`08cb3c7`](https://github.com/phucvo-nino-nvd/marker-making/tree/08cb3c713e7f51e33fb2ea04f993a7329181cb2d).

| Lệnh | Khe | Cách biên dịch | Thư mục build và profile |
|---|---:|---|---|
| `orders` | 0 mm | Mặc định, biên tìm kiếm 0,03 mm | `orders-gap0/` |
| `train` | 1 mm | Cargo feature `train-gap-1mm` | `train-gap1/` |

`build` và `fit` trên CPU mặc định chọn 11 đơn. Thêm `--train` cho tấm cố định. Mỗi lần chạy, trình điều phối hỏi binary bằng `--print-gap-mm` trước khi tính giờ và từ chối nếu khe không khớp. Không dùng lại binary hoặc profile từ bản trước khi tách hai cấu hình.

```bash
./script/setup.sh
./script/run.sh bench --verify-archive
```

Lệnh cuối chỉ kiểm tra hai bộ nghiệm đã lưu ở khe 0 mm và 1 mm. Git cần giữ LF cho `data/orders/*.json` vì mã băm tính trên từng byte. Mỗi lệnh giải bên dưới cần đường dẫn đầu ra mới. Build diễn ra trước khi tính giờ. Mặc định Cargo dùng thư mục con của `solver/target/perf`. Có thể đặt `IU_PERF_DIR` thành một thư mục riêng trên ổ Linux. Tránh dùng chung thư mục build giữa các worktree.

## 11 đơn theo cỡ

Khi chạy trực tiếp `bench.py`, 11 đơn dùng `solver/target/release/nest` hoặc đường dẫn tuyệt đối trong `IU_NEST_BIN`. Lệnh `./script/run.sh bench train` và `./script/run.sh sheet` dùng `solver/target-train/release/nest` hoặc `IU_TRAIN_BIN`. Trình chạy `perf.speedup` tự chọn bản dựng riêng cho từng cấu hình.

Xem [hướng dẫn đối chiếu Rust](../docs/rustification.md) để so sánh `cpu` với `cpu-rot` trên 11 đơn.

`bench.py` giữ 16 lõi vật lý, một luồng cho mỗi tiến trình Rust, seed 223, góc 0°/180° và 90 giây cho từng đơn. Chạy tuần tự trong cùng điều kiện, đổi thứ tự các cấu hình ở lần lặp tiếp theo.

```bash
./script/run.sh perf orders baseline --output perf/runs/base-01
./script/run.sh perf orders avx      --output perf/runs/avx-01
./script/run.sh perf orders cpu      --output perf/runs/cpu-01
./script/run.sh bench --audit --output perf/runs/cpu-01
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
./script/run.sh perf fit pgo
./script/run.sh perf orders pgo --output perf/runs/pgo-01
```

`fit` build hai lần. Nếu dùng LLVM cài riêng, đặt `LLVM_PROFDATA` trỏ tới `llvm-profdata` khớp phiên bản LLVM của `rustc -vV`. Mỗi profile dùng seed 941, tối đa 2 giây mỗi mẫu, một luồng CPU. Không dùng nghiệm lưu sẵn hoặc 11 đơn BTC để tạo profile.

- `fit pgo` dùng 8 đơn tổng hợp một cỡ, khe 0 mm, `--blocks 1 --rot-step 180`, xác nhận bằng `checker.py`.
- `fit pgo --train` dùng 8 tệp từ `data/train`, chọn cố định theo SHA-256 của tên tệp, khe 1 mm, xác nhận bằng hàm nội bộ trong `solver/sheet.py`. Một nửa số tệp dùng `--blocks 1 --rot-step 180`.

Các lệnh `build`, `orders` và `train` kiểm tra lại profile, mã nguồn, phiên bản rustc và đầu vào. Nếu thay đổi, chạy `fit` lại. Giữ nguyên cùng file `merged.profdata` trong một vòng so sánh. `training.json` ghi các mã băm. Việc thu profile có giới hạn thời gian nên hai lần tạo có thể cho kết quả khác nhau.

## Tấm vải cố định

Mọi lệnh `train` của trình chạy này loại cùng 8 tệp dùng cho PGO, còn 992 tệp trong bộ hiện tại. Cách chọn mẫu sau đó giữ theo `bench.py`. Đây là tách theo tệp, vẫn có thể có họ rập tương tự ở cả hai phần. Không gộp U của tấm cố định với U của đơn hàng theo cỡ.

```bash
./script/run.sh perf train baseline --count 100 --threads 2 --seconds 290 --output perf/runs/train-base
./script/run.sh perf train avx      --count 100 --threads 2 --seconds 290 --output perf/runs/train-avx
```

Để so sánh cấu hình tối ưu theo profile với cấu hình cơ sở, dùng cùng tham số chọn mẫu và cùng giới hạn thời gian. Mỗi lượt ghi cấu hình, mã băm của bộ giải và danh sách mẫu vào `speedup.json`.

```bash
./script/run.sh perf fit pgo --train
./script/run.sh perf train pgo --count 100 --threads 2 --seconds 290 --output perf/runs/train-pgo
```

## Phạm vi chuyển mã

| Nguồn | Cách áp dụng vào `nest` |
|---|---|
| [3C](https://github.com/phucvo-nino-nvd/marker-making/commit/d1fe6d6) | Thử dịch chuyển rất nhỏ để chứng minh tách được hai chi tiết, sau các phép kiểm tra bao chứa. Nếu chưa kết luận được thì gọi checker gốc. Cache tối đa 160 mục, 1 MiB mỗi khóa, tổng khóa 32 MiB. |
| [PR #2](https://github.com/phucvo-nino-nvd/marker-making/pull/2) | Chuyển phép biến đổi đỉnh và tính hộp bao của Sparrow. Giữ thứ tự toán học, phần đuôi scalar và xử lý dấu của 0. SCAN, PROJ và PACK của 4C phụ thuộc cấu trúc C++ `Profile` và `Tables` nằm ngoài `nest`. |
| [PR #3](https://github.com/phucvo-nino-nvd/marker-making/pull/3) | Loại Escape, Region, Layout khỏi phép đo tốc độ vì chúng đổi đường tìm kiếm. |
| [PR #4](https://github.com/phucvo-nino-nvd/marker-making/pull/4) | Áp dụng quy trình PGO hai giai đoạn vào Rust/LLVM. Bộ đếm GCC và thư viện C++ đời sau không tương thích với `nest`. |
| [PR #5](https://github.com/phucvo-nino-nvd/marker-making/pull/5) | Dùng làm căn cứ để đánh giá. Không ghép nghiệm từ nhiều lượt chạy. |

## Kiểm tra nhanh

```bash
./script/run.sh test-rust
./script/run.sh perf build cpu
./script/run.sh perf build cpu --train
export IU_ORDER_NEST_BIN="${IU_PERF_DIR:-$PWD/solver/target/perf}/orders-gap0/cpu/release/nest"
export IU_TRAIN_BIN="${IU_PERF_DIR:-$PWD/solver/target/perf}/train-gap1/cpu/release/nest"
./script/run.sh test -v test.test_fast_checker test.test_speedup test.test_order_pipeline
./script/run.sh test test/test_checker.py
./script/run.sh test test/test_v27.py
unset IU_TRAIN_BIN IU_ORDER_NEST_BIN
```

Kiểm thử worker dùng rập tổng hợp và tiến trình riêng cho từng cờ. Kiểm tra thứ tự di chuyển qua replay, tọa độ, loss, số lượt đánh giá và trạng thái RNG từng vòng. Bài kiểm tra pipeline chạy một tiến trình `nest` cho mỗi chế độ, qua MILP rồi checker độc lập trên đơn tổng hợp.

## Kiểm tra lịch sử tại `e1e4976`, trước khi đồng bộ khe 0 mm

Các số sau thuộc bản dùng khe 1 mm trên Ubuntu 24.04 qua WSL, Rust 1.99.1, Python 3.12. Bản đồng bộ `f410bd8` mới được rà logic, chưa build, chạy test hoặc benchmark lại.

| Phép kiểm | Kết quả |
|---|---|
| Cargo release CPU | 64/64, gồm ba test AVX và một test quỹ đạo worker |
| Python | 13/13 test qua, hai script gốc `test_checker.py` và `test_v27.py` cũng qua |
| 11 nghiệm lưu sẵn | Tất cả khớp với checker gốc khi cache trống và khi dùng lại, U gộp lưu trữ 86,162576% |
| Thử lệnh `train` trên một tệp, hạn 3 giây | `baseline` và `pgo` cho nghiệm hợp lệ |

Đây là kiểm tra tính đúng và đường chạy. Nhóm cần benchmark lại để đo tốc độ, U và khả năng tổng quát hóa.
