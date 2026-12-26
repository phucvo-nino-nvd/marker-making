# Phase 4E · Chia hai A100 cho 11 đơn

Mỗi đơn có hai vCPU cố định, một tiến trình mới và tối đa một UUID GPU đã cấp. Cùng seed, thứ tự đơn, ngân sách và cấu hình tìm kiếm `finish`, so các nhánh sau.

| Nhánh | Native | Population | Mục đích |
| --- | --- | --- | --- |
| `finish` | 4C CPU | CPU | Mốc sử dụng thực tế |
| `pack` | 4C CPU PACK | CPU | Mốc cho phần tăng thêm do GPU |
| `pop` | 4C CPU PACK | CUDA khi có khóa | Tách chi phí giải mã |
| `place` | 4C PACK có CUDA cho style 14 | CPU | Tách chi phí đặt chi tiết |
| `both` | Như `place` | Như `pop` | Đo hai đường CUDA trong cùng tiến trình |

Nếu bật `+escape`, cũng phải chạy `pack+escape` để giữ cùng chiến lược. Các cấu hình GPU dùng cùng `libpopulation_cuda.so` dựng từ `fragment.cu` của solver. `libcutting.so` và `libpopulation.so` luôn đi theo cặp vì truyền trực tiếp con trỏ bảng C++. Bản GPU sinh từ `phase4c.gpu.build --pack --population` với khóa mặc định đóng ở từng bảng. Lệnh dựng kiểm tra ABI và ghi cờ, mã băm nguồn cùng ba thư viện vào `build.json`.

## Chạy trên VM đã cấp

Cần Linux, CUDA 12.8 có `nvcc` trong PATH, A100 80 GB, gói Python của solver, binary Rust `strip` và checker tham chiếu đúng bản theo [4D](../../phase4d/README.md). Thư mục dựng phải mới. Chỉ dựng lại cặp CPU nếu chưa có cặp khớp nguồn hiện tại. Gán `PHASE4E_DEVICES` bằng hai UUID đầy đủ do người vận hành cấp, phân cách bằng dấu phẩy.

```bash
python -B -m unittest -v phase4e.gpu.test_gpu
python -B -m phase4c.build --modes cpu next
python -B -m phase4e.gpu.build pairs4e/cuda --min-items 48
: "${PHASE4E_DEVICES:?Cần hai UUID A100 đã cấp}"
export PHASE4E_DEVICES
python -B -m phase4e.campaign runs/screen --seconds 45 --seed 223 \
  --orders 228 IN51 --arms finish pack pop place both
python -B -m phase4e.campaign runs/screen --audit-only
```

Bỏ `--orders` để dùng đủ 11 đơn đồng thời. Ngưỡng 48 nhằm bao gồm cả marker 52 chi tiết trong [replay 4C](../../phase4c/evidence/greplay.json) của dev3. Mặc định của công cụ dựng là 96. Giữ nguyên ngưỡng khi so cặp.

## Phân bổ và đọc kết quả

Launcher chia xen kẽ các đơn cho hai UUID. Mỗi lượt `Native.search` style 14 đủ điều kiện hoặc `Population._device` thử lấy khóa không chờ. Nếu bận, lượt đó dùng CPU. Khóa chung nằm ở `pairs4e/locks/<UUID>/0`. Mọi tiến trình khác trong cùng phép đo phải dùng cùng thư mục. Khóa chỉ điều phối các tiến trình tuân thủ giao thức. NVML kiểm tra mức dùng tối đa 20% và còn ít nhất 2 GiB khi lấy khóa. Lần đầu, CUDA Driver phải thấy đúng một UUID trùng với GPU đã cấp. Trong cùng tiến trình, tối đa một lượt mỗi loại có thể chia cửa sổ đó. Giải phóng buffer và stream trước khi nhả khóa. Các tiến trình vẫn có thể giữ CUDA context giữa các lượt. Cơ chế này không đảm bảo mọi đơn đều giành được khóa.

- `dispatch.json` phải trùng `trace.json.gpu4e`. `mode` là yêu cầu, `actual` là hoạt động đã đo. `requested_ok` chỉ đúng khi hoàn thành đủ các đường đã yêu cầu, không lỗi CUDA.
- `population.layouts` đếm layout giải mã. `population.launches` đếm các lô đã hoàn tất. `batch_s` gồm sinh ứng viên, truyền dữ liệu, giải mã và chọn kết quả trên máy chủ.
- `placement.success` đếm lần đặt thành công. `gpu_us` là microsecond phía máy chủ gồm đóng gói, truyền, chờ và tinh chỉnh. `profiles` cộng số profile gần nhất trên từng bảng. Hai đường có thể chạy đồng thời, nên không cộng thời gian của chúng để suy ra thời gian giải đơn.
- `lease.windows` chứa các cặp mốc nanosecond theo đồng hồ monotonic của cùng máy. `check_windows` loại cửa sổ trùng UUID và chồng thời gian. `busy` gồm xung đột khóa, tải thiết bị và lần nhường lượt. `reasons` cho biết vì sao không chạy đủ đường yêu cầu.
- Chỉ dùng kết quả đủ lượt, đúng hạn và được checker xác nhận để so hiệu quả. Báo riêng đơn chỉ dùng CPU hoặc chỉ hoàn tất một trong hai đường. Test giả lập GPU kiểm tra khóa Linux thật và cách đọc bộ đếm. Chạy trên đơn thật mới xác nhận được CUDA hoạt động.
