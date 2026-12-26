# Cutting Plan · thí nghiệm 4A

[Đọc kết quả](RESULTS.md) · [Phân tích thuật toán](RESEARCH.md) · [Mã điều phối](../solver/cutting/search4.py)

Mục tiêu là tăng hiệu suất vải gộp của **11 đơn, 180 giây mỗi đơn, 2 lõi mỗi tiến trình**. Dùng ba phương án khác nhau, góc `free` theo đề chung kết (0° hoặc 180° cho từng chi tiết). Tất cả thay đổi thuật toán đều phải bật rõ ràng. Lệnh cũ vẫn giữ mặc định cũ. Chọn `overlap` để quay về CPU-05 của 3C. Các chế độ 4A dùng cho thử nghiệm.

## Chuẩn bị

Nhánh `bench/cpu-4a` đã gồm mã nền 3C tại `d1fe6d6` và các cải tiến 4A. Để bench trong thư mục mới, lấy nhánh này và chạy lần lượt các bước bên dưới. Dùng `--mode finish` ở 180 giây và `--mode overlap` cho đối chứng.

```bash
git -c core.autocrlf=false clone --branch bench/cpu-4a https://github.com/phucvo-nino-nvd/marker-making.git marker-making-4a
cd marker-making-4a
```

Thực hiện trên Linux hoặc WSL, từ gốc dự án. Cần g++, Python 3.12, Rust hỗ trợ edition 2024 và taskset. Dùng checkout LF. Khi chỉ thay đổi Python vẫn cần bảo đảm thư viện C++ đúng phiên bản. Các chế độ dùng kernel 17 và 18 sẽ từ chối thư viện 3C cũ.

```bash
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

## Chạy một đơn

Thay `0,2` bằng hai CPU thuộc hai lõi khác nhau trên máy đích. Chọn tệp mới. `answer.json` là phương án tốt nhất, `choices.json` chứa cả ba. Thời gian `write_s` dừng ngay sau lần ghi cuối. Đo riêng thời gian tới khi tiến trình thoát nếu hệ thống sử dụng hạn cứng.

```bash
taskset -c 0,2 python -B -m phase3b.order data/orders/228.json answer.json \
  --report choices.json --seconds 180 --seed 223 --mode finish
```

| Chế độ | Hành vi |
|---|---|
| `overlap` | CPU-05, đối chứng |
| `reserve` | CPU-05 cùng phần dự phòng kết thúc của 4A, tắt toàn bộ phép tìm kiếm mới |
| [`alns`](ALNS.md) | Tháo và xếp lại một vùng, phân bổ lượt theo kết quả trước |
| [`compact`](COMPACT.md) | Dịch một chi tiết, tính lại vị trí các chi tiết liên quan bằng đường dài nhất |
| [`joint`](JOINT.md) | Thử hai tổ hợp cỡ đồng thời, kể cả khi cả hai chưa có sơ đồ |
| `cj` | Compact và Joint |
| [`duo`](DUO.md) | Một lần Compact và một lần ALNS trên cùng sơ đồ, hai worker đã có |
| [`refine`](REFINE.md) | Dựng lại một vế của cặp có chi phí gần hòa vốn |
| `finish` | Dành tối đa 6 giây cuối của ngân sách tìm kiếm cho Duo, quay lại luồng cũ nếu hết ứng viên |
| `pulse` | Khi Duet chững lại, dùng một số lượt tìm kiếm native sẵn có để nén theo đường dài nhất |

Các tổ hợp còn lại trong `search4.MODES` chỉ là công tắc nghiên cứu. Không suy kết quả của từng thành phần cho các tổ hợp chưa đo. `Session` chỉ nhận `search4` trên đơn CPU mới có đủ cờ `phase3c.flags("overlap")`, không bật CPU-06. CLI nhận 1–600 giây.

### Máy 22 vCPU

Nếu nhóm đã có trình chạy 11 tiến trình, giữ nguyên cách chia CPU và đổi `--mode` cho cả lô. Ví dụ Bash dưới đây chạy hai lô nối tiếp. Mỗi lô giải đồng thời 11 đơn trên 11 cặp CPU không giao nhau. Kiểm tra `taskset -pc $$` và `lscpu -e=CPU,CORE,SOCKET` trước, rồi chỉnh `pairs` theo máy. Nếu có thể, chọn hai lõi vật lý khác nhau trong mỗi cặp. Thời gian thực tế phụ thuộc vào hạn mức vCPU của máy ảo và đơn hoàn tất cuối cùng.

```bash
(
  set -euo pipefail
  pairs=(0,1 2,3 4,5 6,7 8,9 10,11 12,13 14,15 16,17 18,19 20,21)
  orders=(data/orders/*.json)
  [[ ${#orders[@]} == 11 && ${#pairs[@]} == 11 ]]
  mkdir -p runs
  root=$(mktemp -d runs/cpu-4a.XXXXXXXX)
  echo "$root"
  for mode in overlap finish; do
    pids=()
    for i in "${!orders[@]}"; do
      file=${orders[i]}
      dir="$root/$mode/$(basename "$file" .json)"
      mkdir -p "$dir"
      ( time -p taskset -c "${pairs[i]}" python -B -m phase3b.order "$file" \
          "$dir/answer.json" --report "$dir/choices.json" --seconds 180 \
          --seed 223 --mode "$mode" ) >"$dir/summary.json" 2>"$dir/time.log" &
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

Kiểm tra `alternatives` bằng 3, `valid` bằng `true` và `warnings` trong từng `summary.json`. Xem `real` trong `time.log` để tính cả thời gian thoát. Đổi seed sang 317 rồi 727 để xác nhận. Khi tính U gộp, dùng tổng diện tích chi tiết chia tổng diện tích vải, nhân 100.

## Đo lại có kiểm toán

Tạo bản checker tham chiếu ở vị trí trống. Audit sẽ so SHA-256 của checker, input, mã nguồn, binary, checkpoint, seed, cặp lõi và kiểm tra hình học lại với `cache=False`. Không sửa file được ghi trong manifest giữa các bước. Đổi tên thư mục nếu chạy lại. Ví dụ dưới đây dành cho máy có tám lõi với CPU chẵn thuộc các lõi khác nhau.

```bash
mkdir -p original
test -e original/checker.py || git show 7619e3c:solver/cutting/checker.py > original/checker.py
echo "4936098440b0db58e2709e4e35c765210c68bd7df220e9548dd711a485b93a36  original/checker.py" | sha256sum -c -

python -B -m phase4a.campaign runs/screen --seconds 60 --seeds 223 \
  --arms overlap compact duo refine --orders 9968 V3207-BLUE 228
python -B -m phase4a.audit runs/screen
python -B -m phase4a.diagnose runs/screen
```

Bỏ `--orders` để đo đủ 11 đơn. Có thể chỉ định `--cores` theo thứ tự các cặp. Số cặp phải chia hết cho số chế độ, với `overlap` đứng đầu. Audit yêu cầu mỗi trường hợp có đủ ba phương án phân biệt lúc công bố trong hạn. Các mốc `ready`, `last` và `exit` trong CSV lần lượt là lần công bố ba phương án dùng để chấm, lần ghi cuối của solver và lúc tiến trình kết thúc. Kiểm tra thêm `exit` nếu deadline tính cả quá trình.

Bộ đo lưu `latest.json` và bản chụp đã có trong hạn, kèm số liệu từng lần công bố. Tệp chụp dùng để audit được sao từ dữ liệu đã công bố, có thể được lưu sau hạn. Đồ thị theo thời gian dùng các lần công bố trung gian. Chỉ bản chụp cuối trong hạn được kiểm độc lập. Chỉ số `hit_s` là mốc đầu tiên hiệu suất gộp chạm điểm cuối của đối chứng trong cùng lượt. Một ô trống nghĩa là chưa chạm.

### Chẩn đoán từ nghiệm đã có

```bash
python -B -m phase4a.campaign runs/solo --seconds 180 --seeds 223 --arms overlap
python -B -m phase4a.audit runs/solo
python -B -m phase4a.diagnose runs/solo
for op in compact duo; do
  taskset -c 0,2 python -B -m phase4a.postprobe runs/solo --seconds 6 --mode "$op" > "runs/$op.jsonl"
done
python -B -m phase4a.potential runs/solo runs/compact.jsonl runs/duo.jsonl
```

Phép đo này nạp lại sơ đồ tốt nhất, giữ đúng phối cỡ, kiểm tra lại điểm xuất phát và chỉ tính phần tìm kiếm sau khi nạp. Chỉ dùng để kiểm tra giả thuyết. Không cộng vào thành tích 180 giây.

### Chạy song song và tổng hợp trên ba máy 24 vCPU

Chọn một giá trị `i` khác nhau trong 0, 1, 2 trên mỗi máy. Cùng một máy chạy cả ứng viên và đối chứng của cùng seed. Ví dụ dưới đây cần CPU 0–23 khả dụng và 24 nhóm lõi do hệ điều hành khách công bố. Các thư viện biên dịch trên ba máy phải khớp SHA. Chép cùng bản build tương thích nếu CPU khác nhau.

```bash
i=0
seeds=(223 317 727)
s=${seeds[$i]}
cores=()
for ((j=0; j<24; j++)); do cores+=( "$(((j+2*i)%24))" ); done
run="runs/full$s"
python -B -m phase4a.campaign "$run" --seconds 180 --seeds "$s" \
  --arms overlap reserve refine finish --cores "${cores[@]}"
python -B -m phase4a.audit "$run" --jobs 10
python -B -m phase4a.diagnose "$run"
```

Vòng thứ hai dùng `runs/late$s`, ba chế độ `--arms overlap finish pulse` và dịch thứ tự CPU theo `(i+1)%3`. Hai vòng đều chạy từ đầu. Không dùng lại nghiệm của vòng trước. Giữ cùng tên thư mục khi tập hợp kết quả. Mỗi thư mục cần có `manifest.json`, `times.jsonl`, `cases.csv`, `audit.json` và `diagnostics.json`.

```bash
python -B -m phase4a.fleet runs/full{223,317,727} > runs/full.json
python -B -m phase4a.fleet runs/late{223,317,727} > runs/late.json
```

Kết quả lịch sử của vòng đầu dùng bản mã trước khi có Pulse. Công cụ tổng hợp yêu cầu toàn bộ hash trùng nhau **trong từng vòng**. Tệp `diagnostics.original.json` lưu báo cáo ban đầu. Bản `diagnostics.json` được tính lại trên đúng trace đó để thêm mốc 86%.

## Kiểm thử

```bash
PYTHONPATH="$PWD/test" python -B -m unittest -v test_cutting test_cutting_checker \
  order_profile.test_timing order_profile.test_verify phase3a.test_pair \
  phase3a.gpu_test phase3a.energy_test phase3b.test_budget phase3b.test_duet \
  phase3b.test_check phase3b.test_geometry phase3b.test_audit phase3c.test_overlap \
  phase3c.test_independent phase3c.test_schedule phase3c.test_measure
python -B -m unittest discover -s phase4a -v
```

Test GPU ở đây bao phủ điều kiện lựa chọn backend. Các phép đo 4A đều chạy trên CPU.
