# 4E · Gom các kernel đếm cặp khi đặt chi tiết

Đây là phép đo riêng cho `iu_search` style 14, một marker cố định, một GPU. Không nạp hai thư viện thử nghiệm vào solver đang chạy Population. Cả hai đều được sinh từ bản CUDA PACK 4E bằng cờ đã ghi trong `pairs4e/cuda/build.json`. Mỗi bản chỉ có riêng `libcutting`, không dựng `libpopulation`.

## Vì sao có thể trì hoãn

Trong [place.hpp](../../solver/cutting/native/place.hpp), [placement.inc](../../phase4c/gpu/placement.inc) và [kernel.cpp](../../solver/cutting/native/kernel.cpp), `pairs` đếm số va chạm đã xét. Giá trị này được cộng dồn, lưu để khôi phục khi lỗi và báo ở `stats[1]`. Việc chọn, tinh chỉnh vị trí và phát sinh số ngẫu nhiên không phụ thuộc giá trị đó. Vẫn phải chờ `tile` và lấy tọa độ ngay cho từng lần đặt.

- **immediate** chạy `count_until` sau từng lần đặt như bản 4E.
- **deferred** lưu lịch sử các hàng truy vấn nối tiếp nhau. Mỗi hàng có vị trí đầu riêng vì số vật cản có thể đổi. Ngưỡng do CPU xác định được giữ trong bộ nhớ pinned. Khi không đủ chỗ cho lượt kế tiếp hoặc vừa kết thúc style 14, chạy một `count_until` cho các hàng đang chờ, đồng bộ và cộng số cặp trước khi tái sử dụng bộ đệm. Giữ thứ tự điều kiện so sánh của kernel gốc.

Giới hạn cho phần đếm là 32 MiB lịch sử, 65.536 hàng gồm hai số nguyên và một số thực double mỗi hàng trên GPU, thêm 768 KiB pinned trên host. Các mảng hình học và vùng làm việc của `tile` vẫn như 4C. Tất cả dùng cùng stream mặc định và giải phóng khi tắt quyền trên bảng. Nếu riêng một lần đặt đã quá giới hạn hoặc CUDA báo lỗi, replay dừng và loại kết quả. Đây là điều kiện của bản đo độc lập vì nhánh khôi phục cũ không có lịch sử của các hàng đang chờ.

## Cách chạy trên Linux

Cần snapshot `45.json`, cặp CPU PACK `pairs4c/next`, cặp 4E `pairs4e/cuda` khớp mã hiện hành và `nvcc` trong PATH. Chỉ định UUID đầy đủ của một A100 80 GB đã cấp riêng và một CPU đang trống. Dùng đúng thư mục khóa chung với chiến dịch. Thư mục build và file JSON phải mới.

```bash
python -B -m phase4e.launch.build runs/launch-lib
IU_CUDA=1 IU_CUDA_UUID="${GPU:?UUID đã cấp}" CUDA_VISIBLE_DEVICES="$GPU" \
  IU_CUDA_GATES="$PWD/pairs4e/locks" \
  python -B -m phase4e.launch.replay runs/launch-lib runs/d45s223/finish/223/finish \
  --orders 228 IN51 --seed 223 --levels 48 --cpu 22 --repeats 2 --output runs/launch.json
```

Mỗi đơn chạy một đối chứng CPU và một bản GPU đã triển khai. Sau đó chạy A/B theo số lượt chẵn, đảo thứ tự giữa hai lượt và hai đơn. Mỗi lần mở tiến trình mới. Tiến trình cha và các con dùng GPU cùng giữ một khóa `flock` qua mô tả file kế thừa. Mỗi con kiểm tra lại UUID bằng CUDA Driver. Lượt đầu có thời gian khởi tạo driver. Sau khi thu hồi toàn bộ bộ đệm CUDA trên bảng, lượt thứ hai giữ context, bảng hình học CPU và đầu vào cũ.

## Diễn giải

Mọi bản phải có kết quả hợp lệ theo checker không cache của solver, cùng SHA-256 tọa độ, chiều dài, probes, pairs, profiles và evals ở cùng lượt. Hai bản A/B còn phải trùng trạng thái cuối của RNG. Ba bản GPU phải trùng lượng truyền, số lần đặt và số lần chuyển về CPU. Dừng nếu không có lần đặt GPU thành công, có lỗi, quá thời gian, thay đổi đầu vào hoặc có bất kỳ sai lệch nào.

`summary.cold` và `summary.repeat` cộng trung vị thời gian từng đơn. `speedup` lấy thời gian A chia B, gồm kiểm tra CUDA Driver ở lượt đầu, gọi tìm kiếm và thu hồi bộ đệm. `search_speedup` chỉ tính bật quyền và tìm kiếm. Số kernel cộng một lượt đại diện mỗi đơn. `wall_ns` trong dữ liệu thô gồm mở tiến trình, đọc marker, hai lượt tìm kiếm, kiểm tra và thoát. Phép đo không bao gồm lịch chạy 11 đơn hoặc chi phí tranh GPU. Không suy ra điểm hiệu suất vải của solver từ tỷ lệ tăng tốc này.
