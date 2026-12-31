# Nghiên cứu A100 trên solver e0903e7

**Bắt đầu bằng [prompt bàn giao](HANDOFF.md)** nếu bạn tiếp tục tối ưu trên main mới. [Kiểm toán A100](AUDIT.md) và [số đo](benchmarks/a100.json) mô tả thử nghiệm GPU trên các tấm vải chiều dài cố định. [Kết quả Cutting Plan](CUTTING_PLAN.md) dùng đơn hàng theo cỡ trên CPU.

Cache khoảng trống đạt 1,0666× trong replay của slots, nhưng tác vụ này chỉ chiếm 0,395% tổng thời gian tiến trình sau khi trừ setup. Hãy giữ biến thể này ở chế độ thử nghiệm. Thư mục này không đổi hành vi mặc định của solver.

**Cập nhật trên main tại 6da3181.** Nhóm đã bổ sung B3/B2 và đường CUDA tùy chọn cho bài đơn hàng. [Xem bảng mới theo từng ngân sách](CUTTING_PLAN.md) trước khi dùng mốc CPU cũ. Công cụ capture và replay ở đây chỉ dành cho CUDA của bài tấm cố định.

## Kiểm tra nhanh trên máy không có GPU

Từ gốc repository, chạy bằng Python 3.12. Hai lệnh đầu kiểm tra bộ sinh mã và cách biểu diễn hình học. Lệnh cuối đối chiếu số liệu đã đưa vào repo. Các lệnh này không biên dịch hay đo tốc độ CUDA.

```bash
python3 -B -m unittest discover -s gpu_research/candidates -p 'test_*.py'
python3 -B gpu_research/dsl/field_bench.py --cpu-check --sets 000002
python3 -B gpu_research/check_summary.py
```

## Giả thuyết và quyết định

[Sankalp](https://sankalp.bearblog.dev/autoresearch/) và [Mike](https://ml-mike.com/writing/qr_v2/) nghiên cứu QR. Phần áp dụng được ở đây là tách phép toán, khóa dữ liệu chạy, so với baseline cùng điều kiện, đo cả trường hợp thất bại và xác nhận trên trường hợp bổ sung. Bài giác sơ đồ có ràng buộc hình học và tìm kiếm theo thời gian. Không có phép phân rã QR nào cần thay thế. Tham khảo thêm [GPU MODE](https://www.gpumode.com/working-groups).

| Thử nghiệm | Giả thuyết | Cách phân biệt |
|---|---|---|
| Triton field | Ghép công việc tính trường khoảng cách trên các polygon | So từng ô với CUDA FP32, đo đơn hình và nhiều hình, kiểm tra tỷ trọng field |
| warp, update, slots, combined | Bớt trao đổi thanh ghi và đồng bộ khi tìm cực trị | Đo riêng và kết hợp, so A/A với A/B |
| counts, cache | Tránh nhiều lượt đọc phụ thuộc địa chỉ khi dò các khoảng trống | Chỉ lưu số lượng so với lưu cả khoảng cuối và biên trước nó, so từng byte đầu ra |
| inactive | Bỏ qua bước giảm nếu mọi lane đều không có hiệu chỉnh | Vẫn phải cập nhật pressure theo quy tắc cũ, so một bước và chuỗi dài |
| setup_probe | Việc nạp lại thư viện driver có chi phối bước khởi tạo hay không | Chạy tuần tự hai chế độ nạp thư viện với context riêng mỗi lần |
| solver A/B | Tốc độ cục bộ có đổi số bộ tìm được ở hạn giờ không | Bản chuẩn so với cache. Chạy riêng một tiến trình và tám tiến trình, đảo thứ tự theo nhóm |

## Đóng gói bản đối chứng

Cần bản clone có lịch sử chứa e0903e7. Lệnh sau trích solver và dữ liệu huấn luyện từ đúng commit gốc, đồng thời lấy các công cụ đã commit trên HEAD theo danh sách trong package.py. Bản chỉnh sửa chưa commit không được đóng gói. Lệnh từ chối ghi đè gói cũ. Đối chiếu SHA-256 được in ra trước khi dùng gói trên máy khác.

```bash
python3 -B gpu_research/package.py resonance-a100.tar.gz
```

## Tái tạo trên A100

Giải nén gói vào thư mục Linux mới. Từ gốc thư mục đó dùng Bash trên một A100 80 GB độc quyền. Lượt đầy đủ bên dưới cần 16 CPU logic khả dụng, taskset và không có tác vụ khác dùng GPU. Các lệnh có thể phát sinh chi phí nếu dùng máy thuê. Dùng GPU đang được cấp sẵn. Các script không tạo server. Cần NVCC, driver, Python 3, g++, Cargo, Git, Shapely 2, NumPy, tqdm và Triton/PyTorch cho thử nghiệm DSL. `bootstrap.sh` cài Rust nếu thiếu và có thể cài gói Python. Dùng môi trường tách biệt. `gpu_research/package.py` tạo tar từ đúng commit gốc và công cụ nghiên cứu, không đóng gói bằng chứng. [Notebook](notebooks/README.md) là phương án thủ công chưa chạy trên Colab.

```bash
bash gpu_research/bootstrap.sh
source .gpu/env.sh
bash gpu_research/compile.sh warp update slots combined counts cache inactive
python3 gpu_research/dsl/field_bench.py --sets 000002,000000,000001 --repeat 15 --batch 12 --out .gpu/results/field.json
ab=(python3 gpu_research/harness/solver_ab.py --a .gpu/bin/capture --capture --budget 290 --timeout 300 --seed 223)
"${ab[@]}" --jobs 8 --cases 000002,000003,000290,000000,000068,000015,000102,000748 --out .gpu/results/cap_multi
"${ab[@]}" --jobs 1 --cases 000002 --out .gpu/results/cap_single
python3 gpu_research/measure.py screen1
python3 gpu_research/measure.py holdout1 --confirm --steps 2048
python3 gpu_research/measure.py screen2 --slots cache,counts --compress inactive
python3 gpu_research/measure.py holdout2 --confirm --steps 2048 --slots cache,counts --compress inactive
bash gpu_research/build_variant.sh cache
pair=(python3 gpu_research/harness/solver_ab.py --a .gpu/bin/baseline --b .gpu/bin/cache --budget 290 --timeout 300 --seed 223)
"${pair[@]}" --jobs 8 --cases 000002,000003,000290,000000,000068,000015,000102,000748,000018,000019,000020,000021,000022,000023,000024,000025,000060,000061,000062,000063,000064,000065,000066,000067 --out .gpu/results/ab_multi
"${pair[@]}" --jobs 1 --cases 000002,000003,000290 --out .gpu/results/ab_solo
c++ -O3 -std=c++17 -I"$CUDA_HOME/include" gpu_research/setup_probe.cpp -ldl -o .gpu/bin/probe
for option in "" --nodelete --nodelete ""; do .gpu/bin/probe .gpu/fatbins/baseline/slots.fatbin $option; done >.gpu/results/setup.jsonl
```

Các thư mục đầu ra phải mới. Hãy giữ nguyên phiên Bash để dùng các biến môi trường đã nạp. Hệ thống gốc dùng khóa liên tiến trình. Các phép đo replay và probe chạy riêng khi không có solver khác dùng GPU. Sau khi thu đầy đủ tất cả các lượt ở trên, tạo báo cáo cục bộ. Các lệnh dưới đây đọc dữ liệu thô trong .gpu/results, không đọc tệp tổng hợp trong benchmarks. Không dùng tùy chọn -O vì các bước kiểm tra dữ liệu dùng assert.

```bash
python3 -B gpu_research/audit.py .gpu/results .gpu/metrics.json
python3 -B gpu_research/report.py --data .gpu/results --out .gpu/index.html
```

Mã nguồn CUDA của bản thử có thể xuất riêng bằng `python3 gpu_research/candidates/generate.py --variant cache --out /tmp/nest-cache`. Bản thử chỉ thay `slots.cu`. Giữ nguyên tệp ban đầu trong `solver/`. Có thể quay lại ngay bằng cách dùng binary baseline. Xem thêm [bộ đo](harness/README.md), [các phép giảm](candidates/README.md) và [Triton](dsl/README.md).
