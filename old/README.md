# Resonance · Benchmark riêng cho solver `old`

[**Hướng dẫn benchmark từng cấu hình**](perf/README.md) · [Bản gốc cho 11 đơn](https://github.com/phucvo-nino-nvd/marker-making/tree/f410bd849e0d6d27b724a7fa2826785ad994336e)

Chạy các lệnh dưới đây từ gốc repo. Có thể dùng `./script/setup.sh` để cài gói từ [requirements.txt](../requirements.txt) và build bản 0 mm. [bench.py](../bench.py) chạy 11 đơn mặc định, [checker.py](../checker.py) chấm phương án cuối.

Trên Linux, sau khi cài các gói bên dưới, lệnh đầu kiểm tra hai bộ nghiệm lưu sẵn. Hai lệnh tiếp theo tự biên dịch rồi giải lại **11 đơn với khe 0 mm** trên 16 lõi vật lý, tối đa 90 giây mỗi đơn, mỗi lần dùng một thư mục mới. Lệnh `train` tự build riêng với khe **1 mm**.

```bash
.venv/bin/python -B bench.py --verify-archive
.venv/bin/python -m old.perf.speedup orders baseline --output runs/base-01
.venv/bin/python -m old.perf.speedup orders cpu --output runs/cpu-01
```

`cpu` bật AVX khi phần cứng hỗ trợ và tăng tốc kiểm tra sơ đồ ứng viên. Checker gốc xác nhận phương án cuối. Hướng dẫn riêng có các lệnh cho PGO, CUDA và tập train. Các cờ tăng tốc mặc định tắt khi dùng lệnh cũ.

## Số liệu lưu trên nhánh gốc

Nhánh `old` dùng solver nền `7a55fff` với khoảng cách yêu cầu giữa hai chi tiết là **0 mm**. Trong lúc tìm kiếm, solver giữ biên số học 0,03 mm để hạn chế lỗi làm tròn. Các chi tiết phải nằm trong khổ vải và không được chồng lên nhau.

| Tập | Khe yêu cầu | Cấu hình đã đo | Hợp lệ | Hiệu suất |
|---|---:|---|---|---:|
| [11 đơn test](docs/orders-gap0/verified.csv) | 0 mm | CPU, 16 lõi vật lý, tối đa 90 giây/đơn | 11/11 | **86,6665%** |
| [11 đơn test](docs/orders/verified.csv) | 1 mm | CPU, 16 lõi vật lý, tối đa 90 giây/đơn | 11/11 | 86,1626% |
| [1.000 mẫu train](docs/results/summary.json) | 1 mm | 2 luồng CPU mỗi mẫu, dùng chung A100, 290 giây/mẫu | 1.000/1.000 | 85,6973% |

Cả hai lượt test dùng seed 223 và cùng 11 đơn. Khi bỏ khe 1 mm, hiệu suất gộp tăng **0,5039 điểm phần trăm**. Tổng chiều dài vải giảm từ 7.078,38 m xuống 7.037,41 m, tiết kiệm **40,97 m**. Hiệu suất tăng ở 10 đơn và giảm nhẹ ở `IN51`. Xem [so sánh từng đơn](docs/orders-gap0/comparison.csv) và [tổng hợp](docs/orders-gap0/comparison.json).

Trên tập train, solver tối đa hóa số bộ hoàn chỉnh trên tấm 6.000 × 1.500 mm. Báo cáo lấy trung bình hiệu suất của 1.000 tấm, tổng cộng 19.884 bộ. [Bảng kết quả](docs/results/results.csv) lưu số bộ, diện tích thừa và thời gian của từng mẫu.

Trên tập test, `bench.py` chuyển đơn hàng thành nhiều bài toán xếp rập cho từng cỡ và phối cỡ. Mỗi lõi chạy một tiến trình `nest` với góc xoay 0° hoặc 180°. Sau khi kiểm tra các sơ đồ, chương trình chọn số lớp nguyên sao cho đủ chính xác từng cỡ và tổng chiều dài vải nhỏ nhất trong các phương án tìm được. [Bộ kiểm tra](../checker.py) kiểm tra lại toàn bộ đơn. Điểm chung bằng tổng diện tích rập chia tổng diện tích vải sử dụng. Cả 11 đơn gồm 9.120 bộ.

Hai tập có mục tiêu và cách tính điểm khác nhau. Thời gian thực và kết quả khi chạy lại có thể thay đổi theo tải máy.

## Kiểm tra 11 đơn đã lưu

Dùng Python 3.12 trên Linux. Các tệp nén của [lượt 0 mm](docs/orders-gap0) và [lượt 1 mm](docs/orders) lưu mã băm đầu vào, thời gian và toàn bộ tọa độ. Lệnh `--verify-archive` dùng bộ kiểm tra vòng chung kết để tính lại điểm cả hai lượt mà không chạy solver.

```bash
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python bench.py --verify-archive
(cd old/docs/results && sha256sum --check SHA256SUMS)
```

## Chạy lại 11 đơn trên CPU

Cần Rust hỗ trợ edition 2024, trình biên dịch C++17, taskset và 16 lõi vật lý. Chương trình lần lượt giải 11 đơn. Mỗi đơn có 90 giây tính cả thời gian chọn số lớp và kiểm tra. Dùng thư mục đầu ra mới cho mỗi lượt.

```bash
unset IU_CUDA
cargo build --locked --release --manifest-path old/solver/Cargo.toml --target-dir old/solver/target
.venv/bin/python -Bu bench.py --output runs/orders-gap0-90s
.venv/bin/python -B bench.py --audit --output runs/orders-gap0-90s
```

## Cấu hình lượt train đã lưu

Tập train vẫn yêu cầu khe 1 mm, được kiểm tra nội bộ trong `solver/_sheet.py`. Các lệnh trong mục này dùng phiên bản lịch sử cùng các tệp riêng của phiên bản đó. Để tái hiện lượt gốc, dùng [commit 08cb3c7](https://github.com/phucvo-nino-nvd/marker-making/tree/08cb3c713e7f51e33fb2ea04f993a7329181cb2d) trong thư mục riêng. Lượt gốc dùng CUDA 12.8 trên A100. [Báo cáo](docs/results/report.html) và [CSV gốc](docs/results/original.csv) được lưu cùng mã nguồn. `bench.py` mặc định giới hạn 120 giây. Lệnh dưới đây đặt giới hạn ngoài 300 giây cho riêng tiến trình benchmark và cấp 290 giây cho solver. Chạy sau khi chọn GPU và cấp phát CPU phù hợp.

```bash
repo="$(git rev-parse --show-toplevel)"
git -C "$repo" worktree add --detach ../resonance-1mm 08cb3c713e7f51e33fb2ea04f993a7329181cb2d
cd "$repo/../resonance-1mm"
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
export CUDA_HOME=/usr/local/cuda-12.8 IU_CUDA=1
export IU_CUDA_UUID="$(nvidia-smi -i "${GPU_INDEX:-0}" --query-gpu=uuid --format=csv,noheader)"
export CUDA_VISIBLE_DEVICES="$IU_CUDA_UUID"
export IU_CUDA_GATES="$PWD/runs/gpu-gates"
mkdir -p "$IU_CUDA_GATES"
touch "$IU_CUDA_GATES/0"
.venv/bin/python -u - 1000 2 --time-limit 290 --seed 223 <<'PY'
import bench
bench.TIME_LIMIT = 300
bench.main()
PY
```

Xem [giấy phép dự án](LICENSE) và [nguồn gốc solver cùng các thư viện đi kèm](solver/README.md).
