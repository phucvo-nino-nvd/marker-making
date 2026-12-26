# Cutting Plan · thử nghiệm CPU 3C

[Kết quả và giới hạn](RESULTS.md) · [Đối chiếu checker](evidence/replay.json) · [Kiểm thử](#kiểm-tra-và-đo-lại)

## Dùng thử

Nhánh `bench/cpu-3c` đã có mã 3A–3C và 11 đơn trong `data/orders`. Chọn `base3b` làm đối chứng và `overlap` để thử CPU-05. Chạy trên Linux hoặc WSL, với Python 3.12, g++, Rust hỗ trợ edition 2024 và `taskset`. Chạy từ gốc repo trong Bash. Không cần GPU.

```bash
git fetch origin bench/cpu-3c
git switch bench/cpu-3c
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
unset IU_CUDA IU_CUDA_UUID IU_CUDA_BATCH IU_CUDA_TRACE CUTTING_LIB_DIR
export CUDA_VISIBLE_DEVICES="" RAYON_NUM_THREADS=2
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1 NUMEXPR_NUM_THREADS=1
bash solver/cutting/native/build.sh
cargo build --manifest-path solver/Cargo.toml --release --locked --bin strip
lscpu -e=CPU,CORE,SOCKET
```

Chạy thử một đơn.

```bash
taskset -c 0,2 python -B -m phase3b.order data/orders/228.json answer.json \
  --report choices.json --seconds 30 --seed 727 --mode overlap
```

Thay `0,2` bằng hai CPU thuộc hai lõi vật lý khác nhau. Chọn tên tệp đầu ra mới. `answer.json` chứa phương án tốt nhất, `choices.json` có các phương án, điểm và cảnh báo. Xem số phương án và cảnh báo trước khi dùng. `write_s` đo tới khi ghi xong. Muốn tính cả thời gian thoát tiến trình, dùng bộ đo bên dưới.

| `--mode` | Hành vi |
|---|---|
| `base3b` | CPU-01, CPU-03 và CPU-04 của 3B |
| `overlap` | 3B kèm CPU-05 |
| `schedule` | 3B kèm CPU-06 |
| `both3c` | 3B kèm cả CPU-05 và CPU-06 |

Các cờ mới mặc định tắt. Khi gọi Python, dùng `phase3c.flags(mode)` để tạo các cờ boolean cho `Session`. Hai cờ mới yêu cầu đủ ba cờ nền 3B, đơn mới trên CPU, không có `initial` và ngân sách tối đa 600 giây. Giới hạn chỉ là cơ chế phân bổ thời gian. Một lệnh hình học đang chạy vẫn có thể làm tiến trình trễ hạn. CLI dùng lại bộ chạy 3B và giữ nguyên mặc định cũ nếu bỏ `--mode`.

## Khi máy có 22 vCPU

Nếu bộ chạy của nhóm đã chia 11 đơn thành 11 tiến trình, giữ nguyên cách chia và chọn một chế độ ở mỗi lệnh chạy đơn. Dùng 11 cặp CPU không giao nhau và một thư mục kết quả riêng cho mỗi đơn. Kiểm tra `lscpu -e=CPU,CORE,SOCKET`, CPU mà tiến trình được phép sử dụng và hạn mức CPU của môi trường ảo. Hai vCPU có thể dùng chung một lõi vật lý.

Trong `Portfolio`, một luồng chính và một luồng phụ xử lý tìm kiếm. Khi vào Duet, một luồng native chạy cùng tiến trình `strip` giới hạn một luồng, thay cho luồng phụ đang rảnh. HiGHS dùng một luồng. Các thư viện vẫn có thể tạo luồng phục vụ khác. Gắn từng tiến trình vào đúng hai vCPU ngay khi khởi tạo để tiến trình con thừa hưởng giới hạn. Đặt số luồng BLAS và OpenMP như ở trên.

CPU-05 xử lý hình học bên trong từng đơn. CPU-06 đo tiến độ của chính đơn đó theo thời gian thực nên nhạy hơn với tải CPU. Tổng thời gian khi chạy song song phụ thuộc vào đơn hoàn tất cuối cùng và chi phí khởi động cả lô. Kết quả cục bộ đo bốn tiến trình trên tám lõi vật lý. Thông lượng 11 tiến trình trên 22 vCPU chưa được đo. Để so chất lượng, chạy 3B và 3C thành hai lô riêng trên cùng máy, cùng seed, cùng hạn, cùng cách chia lõi.

### Chạy từng lô 11 đơn

Ví dụ Bash dưới đây giả định máy cho phép dùng CPU 0 đến 21. Chỉnh `pairs` theo kết quả `lscpu` và `taskset -pc $`. Dùng hai CPU thuộc hai lõi khác nhau trong mỗi cặp nếu máy cho phép. Hai lô chạy nối tiếp. Mỗi đơn có tệp riêng. Thời gian `real` của từng tiến trình nằm trong `time.log`.

```bash
(
  set -euo pipefail
  pairs=(0,1 2,3 4,5 6,7 8,9 10,11 12,13 14,15 16,17 18,19 20,21)
  orders=(data/orders/*.json)
  [[ ${#orders[@]} == 11 && ${#pairs[@]} == 11 ]]
  mkdir -p runs
  root=$(mktemp -d runs/cpu-3c.XXXXXXXX)
  echo "$root"
  for mode in base3b overlap; do
    pids=()
    for i in "${!orders[@]}"; do
      file=${orders[i]}
      dir="$root/$mode/$(basename "$file" .json)"
      mkdir -p "$dir"
      ( time -p taskset -c "${pairs[i]}" python -B -m phase3b.order "$file" \
          "$dir/answer.json" --report "$dir/choices.json" --seconds 30 \
          --seed 727 --mode "$mode" ) >"$dir/summary.json" 2>"$dir/time.log" &
      pids+=("$!")
    done
    rc=0
    for pid in "${pids[@]}"; do
      wait "$pid" || rc=1
    done
    (( rc == 0 )) || exit 1
  done
)
```

Đối chiếu `valid`, `alternatives` và `warnings` trong mỗi `summary.json`. Với cùng seed và cùng lô, lấy tổng diện tích chi tiết chia tổng diện tích vải của các nghiệm tốt nhất để tính U gộp. Đoạn lệnh này đo thông lượng thực tế. Để kiểm lại từng gói nghiệm bằng checker gốc ở đúng hạn, dùng quy trình dưới đây trên các nhóm lõi phù hợp.

## Kiểm tra và đo lại

Lấy checker từ Git để chấm độc lập. Bản đối chứng này dùng SHA-256 đã cố định và `cache=False`. Dùng thư mục đầu ra mới cho mỗi thí nghiệm.

```bash
mkdir -p original
git show 7619e3c:solver/cutting/checker.py > original/checker.py
PYTHONPATH="$PWD/test" python -B -m unittest test_cutting test_cutting_checker \
  order_profile.test_timing order_profile.test_verify phase3a.test_pair \
  phase3a.gpu_test phase3a.energy_test phase3b.test_budget phase3b.test_duet \
  phase3b.test_check phase3b.test_geometry phase3b.test_audit phase3c.test_overlap \
  phase3c.test_independent phase3c.test_schedule phase3c.test_measure

python -B -m phase3b.trial runs/new30 --seconds 30 --seeds 223 317 727 \
  --variants base3b overlap schedule both3c --cores 0 2 4 6 8 10 12 14
python -B -m phase3b.review runs/new30 --jobs 4
python -B -m phase3c.compare runs/new30 --output runs/new30/analysis.json
```

Chọn tám lõi vật lý nếu chạy đồng thời bốn cấu hình. Để so hai cấu hình trên bốn lõi, dùng `--variants base3b overlap --cores 0 2 4 6`. Giao diện bộ đo giữ tên mô-đun 3B. Mỗi đơn chạy trong tiến trình mới. Bộ kiểm toán kiểm tra mã nguồn, thư viện, cờ thực tế, lõi chạy, SHA-256 của dữ liệu và gói ba phương án ghi kịp hạn. Các mốc chất lượng trung gian lấy từ nhật ký công bố. Chỉ ba nghiệm trong gói tại hạn được kiểm lại độc lập. `compare` đọc các báo cáo nhỏ, tính lại thay đổi U gộp, kết quả khi bỏ từng đơn và thời gian cho mỗi lần kiểm.
