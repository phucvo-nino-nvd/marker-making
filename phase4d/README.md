# 4D · Tìm bố cục tốt hơn trong cùng thời gian

[Kết quả và quyết định](RESULTS.md) · [Chọn sơ đồ](REGION.md) · [Đổi tiếp xúc](ESCAPE.md) · [Ghép sơ đồ](LAYOUT.md)

Mốc gốc là [PR 4C ở commit 07c7b8c](https://github.com/phucvo-nino-nvd/marker-making/pull/2). Gói ZIP 4D chỉ chứa các tệp thay đổi so với commit này. Giải nén vào worktree sạch của đúng commit rồi dựng lại hai thư viện native. Hãy giữ thư mục 4C dùng để so sánh riêng. Không dùng lại thư viện từ lần build trước.

## Chạy một đơn

Dùng Linux, checkout LF, Python 3.12, trình biên dịch C++17 và Rust hỗ trợ edition 2024. Chạy từ gốc repo trên hai CPU khác lõi. Dùng đường dẫn mới cho mọi tệp đầu ra. Cách tạo môi trường chi tiết nằm ở [README 4C](../phase4c/README.md).

```bash
set -euo pipefail
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
unset IU_D_ESCAPE IU_D_REGION IU_D_LAYOUT IU_C_RUST CUTTING_LIB_DIR CARGO_TARGET_DIR
unset IU_CUDA IU_CUDA_UUID IU_CUDA_BATCH IU_CUDA_TRACE
export CUDA_VISIBLE_DEVICES="" PYTHONDONTWRITEBYTECODE=1 RAYON_NUM_THREADS=2
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1 NUMEXPR_NUM_THREADS=1
cargo build --manifest-path solver/Cargo.toml --release --locked --bin strip
python -m phase4c.build --modes cpu
lscpu -e=CPU,CORE,SOCKET
IU_D_ESCAPE=1 taskset -c 0,1 python -m phase4c.cli data/orders/228.json run228.json \
    --report choices228.json --native cpu --rust-avx --seed 223 --seconds 30
```

Để chạy đối chứng, đổi thành `IU_D_ESCAPE=0` và dùng tên tệp mới. `run228.json` chứa phương án tốt nhất, `choices228.json` chứa đủ ba phương án. Mỗi cấu hình phải khởi động tiến trình mới. Thư viện C++ lưu giá trị cờ sau lần sử dụng đầu tiên.

| Tên trong dữ liệu 4D | Cờ được bật | Cơ chế |
| --- | --- | --- |
| `finish` | Không cờ 4D | 4C CPU + Rust AVX, chế độ tìm kiếm finish |
| `region` | `IU_D_REGION=1` | Điều chỉnh việc chọn sơ đồ theo số giây và chiều dài đã giảm gần đây |
| `escape` | `IU_D_ESCAPE=1` | Đổi vị trí hai chi tiết khi style 14 bị chững bốn bước |
| `layout` | `IU_D_LAYOUT=1` | Ghép hai sơ đồ theo số lớp chung rồi nén vùng tiếp giáp |

Các cờ đều tắt theo mặc định. Biến môi trường tác động lên cả tiến trình. Đặt cờ cho lệnh đang đo và tránh export toàn phiên. Để quay lại đúng mã gốc, dùng worktree 4C riêng. Tên `finish` trong báo cáo **4C** cũ chỉ 4A, khác với ý nghĩa trong báo cáo này.

## Đối chứng trên 11 đơn

Bộ đo cần 22 vCPU khả dụng thuộc 22 lõi hệ điều hành nhận diện riêng. Dựng checker đúng nguồn LF, không dùng cache. Dùng cùng cặp thư viện CPU, cùng binary Rust, giữ ba phương án, chế độ free của solver và ngưỡng 0,01 mm. Các cấu hình chạy lần lượt, mỗi lượt chạy đồng thời 11 đơn kể cả dev3. Giữ từng đơn trên cùng hai lõi. Mỗi lần bắt đầu từ đầu và tính cả khởi động lẫn ghi kết quả.

```bash
mkdir -p original
git show 7619e3c:solver/cutting/checker.py > original/checker.py
python -m unittest -v phase4d.test_region phase4d.test_layout phase4d.test_escape phase4d.checks.test_campaign

run_wave() {
    local sec="$1" seed="$2" folder="runs/d${1}s${2}"
    shift 2
    python -m phase4d.campaign "$folder" --seconds "$sec" --seed "$seed" --arms "$@"
    python -m phase4c.study "$folder" --check-files --output "$folder/study.json"
}
run_wave 45 223 finish region layout escape
run_wave 45 317 escape layout region finish
run_wave 120 223 escape finish
run_wave 120 317 finish escape
run_wave 120 727 escape finish

for seconds in 45 120
do
    roots=(runs/d"${seconds}"s*)
    python -m phase4c.cli.compare "${roots[@]}" --output "combined${seconds}.json"
    python -m phase4c.cli.quality "${roots[@]}" --output "quality${seconds}.json"
    python -m phase4d.checks.report "${roots[@]}" --output "report${seconds}.json"
done
```

Trong `runs` chỉ nên có các lượt trên khớp mẫu tên. `compare` kiểm nguồn, seed, hạn thoát, CPU và đủ ba lựa chọn trước khi tính U. `quality` đo thời gian đạt mức U cuối của đối chứng cùng seed dựa trên trace. Mốc thời gian trung gian có độ phân giải theo lần công bố. Checker tham chiếu kiểm độc lập ba lựa chọn cuối. `report` so từng đơn và tính lại U khi lần lượt bỏ một đơn để nhận biết kết quả phụ thuộc vào đâu. Bảng xếp hạng chính luôn dùng cả 11 đơn.

## Kiểm tra cơ chế trên sơ đồ thật

```bash
mkdir -p runs/ref4c
git archive 07c7b8c solver/cutting/native | tar -x -C runs/ref4c
taskset -c 0,1 python -m phase4d.checks.replay runs/d45s223/finish/223/finish \
    --reference runs/ref4c/solver/cutting/native --output replay.json
```

Dùng snapshot 45 giây đã qua checker, lấy sơ đồ có chiều dài nhân số lớp lớn nhất trong lựa chọn đầu mỗi đơn. Cố định style 14, 48 vòng, hai seed. Chạy từng chế độ trong một tiến trình riêng, so mã băm tọa độ và chiều dài giữa 4C và bản tắt cờ. Bản đếm số lần đổi tiếp xúc chỉ dùng trong phép thử này. Kết quả theo sơ đồ giúp giải thích hành vi, không thể cộng trực tiếp vào U toàn đơn.
