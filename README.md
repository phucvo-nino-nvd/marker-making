# Resonance · 7a55fff

Nhánh `old` lưu mã solver của phiên bản `7a55fff714988fb0afad5b9d04779296296b664e`. Mã Git của thư mục `solver/` là `aa574d48e8e2ca7fa6d5f1586e5d0c8d797326cb`. Hai lượt dùng cùng mã nguồn Rust, seed 223 và khe 1 mm.

| Tập | Cấu hình đã đo | Hợp lệ | Hiệu suất |
|---|---|---|---|
| [1.000 mẫu train](docs/results/summary.json) | 2 luồng CPU mỗi mẫu, dùng chung A100, 290 giây/mẫu | 1.000/1.000 | **85,6973%** |
| [11 đơn test](docs/orders/verified.csv) | 16 lõi vật lý, CPU, tối đa 90 giây/đơn | 11/11 | **86,1626%** |

Trên tập train, solver tối đa hóa số bộ hoàn chỉnh trên tấm 6.000 × 1.500 mm. Báo cáo lấy trung bình hiệu suất của 1.000 tấm, tổng cộng 19.884 bộ. [Bảng kết quả](docs/results/results.csv) lưu số bộ, diện tích thừa và thời gian của từng mẫu.

Trên tập test, `bench11.py` chuyển đơn hàng thành nhiều bài toán xếp rập cho từng cỡ và phối cỡ. Mỗi lõi chạy một tiến trình `nest` với góc xoay 0° hoặc 180°. Sau khi kiểm tra các sơ đồ, chương trình chọn số lớp nguyên sao cho đủ chính xác từng cỡ và tổng chiều dài vải nhỏ nhất trong các phương án tìm được. [Bộ kiểm tra](final_checker.py) kiểm tra lại toàn bộ đơn. Điểm chung bằng tổng diện tích rập chia tổng diện tích vải sử dụng. Cả 11 đơn gồm 9.120 bộ, dùng 7.078,38 m vải.

Hai tập có mục tiêu và cách tính điểm khác nhau. Thời gian thực và kết quả khi chạy lại có thể thay đổi theo tải máy.

## Kiểm tra 11 đơn đã lưu

Dùng Python 3.12 trên Linux. Mỗi tệp trong [docs/orders](docs/orders) lưu mã băm đầu vào, thời gian và toàn bộ tọa độ. Lệnh này chỉ kiểm tra dữ liệu đã lưu.

```bash
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements-orders.txt
.venv/bin/python bench11.py --verify-archive
(cd docs/results && sha256sum --check SHA256SUMS)
```

## Chạy lại 11 đơn trên CPU

Cần Rust hỗ trợ edition 2024, trình biên dịch C++17, taskset và 16 lõi vật lý. Chương trình lần lượt giải 11 đơn. Mỗi đơn có 90 giây tính cả thời gian chọn số lớp và kiểm tra. Dùng thư mục đầu ra mới cho mỗi lượt.

```bash
unset IU_CUDA
cargo build --locked --release --manifest-path solver/Cargo.toml --target-dir solver/target
.venv/bin/python -Bu bench11.py --output runs/orders-90s
.venv/bin/python -B bench11.py --audit --output runs/orders-90s
```

## Cấu hình lượt train đã lưu

Lượt gốc dùng CUDA 12.8 trên A100. [Báo cáo](docs/results/report.html) và [CSV gốc](docs/results/original.csv) được lưu cùng mã nguồn. `bench.py` mặc định giới hạn 120 giây. Lệnh dưới đây đặt giới hạn ngoài 300 giây cho riêng tiến trình benchmark và cấp 290 giây cho solver. Chạy sau khi chọn GPU và cấp phát CPU phù hợp.

```bash
export CUDA_HOME=/usr/local/cuda-12.8 IU_CUDA=1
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
