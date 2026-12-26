# 4C · Cutting Plan trên 2 vCPU mỗi đơn

[Kết quả và giới hạn](RESULTS.md) · [CPU](CPU.md) · [Rust và C++](rust/README.md) · [GPU](gpu/README.md)

Bắt đầu từ [4A `a3248c9`](https://github.com/phucvo-nino-nvd/marker-making/commit/a3248c99f1393d370561bd1c5841e56216f8fca8). Giữ chế độ `finish`, ba lựa chọn, chế độ free với góc 0° và 180° do solver hỗ trợ, dung sai 0,01 mm. Không thay đổi cấu hình chạy mặc định của ứng dụng. Cờ thử nghiệm chỉ có hiệu lực trong tiến trình được cấp cờ.

## Cài và chạy một đơn

Nếu nhận gói `phase4c-a3248c9.zip`, tạo một worktree sạch tại commit 4A ở trên rồi giải nén vào gốc worktree trước khi chạy. Gói chỉ chứa các tệp mới và tệp thay đổi, bao gồm báo cáo và số liệu rút gọn. Không giải nén đè lên bản đang có sửa đổi. Các thư viện và binary phải được biên dịch trên máy đích.

Dùng Linux, checkout LF, Python 3.12, g++ hỗ trợ C++17, Cargo hỗ trợ edition 2024 và `taskset`. Chạy từ gốc repo. Chọn CPU thuộc hai lõi khác nhau trong tập được phép.

```bash
set -euo pipefail
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
unset IU_C_RUST CUTTING_LIB_DIR CARGO_TARGET_DIR IU_CUDA IU_CUDA_UUID IU_CUDA_TRACE
export PYTHONDONTWRITEBYTECODE=1 CUDA_VISIBLE_DEVICES="" RAYON_NUM_THREADS=2
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1 NUMEXPR_NUM_THREADS=1
cargo build --manifest-path solver/Cargo.toml --release --locked --bin strip
python -m phase4c.build --modes stock cpu next isa
lscpu -e=CPU,CORE,SOCKET
taskset -c 0,1 python -m phase4c.cli data/orders/228.json answer.json \
  --report choices.json --native cpu --rust-avx --seed 223 --seconds 120
```

Dùng tên tệp đầu ra mới. `answer.json` là phương án tốt nhất và `choices.json` có đủ ba phương án. Để chạy đối chứng, thay `--native cpu --rust-avx` bằng `--native stock`. Cả hai thư viện dùng chung đối tượng C++, nên **không sao chép riêng một tệp .so**. `phase4c.build` yêu cầu thư mục đích mới cho mỗi cấu hình. Chuyển cặp cũ ra khỏi `pairs4c/` khi cần biên dịch lại, giữ nguyên dữ liệu đo cũ.

| Tên ở benchmark | Lệnh chạy một đơn | Khác biệt chính |
| --- | --- | --- |
| finish | `--native stock` | Đối chứng 4A |
| cpu+rust | `--native cpu --rust-avx` | Lọc vật cản theo dải, cận hình chiếu và Rust AVX |
| next | `--native next` | Hai tối ưu C++ và bảng chỉ số gọn |
| next+rust | `--native next --rust-avx` | Thêm Rust AVX vào next |
| isa+rust | `--native isa --rust-avx` | Như next+rust, thêm `-march=native -ffp-contract=off` khi biên dịch libcutting |

`libpopulation` dùng `-march=native` như 4A ở tất cả các bản. Biên dịch trên máy đích. Rust tự dùng đường dự phòng khi thiếu AVX. Máy chủ HTTP và bộ kiểm tra giữ nguyên. Biến môi trường `IU_C_RUST=1` cũng có thể bật tối ưu ở các lệnh gọi Sparrow khác nên chỉ đặt trong tiến trình cần đo.

## Kiểm thử và so sánh

```bash
mkdir -p original
git show 7619e3c:solver/cutting/checker.py > original/checker.py
python -m unittest phase4c.test_cpu phase4c.cli.test_pair
cargo test --manifest-path solver/Cargo.toml --release --locked --bin strip -- --test-threads=1
CUTTING_LIB_DIR="$PWD/pairs4c/cpu" IU_C_RUST=1 python -m unittest discover -s test -p 'test_cutting*.py'
python -m phase4c.campaign runs/f120s223 --seconds 120 --seed 223 --arms finish cpu+rust isa+rust
python -m phase4c.study runs/f120s223 --check-files --output runs/f120s223/study.json
```

Chạy mỗi hàng bên dưới trong cùng một môi trường. Dùng 22 vCPU khả dụng trên 22 lõi mà hệ điều hành nhận là riêng biệt. Giữ tất cả 11 tệp kể cả dev3. Mỗi cấu hình trong một hàng chạy thành một lượt 11 đơn đồng thời và được ghim hai CPU mỗi đơn. Biến thể nằm trong tên thư mục cha của seed. Trường `finish` bên trong là chế độ tìm kiếm chung.

| Seed | Thứ tự 120 giây | Thứ tự 180 giây |
| ---: | --- | --- |
| 223 | finish cpu+rust isa+rust | isa+rust cpu+rust finish |
| 317 | cpu+rust isa+rust finish | finish isa+rust cpu+rust |
| 727 | isa+rust finish cpu+rust | cpu+rust finish isa+rust |

Mỗi seed trên một máy, vì vậy không thể tách tác động của seed khỏi khác biệt giữa máy. So từng cặp trong một hàng. Bộ đo tính từ trước khi khởi chạy tiến trình, lưu ảnh chụp cuối cùng đúng hạn có ba phương án và đo riêng lúc thoát. U gộp bằng 100 nhân tổng diện tích chi tiết chia tổng diện tích vải của phương án tốt nhất từng đơn. Điểm của nhiều seed là trung bình của các U gộp. Không lựa chọn riêng kết quả tốt nhất giữa các seed hay máy.

Dùng các lệnh sau khi có đủ ba thư mục với cùng hash nguồn và binary. Giữ nguyên tên thư mục khi chuyển dữ liệu. Bộ kiểm tra `study` cần trace. Khi đã có `study.json`, lệnh `compare` chỉ cần ba file manifest, audit và study của từng lượt.

```bash
python -m phase4c.cli.compare runs/f120s* --output combined120.json
python -m phase4c.cli.quality runs/f120s* --output quality120.json
```

`quality` tính thời điểm mỗi bản lần đầu đạt U cuối cùng của đối chứng cùng seed. Tỉ số dùng thời điểm đối chứng lần đầu đạt mức đó chia thời điểm ứng viên đạt. Nếu có lượt không đạt, không tính trung vị gộp. Các mốc T85, T86, T87 và thời gian đạt cùng U được dựng từ lần công bố đầu tiên đủ ba lựa chọn của từng đơn trở đi, ghép theo thời gian tương đối từ lúc khởi chạy từng tiến trình. Chỉ snapshot cuối được kiểm lại độc lập. Không cộng các thời lượng của những việc chạy song song.

## Đo cùng khối lượng tính toán

`EARLY` và `FULL` trỏ tới thư mục chứa các thư mục tên đơn, mỗi đơn có `30.json` hoặc `90.json`. Dùng checkpoint của cùng bản 4A cho mọi ứng viên. Vòng đầu dùng 228, 44720, 54304, 9968, IN51 và V3207-BLUE. Vòng sau dùng 11 đơn. Có thể tạo lại điểm xuất phát bằng `phase4c.campaign` với `--arms finish` rồi dùng thư mục `<đầu-ra>/finish/223/finish`. Chạy theo giây có thể tạo ra checkpoint khác.

```bash
python -m phase4c.replay "$EARLY" --seconds 30 --output runs/screen
python -m phase4c.replay "$FULL" --seconds 90 --output runs/fulldeep \
  --seeds 223 317 --styles 14 --arms cpu next --repeats 4
python -m phase4c.replay "$FULL" --seconds 90 --output runs/isa \
  --seeds 223 --styles 14 --arms next isa --repeats 4
```

Replay chọn marker có tích chiều dài và số lớp lớn nhất, giữ style, số bước và seed, so mã trả về, tọa độ, số probe, cặp, profile và lần đánh giá. Mỗi marker ghim một CPU. Tốc độ là tổng trung vị thời gian đối chứng chia tổng trung vị ứng viên trên các mẫu có nghiệm khớp sau lượt làm nóng. Mã nội bộ ghi bộ đếm cả khi không có nghiệm. Kết quả replay không thay thế đối chiếu 11 đơn.

## Giới hạn an toàn khi dùng GPU

Đọc [hướng dẫn GPU](gpu/README.md) trước khi chạy. CUDA trong 4C chỉ nằm trong thư viện nghiên cứu riêng cho style 14. Lệnh `phase4c.cli` và các chiến dịch CPU không tự bật GPU. Thử nghiệm đơn thật cần UUID GPU đã cấp và khóa độc quyền. Không chia sẻ một thư viện thử nghiệm cho nhiều tiến trình đồng thời trên cùng GPU.
