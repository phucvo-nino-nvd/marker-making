# 4E · Đo tốc độ và hiệu suất vải

[Quyết định và kết quả](RESULTS.md) · [CPU và PGO](cpu/README.md) · [C, C++ và Rust](lang/README.md) · [Hình học](energy/README.md) · [Hai A100](gpu/README.md) · [Gom kernel](launch/README.md) · [Tìm kiếm](search/README.md) · [Ghép sơ đồ](master/README.md)

Nhánh nghiên cứu dựa trên [4D tại f1def0a](https://github.com/phucvo-nino-nvd/marker-making/pull/3). Solver dùng cấu hình cũ khi không truyền cờ thí nghiệm. Hai cách đo trả lời hai câu hỏi khác nhau.

- Replay cố định cùng sơ đồ, hạt ngẫu nhiên và số vòng để đo chi phí thực hiện một phép tìm kiếm. Phải kiểm tra lại kết quả trước khi so thời gian.
- Chạy đủ đơn với giới hạn thời gian cố định để đo số phương án hợp lệ, hiệu suất vải gộp U, mét vải và thời gian đạt U mục tiêu. Tối ưu vòng lặp có thể đổi thứ tự nhận kết quả hay số lần tìm kiếm nên chưa chắc làm U tăng.

## Dựng và chạy

Dùng một checkout LF trên Linux, GCC, Python 3.12 và Rust hỗ trợ edition 2024. Chạy lệnh từ gốc repo, trên máy chủ riêng. Dùng thư mục đầu ra mới. Các số CPU trong ví dụ giả định CPU 0 và 1 thuộc hai lõi riêng.

```bash
set -euo pipefail
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1 NUMEXPR_NUM_THREADS=1
export RAYON_NUM_THREADS=2 PYTHONDONTWRITEBYTECODE=1 CUDA_VISIBLE_DEVICES=""
unset CARGO_TARGET_DIR CUTTING_LIB_DIR IU_CUDA IU_CUDA_UUID IU_D_ESCAPE IU_E_ESCAPE IU_E_ADAPT IU_E_ARCHIVE
cargo build --manifest-path solver/Cargo.toml --release --locked --bin strip
mkdir -p original
git show 7619e3c:solver/cutting/checker.py > original/checker.py
echo '4936098440b0db58e2709e4e35c765210c68bd7df220e9548dd711a485b93a36  original/checker.py' | sha256sum -c -
python -m phase4e.build --modes stock cpu next
```

Tạo lại bộ sơ đồ huấn luyện nếu chưa có `45.json` từ đợt 4D. Đợt 4E đã đo dùng bản lưu của 4D. Khi chạy lại với giới hạn thời gian, các sơ đồ, mã băm và tỷ lệ tăng tốc có thể khác. Thư mục `fixtures` chỉ cần cho lúc dựng và replay. Chương trình thi không đọc phương án lưu sẵn.

```bash
# Cần 22 lõi phân biệt để chạy đồng thời 11 đơn.
python -m phase4e.campaign runs/fixtures --arms finish --seconds 45 --seed 223
fixtures=runs/fixtures/finish/223/finish
python -m phase4e.pgo "$fixtures"
python -m phase4e.pgo "$fixtures" --check --output runs/pgo-check.json
taskset -c 0,1 python -m phase4e.run data/orders/228.json answer.json \
  --report choices.json --arm escape+pgo --seed 223 --seconds 120
```

Nếu chỉ cần dựng PGO, có thể thêm `--orders 228 IN51 Z80252` trên máy có sáu lõi. Với hai lõi, tạo lần lượt từng đơn với `--orders` và thư mục đầu ra riêng rồi tập hợp ba thư mục mang tên đơn. Lệnh `--check` đầy đủ vẫn cần đủ 11 sơ đồ. Dùng cùng toolchain để dựng lại cặp CPU và PGO. Giữ nguyên các thư mục đã dựng, gồm `pair.json` và hai thư viện cho mỗi cặp cùng `training.json` và `counters/` của PGO. Mỗi bước xác minh cặp so mã băm và nguồn hiện hành. Không ghép thủ công hai thư viện từ các bản dựng khác nhau.

`answer.json` là phương án tốt nhất được chọn và `choices.json` chứa cả ba phương án. Luồng này dùng CPU với hai thread và chế độ xoay `free` của solver. Để quay lại 4D, dùng `--arm escape`. Để quay lại 4C, dùng `--arm finish`. Đường CUDA có trình chạy riêng và yêu cầu xác nhận UUID ở [hướng dẫn GPU](gpu/README.md).

## Quy ước tên thí nghiệm

| Tên hoặc thành phần | Thay đổi |
|---|---|
| `finish` | 4C CPU + Rust AVX, cấu hình đối chứng |
| `escape` | Thêm pivot khi kẹt theo 4D |
| `gate`, `large` | Lọc pivot theo tải hoặc mở rộng có giới hạn lên 640 chi tiết |
| `pgo` | Huấn luyện GCC trên 228, IN51 và Z80252 với seed 941, chỉ đổi thư viện tìm kiếm |
| `epgo` | Hình học thử nghiệm và PGO, dựng lại cả hai thư viện vì thay cấu trúc dữ liệu |
| `avx`, `stress`, `ring`, `fast`, `fused` | Bộ lọc AVX2, lưu tải, vòng đệm L-BFGS và tổ hợp được khai báo ở [build.py](build.py) |
| `arch1`, `arch3`, `arch5`, `arch8` | Số sơ đồ phụ tối đa cho mỗi tổ hợp kích cỡ |
| `adapt` | Phân bổ lượt native theo cải thiện đã qua kiểm tra trên mỗi giây |
| `pack` | Đối chứng CPU PACK cho CUDA |
| `pop`, `place`, `both` | Dùng CUDA ở bước giải mã, đặt chi tiết hoặc cả hai |

Ghép các thành phần bằng dấu `+` như `escape+pgo`. `finish` luôn đứng riêng. Các chế độ CPU bổ sung cần được dựng với `python -m phase4e.build --modes avx fused` hoặc danh sách mong muốn. Xem hướng dẫn hình học cho `epgo`. AVX2 yêu cầu CPU hỗ trợ. Không bật cờ thử nghiệm trên dịch vụ công khai.

## Thử đối chứng

```bash
python -m phase4e.confirm runs/holdout --candidates pgo escape+pgo
```

Lệnh ghi thiết kế trước khi chạy. Các seed 1061, 1303, 1487, 1607, 1879 và 2029 dùng chung danh sách đơn, máy, ngân sách 120 giây và hai CPU cố định mỗi đơn. Mỗi cặp cấu hình có ba lần chạy trước và ba lần chạy sau. Mỗi lượt tạo tiến trình mới, tính thời gian khởi động từ trước khi gọi tiến trình, chấm ba phương án cuối bằng checker độc lập không dùng cache ở ngưỡng 0,01 mm. Không thay seed khi kết quả thấp.

`phase4e.compare` cần đủ sáu thư mục gốc chứa snapshot, trace và thư viện tương ứng. Bản chứng cứ rút gọn trong PR phục vụ đọc kết quả và so sánh, không đủ để chấm lại hình học. Không đưa UUID, file máy ảo, nhị phân, dữ liệu đăng nhập hoặc toàn bộ phương án vào Git.
